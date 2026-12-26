"""Private, host-owned batches. Only batch.json is authoritative."""

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from string import Template

SKILL = Path(__file__).resolve().parents[1]
BASE = Path.home() / ".local/state/rex-team"
AGENTS = ("claude", "codex", "opencode", "agy", "pi", "grok")
ROUND_FIELDS = (
    *("round", "state", "ticket", "receipt", "note", "followup", "times", "ack", "progress"),
    *("member", "upstream", "reviewed", "changes", "handover", "length"),
)
# A pool task borrows these from its member for one round.
PANE_FIELDS = ("agent", "block", "window", "created", "label", "pid", "closed")
MEMBER_ID = re.compile(r"M\d{2,}")
TASK_ID = re.compile(r"(?:T-\d{2,}|D-01/M\d{2,})")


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
    require(isinstance(text, str), "时间必须是 ISO 8601 文本")
    value = datetime.fromisoformat(re.sub("[zZ]$", "+00:00", text.strip()))
    require(value.tzinfo, "时间必须带时区，例如 2026-01-01T18:00:00+08:00")
    return value


def stamp(task, name, value=None):
    """Record when something happened, in local time. Older batches have no times, meaning unknown."""
    value = (value or now()).astimezone()
    task.setdefault("times", {})[name] = value.isoformat(timespec="seconds")


def one_line(value):
    require(isinstance(value, str) and value.strip() and value.isprintable(), "需要非空单行文本")
    return value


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
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, f"异常文件 {path}")
        require(limit is None or st.st_size <= limit, f"文件过大 {path}")
        data = f.read()
        require(st.st_mtime_ns == os.fstat(fd).st_mtime_ns, f"读取期间文件变化 {path}")
    return data.decode(), {"sha256": hashlib.sha256(data).hexdigest(), "mtime_ns": st.st_mtime_ns}


def private_dir(path):
    st = path.lstat()
    require(
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
        f"目录非私有或是链接 {path}",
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
    require(found, f"批次中没有 {ident}")
    return found


def task_dir(root, ident, item):
    """A pool member may only write its own folder, so its tickets live there."""
    return root / "members" / item["member"] / ident if item.get("member") else root / ident


def round_dir(root, ident, item):
    return task_dir(root, ident, item) / f"r{item['round']}"


def prepare(plan, project, host):
    mode, layout = plan["mode"], plan["layout"]
    require(mode in ("dispatch", "discussion"), "mode 只能是 dispatch / discussion")
    require(layout in ("tabs", "shared", "here"), "layout 只能是 tabs / shared / here")
    specs = plan["tasks"]
    discussion = mode == "discussion"
    require(
        isinstance(specs, list) and len(specs) >= (2 if discussion else 1),
        "至少需要一名成员，圆桌至少需要两名独立成员",
    )
    tasks, reused = {}, set()
    for i, spec in enumerate(specs, 1):
        ident = f"D-01/M{i:02d}" if discussion else f"T-{i:02d}"
        agent = one_line(spec["agent"])
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", agent), "无效 CLI 名称")
        block = spec.get("reuse")
        if block is not None:
            require(
                not discussion and block not in reused and block != host,
                "圆桌首轮、主持人或重复 block 不可复用",
            )
            reused.add(one_line(block))
        elif layout == "here":
            require(host, "当前 tab 分屏必须明确主持人 block")
        role = one_line(spec["role"]) if spec.get("role") else None
        # The user tells members apart by this, so it is asked for before anything is opened.
        require(role or block, "请给每名成员写 role，说明承担的职责，用作窗格标题，如“账单实现”")
        require(not role or len(role) <= 24, f"role 用作窗格标题，不超过 24 字 {role}")
        limit = spec.get("limit", 400 if discussion else 300)
        require(type(limit) is int and limit > 0, "字数必须是正整数")
        root = (project / spec.get("project", ".")).resolve(strict=True)
        require(root.is_dir() and (not discussion or root == project), "请核对任务目录或圆桌共享项目")
        task = {k: one_line(spec[k]) for k in ("goal", "scope", "acceptance")}
        task.update(
            agent=agent,
            role=role,
            project=one_line(str(root)),
            reuse=block,
            limit=limit,
            output=one_line(spec.get("output", "本轮回执和必要附件")),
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
        "需要 create 返回的完整批次路径",
    )
    private_dir(BASE)
    private_dir(root)
    return root


def load(directory):
    """Read a batch without locking. batch.json is replaced atomically, so it is never half written."""
    root = locate(directory)
    data = json.loads(read_file(root / "batch.json")[0])
    # Older scripts can't run a pool, so those batches carry a version they refuse.
    require(data["version"] == (2 if "members" in data else 1), "批次版本不符")
    require(data["id"] == root.name, "批次标识不符")
    require(all(MEMBER_ID.fullmatch(m) for m in data.get("members", {})), "成员编号异常")
    folders = [Path("members", m) for m in data.get("members", {})]
    for ident, task in data["tasks"].items():
        require(TASK_ID.fullmatch(ident) and type(task["round"]) is int, "任务编号或轮次异常")
        if task.get("member"):
            require(task["member"] in data.get("members", {}), "任务的成员编号异常")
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
    lines = [f"# {data['id']}  {data['goal']}", "", "由 batch.json 生成，仅供查看。", ""]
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
        )
    ]
    for k in ("deadline_at", "created_at"):
        if data.get(k):
            lines.append(f"- {k}  {data[k]}")
    if data.get("archived"):
        lines.append(f"- archived  {data['archived']['at']}  {data['archived']['note']}")
    for ident, member in data.get("members", {}).items():
        who = f"{member.get('role') or ''} {member['agent']}".strip()
        lines.append(f"- {ident}  {who}  {member['state']}  {member.get('block', '未启动')}")
    for ident, task in data["tasks"].items():
        lines += [
            "",
            f"## {ident}  {task.get('member', '')} {task.get('agent', '未分配')}  {task['goal']}",
            "",
            f"- 范围  {task['scope']}",
            f"- 工作目录  {task['project']}",
            f"- 终端  {task.get('block', '未绑定')}  新建 {task.get('created', False)}",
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
    require(not delivered, f"{key} 目录已有成员文件，停止生成工单")
    rules = (SKILL / "SKILL.md").read_text(encoding="utf-8").split("\n## 成员交付\n", 1)[1]
    rules = rules.split("\n## 收尾\n", 1)[0].strip()
    values = {
        **task,
        "session": data["session"],
        "batch_goal": data["goal"],
        "inputs": data["inputs"],
        "deadline": data["deadline"] + (f"（{data['deadline_at']}）" if data.get("deadline_at") else ""),
        "key": key,
        "directory": folder,
        "reply": folder / "reply.md",
        "rules": rules,
        "host": data["host"] or "未绑定，禁止向主持人发送按键",
        "followup": task.get("followup", ""),
        "mode_rules": extra,
    }
    if data["mode"] == "discussion":
        values["mode_rules"] = (
            "仅可读取自己的工单和共享输入，不读取其他成员答案，不实施。"
            "首轮写建议、证据、最强反例、改变判断的条件与未知项。追问只写变化和理由。"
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
    require(read_file(path)[1] == task["ticket"], f"{key} 工单已变化，停止操作")
    return path, key


def revise(root, data, ident, instruction):
    task = data["tasks"][ident]
    # A review stays valid for the version it read. Once that version is replaced, look again.
    target = data["tasks"].get(task.get("review_of"))
    outdated = task["state"] == "accepted" and target and target["round"] > task["reviewed"]["round"]
    # A failed integration is the only thing that reopens accepted work, and only what it names.
    last = (data.get("integration") or [{}])[-1]
    reopened = (
        task["state"] == "accepted"
        and last.get("result") == "failed"
        and last["versions"].get(ident) == task["round"]
        and ident in last["affected"]
    )
    require(
        (task["state"] in ("failed", "blocked", "review") or outdated or reopened) and "receipt" in task,
        "只对已有回执的待审、失败或阻塞任务，被审版本已更新的审查，以及集成失败时列出的任务开新轮次",
    )
    if data["mode"] == "discussion":
        require(task["round"] < 2, "圆桌最多追问一次")
        task["limit"] = 200
    elif task["state"] != "blocked" and not outdated:
        free = ("blocked", "handed_over", *(["accepted"] if target else []))
        require(sum(r["state"] not in free for r in task["history"]) < 2, "已追加两轮")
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
