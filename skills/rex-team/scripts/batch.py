"""Private, host-owned batches. Only batch.json is authoritative."""

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from string import Template

SKILL = Path(__file__).resolve().parents[1]
BASE = Path.home() / ".local/state/rex-team"
AGENTS = ("claude", "codex", "opencode", "agy", "pi", "grok")
# What the user allows members, each level including the one before. Nothing is allowed unasked.
ACCESS = ("ask", "trust", "full")
ROUND_FIELDS = (
    *("round", "state", "ticket", "receipt", "note", "followup", "times", "ack", "progress"),
    *("member", "upstream", "reviewed", "changes", "handover", "length"),
    # Worktree mode: where a round started, what it delivered and what became of that.
    *("base", "snap", "merged", "conflict"),
)
# A pool task borrows these from its member for one round.
PANE_FIELDS = ("agent", "block", "window", "created", "label", "pid", "closed", "tree")
MEMBER_ID = re.compile(r"M\d{2,}")
TASK_ID = re.compile(r"(?:T-\d{2,}|D-01/M\d{2,})")
LANGUAGE = re.compile(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*")
# The part of SKILL.md that goes into every ticket.
MEMBER_RULES = "## Member delivery"
# Terminal columns a role may take in a pane title.
ROLE = 40


class Problem(ValueError):
    """A failed check. kind lets callers tell an exited member from a replaced one."""

    def __init__(self, message, kind=None):
        super().__init__(message)
        self.kind = kind


def require(ok, message, kind=None):
    if not ok:
        raise Problem(message, kind)


def now():
    return datetime.now().astimezone()


def when(text):
    """Parse a timestamp. Without a UTC offset it can't be compared, so refuse it."""
    require(isinstance(text, str), "times must be ISO 8601 text")
    value = datetime.fromisoformat(re.sub("[zZ]$", "+00:00", text.strip()))
    require(value.tzinfo, "times need a UTC offset, such as 2026-01-01T18:00:00+08:00")
    return value


def stamp(task, name, value=None):
    """Record when something happened, in local time. Older batches have no times, meaning unknown."""
    value = (value or now()).astimezone()
    task.setdefault("times", {})[name] = value.isoformat(timespec="seconds")


def one_line(value):
    require(
        isinstance(value, str) and value.strip() and value.isprintable(),
        "expected a non-empty single line of text",
    )
    return value


def width(text):
    """Terminal columns. Chinese, Japanese and Korean characters take two."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def atomic_write(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def read_file(path, limit=None):
    """Read only a single regular file. Never follow a receipt link or wait on a FIFO."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, f"not a regular file {path}")
        require(limit is None or st.st_size <= limit, f"file is too large {path}")
        data = f.read()
        require(st.st_mtime_ns == os.fstat(fd).st_mtime_ns, f"file changed while being read {path}")
    return data.decode(), {"sha256": hashlib.sha256(data).hexdigest(), "mtime_ns": st.st_mtime_ns}


def private_dir(path):
    st = path.lstat()
    require(
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
        f"folder is not private, or is a link {path}",
    )


def private_mkdir(root, path):
    """Create a folder below root, keeping every level private."""
    for part in path.relative_to(root).parts:
        root /= part
        root.mkdir(mode=0o700, exist_ok=True)
        private_dir(root)


def holders(data):
    """Whatever owns the panes: the members of a pool, otherwise the tasks themselves."""
    return data.get("members") or data["tasks"]


def holder(data, ident):
    found = data.get("members", {}).get(ident) or data["tasks"].get(ident)
    require(found, f"the batch has no {ident}")
    return found


def workplace(item):
    """The folder a member really works in. Every declared path stays relative to the project."""
    return item.get("tree") or item["project"]


def task_dir(root, ident, item):
    """A pool member may only write its own folder, so its tickets live there."""
    return root / "members" / item["member"] / ident if item.get("member") else root / ident


def round_dir(root, ident, item):
    return task_dir(root, ident, item) / f"r{item['round']}"


def prepare(plan, project, host):
    mode, layout = plan["mode"], plan["layout"]
    require(mode in ("dispatch", "discussion"), "mode must be dispatch or discussion")
    require(layout in ("tabs", "shared", "here"), "layout must be tabs, shared or here")
    language = plan.get("language")
    require(
        isinstance(language, str) and LANGUAGE.fullmatch(language),
        "set language to the tag of the language the user writes in, such as en, zh or ja",
    )
    access = plan.get("access", "ask")
    require(access in ACCESS, "access must be ask, trust or full, as the user chose")
    specs = plan["tasks"]
    discussion = mode == "discussion"
    require(
        isinstance(specs, list) and len(specs) >= (2 if discussion else 1),
        "at least one member is needed, and a round table needs two independent ones",
    )
    tasks, reused = {}, set()
    for i, spec in enumerate(specs, 1):
        ident = f"D-01/M{i:02d}" if discussion else f"T-{i:02d}"
        agent = one_line(spec["agent"])
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", agent), "invalid CLI name")
        # Where the file system ignores case, Codex would start codex, but without the rules for it.
        require(agent in AGENTS or agent.lower() not in AGENTS, f"write {agent} in lower case")
        block = spec.get("reuse")
        if block is not None:
            require(
                not discussion and block not in reused and block != host,
                "cannot reuse a pane in the first round of a round table, "
                "the host's pane, or the same block twice",
            )
            reused.add(one_line(block))
        elif layout == "here":
            require(host, "splitting the current tab needs the host's block")
        role = one_line(spec["role"]) if spec.get("role") else None
        # The user tells members apart by this, so it is asked for before anything is opened.
        require(
            role or block, "give every member a role that says what it is responsible for, such as Ledger"
        )
        require(
            not role or width(role) <= ROLE, f"role is a pane title, keep it within {ROLE} columns {role}"
        )
        limit = spec.get("limit", 400 if discussion else 300)
        require(type(limit) is int and limit > 0, "limit must be a positive integer")
        root = (project / spec.get("project", ".")).resolve(strict=True)
        require(
            root.is_dir() and (not discussion or root == project),
            "check the task folder. A round table shares one project",
        )
        task = {k: one_line(spec[k]) for k in ("goal", "scope", "acceptance")}
        task.update(
            agent=agent,
            role=role,
            project=one_line(str(root)),
            reuse=block,
            limit=limit,
            output=one_line(spec.get("output", "this round's reply and any attachments it needs")),
            state="planned",
            round=1,
            history=[],
            trust_actions=[],
            times={},
        )
        tasks[ident] = task
    deadline_at = plan.get("deadline_at")
    return {
        "mode": mode,
        "layout": layout,
        "tasks": tasks,
        "project": one_line(str(project)),
        "goal": one_line(plan["goal"]),
        "inputs": one_line(plan["inputs"]),
        "deadline": one_line(plan["deadline"]),
        "deadline_at": when(deadline_at).isoformat() if deadline_at else None,
        "source": one_line(plan["source"]),
        "language": language,
        "access": access,
    }


def create(data):
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_dir(BASE)
    root = Path(tempfile.mkdtemp(prefix="B-", dir=BASE)).resolve()
    one_line(str(root))
    data.update(version=2 if "members" in data else 1, id=root.name)
    data["created_at"] = now().isoformat(timespec="seconds")
    if data["mode"] == "discussion":
        (root / "D-01").mkdir(mode=0o700)
    for ident in data.get("members", {}):
        private_mkdir(root, root / "members" / ident)
    for ident in data["tasks"] if "members" not in data else ():
        (root / ident).mkdir(mode=0o700)
    save(root, data)
    return root


def locate(directory):
    root = Path(directory)
    require(
        root.is_absolute() and root.parent == BASE.resolve() and re.fullmatch(r"B-[\w-]+", root.name),
        "expected the full batch path returned by create",
    )
    private_dir(BASE)
    private_dir(root)
    return root


def load(directory):
    """Read a batch without locking. batch.json is replaced atomically, so it is never half written."""
    root = locate(directory)
    data = json.loads(read_file(root / "batch.json")[0])
    # Older scripts can't run a pool, so those batches carry a version they refuse.
    require(data["version"] == (2 if "members" in data else 1), "batch version does not match")
    require(data["id"] == root.name, "batch ID does not match")
    require(all(MEMBER_ID.fullmatch(m) for m in data.get("members", {})), "unexpected member ID")
    folders = [Path("members", m) for m in data.get("members", {})]
    for ident, task in data["tasks"].items():
        require(TASK_ID.fullmatch(ident) and type(task["round"]) is int, "unexpected task ID or round")
        if task.get("member"):
            require(task["member"] in data.get("members", {}), "a task names an unknown member")
            folders.append(task_dir(root, ident, task).relative_to(root))
        elif "members" not in data:
            folders.append(Path(ident))
    for folder in folders:
        current = root
        for part in folder.parts:
            current /= part
            private_dir(current)
    return root, data


@contextmanager
def locked(directory):
    root = locate(directory)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield load(root)
    finally:
        os.close(fd)


def superseded(task, item):
    """An earlier round sent back before any verdict. The newer round is the one to judge."""
    return item is not task and item["state"] == "review"


def save(root, data):
    atomic_write(root / "batch.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    lines = [f"# {data['id']}  {data['goal']}", "", "Generated from batch.json, for reading only.", ""]
    lines += [
        f"- {k}  {data[k]}"
        for k in (
            "mode",
            "layout",
            "source",
            "project",
            "session",
            "original_label",
            "host",
            "server",
            "deadline",
            "language",
            "access",
        )
        if k in data
    ]
    for k in ("deadline_at", "created_at"):
        if data.get(k):
            lines.append(f"- {k}  {data[k]}")
    if data.get("archived"):
        lines.append(f"- archived  {data['archived']['at']}  {data['archived']['note']}")
    for ident, member in data.get("members", {}).items():
        who = f"{member.get('role') or ''} {member['agent']}".strip()
        lines.append(f"- {ident}  {who}  {member['state']}  {member.get('block', 'not started')}")
    for ident, task in data["tasks"].items():
        lines += [
            "",
            f"## {ident}  {task.get('member', '')} {task.get('agent', 'unassigned')}  {task['goal']}",
            "",
            f"- scope  {task['scope']}",
            f"- folder  {task['project']}",
            f"- pane  {task.get('block', 'none')}  created {task.get('created', False)}",
        ]
        for item in task["history"] + [task]:
            who = f"  {item['member']}" if item.get("member") else ""
            state = f"superseded by r{item['round'] + 1}" if superseded(task, item) else item["state"]
            lines.append(f"- {ident}/r{item['round']}{who}  {state}  {item.get('note', '')}")
    atomic_write(root / "index.md", "\n".join(lines) + "\n")


def paths(root, ident, task):
    folder = round_dir(root, ident, task)
    private_dir(folder)
    return folder, f"{root.name}/{ident}/{folder.name}"


def render(root, data, ident, extra=""):
    task = data["tasks"][ident]
    # An interrupted run may have left this folder behind. It was never sent, so it can be
    # filled again, but only while no member has written anything into it.
    private_mkdir(root, round_dir(root, ident, task))
    folder, key = paths(root, ident, task)
    delivered = {"reply.md", "reply.tmp", "ack.json", "progress.json"} & set(os.listdir(folder))
    require(not delivered, f"{key} already holds files written by the member, so no ticket was written")
    rules = (SKILL / "SKILL.md").read_text(encoding="utf-8").split(f"\n{MEMBER_RULES}\n", 1)[1]
    rules = rules.split("\n## ", 1)[0].strip()
    values = {
        **task,
        "project": workplace(task),
        "session": data["session"],
        "batch_goal": data["goal"],
        "inputs": data["inputs"],
        "deadline": data["deadline"] + (f" ({data['deadline_at']})" if data.get("deadline_at") else ""),
        "key": key,
        "directory": folder,
        "reply": folder / "reply.md",
        "rules": rules,
        "host": data["host"] or "not registered, never send it any keys",
        "followup": task.get("followup", ""),
        "mode_rules": extra,
        "language": data.get("language", "zh"),
    }
    if data["mode"] == "discussion":
        values["mode_rules"] = (
            "Read only your own ticket and the shared inputs. Do not read "
            "other members' answers. Do not implement anything. "
            "In the first round give your recommendation, the evidence, the strongest counterexample, "
            "what would change your mind and what you do not know. In a follow-up "
            "give only what changed and why."
        )
    for name in ("reply", "task"):
        template = (SKILL / "assets" / f"{name}-template.md").read_text(encoding="utf-8")
        values[f"{name}_template"] = Template(template).substitute(values).strip()
    path = folder / "task.md"
    atomic_write(path, values["task_template"] + "\n")
    task["ticket"] = read_file(path)[1]
    task["state"] = "prepared"
    stamp(task, "prepared")


def verify_ticket(root, ident, task):
    folder, key = paths(root, ident, task)
    path = folder / "task.md"
    require(read_file(path)[1] == task["ticket"], f"{key} the ticket was changed, stop here")
    return path, key


def outdated(data, ident):
    """A review or audit stays valid for the versions it read. Once one is replaced, look again."""
    task = data["tasks"][ident]
    if task["state"] != "accepted":
        return False
    if task.get("audit"):
        return any(data["tasks"][i]["round"] > seen["round"] for i, seen in task["upstream"].items())
    target = data["tasks"].get(task.get("review_of"))
    return bool(target) and target["round"] > task["reviewed"]["round"]


def named(data, ident):
    """Whether the last check of this very version failed and named the task as a cause."""
    version = data["tasks"][ident]["round"]
    checks = (e for e in reversed(data.get("integration", [])) if e["versions"].get(ident) == version)
    return ident in next(checks, {"affected": ()})["affected"]


def revise(root, data, ident, instruction):
    task = data["tasks"][ident]
    again = outdated(data, ident)
    # A failed check is the only thing that reopens accepted work, and only what it names.
    reopened = task["state"] == "accepted" and (named(data, ident) or "conflict" in task)
    require(
        (task["state"] in ("failed", "blocked", "review") or again or reopened) and "receipt" in task,
        "only these can get a new round: a task with a reply that is in review, failed or blocked, a "
        "review or audit of a version that was replaced, a task named by a failed integration, "
        "or one that could not be merged",
    )
    if data["mode"] == "discussion":
        require(task["round"] < 2, "a round table allows one follow-up at most")
        task["limit"] = 200
    elif task["state"] != "blocked" and not again:
        judge = task.get("review_of") or task.get("audit")
        free = ("blocked", "handed_over", *(["accepted"] if judge else []))
        # Redoing work on a newer project is not a second try at the same thing.
        tried = [r for r in task["history"] if r["state"] not in free and "conflict" not in r]
        require(len(tried) < 2 or "conflict" in task, "already had two extra rounds")
    instruction = one_line(instruction)
    past = {k: task.pop(k) for k in ROUND_FIELDS if k in task}
    task["history"].append(past)
    task["round"] = len(task["history"]) + 1
    task["followup"] = instruction
    if past.get("member"):
        # The author gets it back once idle. schedule writes the ticket at that point.
        past.update({k: task.pop(k) for k in PANE_FIELDS if k in task})
        task.update(state="planned", pinned=past["member"])
    else:
        render(root, data, ident)
    save(root, data)
