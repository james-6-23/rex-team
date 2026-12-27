"""REX CLI adapter. Never select a pane by focus or inherited shell state."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from functools import cached_property
from pathlib import Path

import layout
import style
import trees
from batch import (
    AGENTS,
    holder,
    holders,
    now,
    paths,
    render,
    require,
    save,
    stamp,
    verify_ticket,
    when,
    workplace,
)


class Rex:
    def __init__(self, server=None, session=None):
        self.session = session
        binary = shutil.which("rex")
        if not binary and os.getenv("REX_BIN_DIR"):
            binary = shutil.which(str(Path(os.environ["REX_BIN_DIR"]) / "rex"))
        require(binary, "cannot find rex")
        self.base = [binary, "--autostart=false"] + (["-S", server] if server else [])

    def run(self, *args):
        p = subprocess.run(
            [*self.base, *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            stdin=subprocess.DEVNULL,
        )
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f"rex {args[0]} returned {p.returncode}")
        return p.stdout

    def json(self, *args):
        return json.loads(self.run(*args))

    def supports(self, name, field=None):
        try:
            schema = self.json("api", "describe", "com.superlogical.terminal." + name, "--json")
            return schema["name"] == name and (not field or field in schema["args_schema"]["properties"])
        except (RuntimeError, ValueError, KeyError):
            return False

    @cached_property
    def submit(self):
        return "--submit" in self.run("send", "--help") and self.supports("input")

    @cached_property
    def area(self):
        return self.supports("format", "area")

    def inspect(self):
        session = self.json("session", "inspect", self.session, "--json")
        require(session["session_id"] == self.session, "use the full session ID")
        return session.get("label", "")

    def blocks(self):
        return {b["block_id"]: b for b in self.json("block", "ls", "-s", self.session, "--json")["blocks"]}

    def everywhere(self):
        """Panes of every session, since a pane can be moved to another session after launch."""
        sessions = [s["session_id"] for s in self.json("ls", "--json")["sessions"]]
        return [b for s in sessions for b in self.json("block", "ls", "-s", s, "--json")["blocks"]]

    def target(self, block):
        row = self.blocks().get(block)
        require(
            row and row.get("window_id") and row["creator_name"] == "com.superlogical.terminal",
            f"no such pane in this session, check the full ID {block}",
            "gone",
        )
        return row

    def call(self, block, method, *args):
        return self.json("block", "call", "-s", self.session, "-b", block, method, *args)

    def screen(self, block):
        if self.area:
            options = {"area": {"from": {"tag": "active", "x": 0, "y": 0}}, "trim": True}
            return self.call(block, "format", json.dumps(options))["content"].rstrip(), True
        # Older servers silently ignore area. Only the alternate screen has no history.
        alternate = self.call(block, "modes").get("screen") == "alternate"
        text = self.run("capture", "-s", self.session, "-b", block, "--trim")
        lines = text.rstrip().splitlines()
        return "\n".join(lines if alternate else lines[-60:]), alternate

    def styled(self, block):
        """The same screen with its colours."""
        if self.area:
            options = {"area": {"from": {"tag": "active", "x": 0, "y": 0}}, "trim": True, "format": "vt"}
            return self.call(block, "format", json.dumps(options))["content"]
        lines = self.run("capture", "-s", self.session, "-b", block, "--trim", "--format=vt").splitlines()
        alternate = self.call(block, "modes").get("screen") == "alternate"
        return "\n".join(lines if alternate else lines[-60:])

    def size(self, block):
        found = self.call(block, "size")
        return found["columns"], found["rows"]

    def shares(self):
        """Every tiled pane with its share of its tab, and whether that tab is the one on show."""

        def leaves(node):
            if "block_id" in node:
                return [node]
            return leaves(node["split"]["before"]) + leaves(node["split"]["after"])

        session = self.json("session", "inspect", self.session, "--json")
        found = []
        for window in session["windows"]:
            for layer in window["layers"]:
                if layer["kind"] == "tiled":
                    active = window["window_id"] == session.get("active_window_id")
                    found += [(active, n) for n in leaves(layer["layout"])]
        return found

    def tab_size(self, block=None):
        """The size of a whole tab, worked out from one pane and its share of the tab.

        Panes in a hidden tab keep the size they last had on show, so measure the tab on show.
        """
        node = max(self.shares(), key=lambda f: (f[0], f[1]["block_id"] == block))[1]
        width, height = self.size(node["block_id"])
        return round(width / node["rect"][2]), round(height / node["rect"][3])

    def pane_size(self, block):
        """The size a pane has once its tab is on show."""
        share = next(
            (n["rect"] for active, n in self.shares() if n["block_id"] == block and not active), None
        )
        if not share:
            return self.size(block)
        width, height = self.tab_size(block)
        return round(width * share[2]), round(height * share[3])

    def doctor(self, host):
        result = {
            "version": self.run("version").splitlines()[0],
            "area": self.area,
            "submit": self.submit,
            "agents": {a: shutil.which(a) for a in AGENTS},
        }
        if self.session:
            result.update(session=self.session, label=self.inspect(), blocks=list(self.blocks()))
            if host:
                result["anchor"] = self.target(host)["block_id"]
            # How many members can share a tab before their panes get too small.
            result["room"] = {
                kind: layout.room(layout.area(self, {"layout": kind, "host": host}), kind == "here")
                for kind in (("here", "shared") if host else ("shared",))
            }
        else:
            require(not host, "-b needs -s")
            result["sessions"] = self.json("ls", "--json")["sessions"]
        return result


# Measured by closing the pane in the middle of a task. These stop with it.
ENDS_WITH_PANE = ("claude", "agy", "pi", "grok")
# These hand the work to a shared background service and carry on, unless told to run privately.
# The second item lists options that pick another server and so rule the flag out.
PRIVATE = {"codex": ("--no-daemon", ("--remote",)), "opencode": ("--standalone", ("--server",))}


# Members start without permission prompts, and Codex without its sandbox.
# The second item lists options that ask for something else and so rule the default out.
SKIP = "--dangerously-skip-permissions"
ACCESS = {
    "claude": (SKIP, ("--permission-mode", "--allow-dangerously-skip-permissions")),
    "codex": (
        "--yolo",
        ("--dangerously-bypass-approvals-and-sandbox", "--approve-for-me")
        + ("-s", "--sandbox", "-a", "--ask-for-approval"),
    ),
    "agy": (SKIP, ("--mode", "--sandbox")),
    "opencode": ("--auto", ()),
    "grok": ("--yolo", ("--always-approve", "--permission-mode", "--sandbox")),
    # Pi never asks before a tool runs. This only trusts the files of the project.
    "pi": ("-a", ("--approve", "-na", "--no-approve")),
}


def access_flags(agent, cli_args):
    """Options that set what a new member may do, unless the caller already chose."""
    if agent not in ACCESS:
        return []
    flag, rivals = ACCESS[agent]
    chosen = any(a.split("=")[0] in (flag, *rivals) for a in cli_args)
    if agent == "codex":
        chosen = chosen or any("sandbox_mode" in a or "approval_policy" in a for a in cli_args)
    return [] if chosen else [flag]


def private_flag(agent, cli_args, remote):
    """The option that ties a member's work to its pane, when this version has one."""
    flag, rivals = PRIVATE.get(agent, (None, ()))
    if not flag or remote or any(a.split("=")[0] in rivals for a in cli_args):
        return None
    if flag in cli_args:
        return flag
    try:
        done = subprocess.run(
            [agent, "--help"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return flag if re.search(rf"(?<!\S){flag}\b", done.stdout + done.stderr) else None


def pane_label(root, ident):
    """A name nobody else has, so an interrupted launch can still find its pane."""
    return f"{root.name}-{ident.replace('/', '-')}"


def pane_title(data, ident):
    """The name people see: what the member is responsible for. Rex shows the CLI as an icon."""

    def name(task):
        return task.get("role") or task["agent"]  # Older batches have no role.

    mine = name(holder(data, ident))
    same = [i for i, t in holders(data).items() if name(t) == mine and not t["reuse"]]
    return f"{mine} {same.index(ident) + 1}" if len(same) > 1 else mine


def retitle(rex, root, data, ident):
    """Swap the launch name for the readable one. From here on the pane is known by its ID."""
    task = holder(data, ident)
    title = pane_title(data, ident)
    allowed = (task["label"], title)
    label = rex.target(task["block"]).get("label")
    require(label in allowed, "the new pane has an unexpected name")
    if label != title:
        try:
            rex.run("block", "rename", "-s", rex.session, task["block"], title)
        except (RuntimeError, subprocess.TimeoutExpired):
            pass  # Only cosmetic. Keep whichever name the pane ended up with.
        label = rex.target(task["block"]).get("label")
        require(label in allowed, "the new pane has an unexpected name")
    task["label"] = label
    save(root, data)


def shared_anchor(data, task, existing):
    """Pane to split beside, and whether a new tab is fine because no teammate is left in one."""
    mates = [t for t in holders(data).values() if not t["reuse"]]
    alive = [t["block"] for t in mates if t is not task and t.get("block") in existing]
    started = any(t.get("block") or t.get("abandoned") for t in mates)
    return (alive[0] if alive else None), task is mates[0] or started


def launch(rex, root, data, ident, cli_args, interactive):
    task = holder(data, ident)
    require(ident in holders(data), "schedule hands out the tasks of a pool, so launch members by member ID")
    require(
        task["state"] == "planned",
        "already launched once. Check the index and the panes, do not launch again",
    )
    label = pane_label(root, ident)
    existing = rex.blocks()
    if task["reuse"]:
        block = task["reuse"]
        require(not cli_args and not interactive, "a reused pane takes no launch options")
        rex.target(block)
        require(
            all(t.get("block") != block for t in holders(data).values()),
            "another member already has this block",
        )
    else:
        require(
            not any(b.get("label") == label for b in existing.values()),
            "a pane with this name already exists",
        )
        if task.get("tree"):
            trees.ensure(root, data, ident)
        anchor = None
        if data["layout"] == "here":
            anchor = data["host"]
        elif data["layout"] == "shared":
            anchor, first = shared_anchor(data, task, existing)
            require(anchor or first, "launch the first member of the new tab first")
        if anchor:
            rex.target(anchor)
        args = ["split" if anchor else "run", "-s", rex.session]
        if data["layout"] != "tabs":
            mates = [t for t in holders(data).values() if not t["reuse"]]
            args += layout.split(rex, data, task, mates, existing, anchor)
        if interactive:
            args.append("--interactive")
        args += ["--focus=false", "--cwd", workplace(task), "--label", label, "--json", "--", task["agent"]]
        args += access_flags(task["agent"], cli_args)
        if task["agent"] in ("codex", "agy"):
            # Later rounds, and later tasks of a pool member, stay inside this one folder.
            args += ["--add-dir", str(root / "members" / ident if "members" in data else root / ident)]
        if "members" in data:
            # A replacement is only safe if closing the pane really stops the member.
            flag = private_flag(task["agent"], cli_args, data["server"])
            task["attached"] = bool(flag) or task["agent"] in ENDS_WITH_PANE
            if flag and flag not in cli_args:
                args.append(flag)
        # The client may time out after the server already created the pane.
        task.update(state="launching", label=label)
        stamp(task, "launching")
        save(root, data)
        result = rex.json(*args, *cli_args)
        (block,) = result["block_ids"]
        require(
            block not in existing and block != anchor,
            "unexpected result when creating the pane, do not retry",
        )
    task.update(block=block, created=not task["reuse"], state="binding")
    save(root, data)
    return bind(rex, root, data, ident)


def bind(rex, root, data, ident):
    task = holder(data, ident)
    if task["created"]:
        retitle(rex, root, data, ident)
    task["window"] = rex.target(task["block"])["window_id"]
    block = task["block"]
    if ident in data.get("members", {}):
        task["state"] = "open"
        save(root, data)
        return {"block": block, "window": task["window"], "member": ident}
    render(root, data, ident)
    save(root, data)
    return {"block": block, "window": task["window"], "task": str(paths(root, ident, task)[0] / "task.md")}


def adopt(rex, root, data, ident, missing):
    """Finish registering an interrupted launch. Creates no pane and presses no key."""
    task = holder(data, ident)
    member = ident in data.get("members", {})
    require(member or "members" not in data, "a pool registers panes by member ID")
    label = pane_label(root, ident)
    if missing:
        if member:
            busy = [i for i, t in data["tasks"].items() if t.get("member") == ident and "receipt" not in t]
            require(not busy, f"the member still has undelivered tasks {busy}, so it cannot be started again")
            startable = task["state"] in ("launching", "binding", "open")
        else:
            startable = task["state"] in ("launching", "binding", "prepared") and task["round"] == 1
        require(
            startable and not task["reuse"],
            "only a member this batch opened, with no ticket out, can go back to not started",
        )
        started = task.get("times", {}).get("launching")
        require(
            not started or (now() - when(started)).total_seconds() >= 30,
            "the launch was only just requested, check again shortly",
        )
        found = [
            b["block_id"]
            for b in rex.everywhere()
            if b.get("label") == label or b["block_id"] == task.get("block")
        ]
        require(not found, f"the pane still exists, so it cannot be started again {found}")
        if task.get("block"):
            task.setdefault("abandoned", []).append(task["block"])
        for field in ("block", "created", "window", "pid", "label", "ticket", "attached", "slot", "cleared"):
            task.pop(field, None)
        task.update(state="planned", trust_actions=[])
        save(root, data)
        return {"state": "planned"}
    require(
        task["state"] in ("launching", "binding"), "only an interrupted launch can be registered this way"
    )
    if "block" not in task:
        found = [b["block_id"] for b in rex.everywhere() if b.get("label") == label]
        require(
            len(found) == 1,
            f"{len(found)} panes are named {label}. Leave them alone and check by hand {found}",
        )
        require(
            all(t.get("block") != found[0] for t in holders(data).values()),
            "another member already has this block",
        )
        task.update(block=found[0], created=True, label=label)
    row = rex.target(task["block"])
    # The launch may have stopped right after the pane got its readable name.
    allowed = (task["label"], pane_title(data, ident)) if task["created"] else (row.get("label"),)
    require(row.get("label") in allowed, "the new pane has an unexpected name")
    # Raises when the pane was replaced, exited or runs in another directory.
    identity(rex, {**task, "window": row["window_id"], "label": row.get("label")})
    task["state"] = "binding"
    return bind(rex, root, data, ident)


def confirm_stopped(rex, data, item, member, vouched):
    """Refuse unless the pane is gone everywhere and nothing can still be working behind it."""
    require(item.get("block"), "no pane was ever registered")
    found = [b for b in rex.everywhere() if b["block_id"] == item["block"]]
    require(
        not found,
        "the member's pane still exists, so it may still be working. "
        "Ask the user to check and close it first",
        "alive",
    )
    if vouched:
        return
    require(
        data["members"][member].get("attached"),
        f"{item['agent']} may keep working in the background after its pane closes. "
        "Ask the user to confirm that its session has stopped, then add --stopped",
    )
    if data["server"] or not item.get("pid"):
        return
    try:
        os.kill(item["pid"], 0)
    except ProcessLookupError:
        return
    except PermissionError:
        pass
    raise ValueError(
        f"member process {item['pid']} is still running. Try again shortly, or add --stopped once the user "
        "confirms it has stopped"
    )


def matches(fg, agent):
    if fg.get("name") in ("sh", "zsh", "bash", "fish", "dash", "pwsh"):
        return False
    names = {Path(fg.get(k) or "").name for k in ("script", "name", "invoked_path", "argv0", "path")}
    names.update(Path(name).stem for name in list(names) if name.endswith((".js", ".mjs", ".exe")))
    aliases = {"pi": {"pi-coding-agent"}, "agy": {"antigravity"}, "grok": {"grok-cli"}}
    return bool(
        names & ({agent} | aliases.get(agent, set()))
        or (agent == "pi" and "/pi-coding-agent/" in fg.get("script", ""))
    )


def identity(rex, task):
    block = task["block"]
    row = rex.target(block)
    require(
        row["window_id"] == task["window"] and (not task["created"] or row.get("label") == task["label"]),
        "the pane was moved or renamed",
        "moved",
    )
    process = rex.call(block, "process")
    require(process.get("last_exit") is None, "the member's process exited", "gone")
    fg = process.get("foreground") or {}
    if not fg or not matches(fg, task["agent"]):
        require("pid" not in task, "another process is in the foreground", "replaced")
        return None
    here = fg.get("cwd") and Path(fg["cwd"]).resolve() == Path(workplace(task))
    require(here, "the member is in another folder", "replaced")
    require(fg["pid"] == task.get("pid", fg["pid"]), "the member's process was replaced", "replaced")
    return fg


def states(rex, block, fg):
    records = rex.call(block, "program_status")["records"]
    return [r for r in records if not r.get("owner") or all(r["owner"][k] == fg[k] for k in ("name", "pid"))]


# A dialog title, never arbitrary "trust" text. Wording differs between CLIs and versions.
DIALOG = re.compile(
    r"(?i)^(?:do you )?trust (?:the (?:contents|files) (?:of|in) )?"
    r"(?:this|the files in this) (?:folder|directory|workspace|project|repository)\?"
    r"|\bis this a project you created or one you trust\b"
)
TRUST = re.compile(r"(?i)^(?:yes,? *)?(?:i )?trust\b")
CURSOR = re.compile(r"^[❯›>]\s*")
DANGER = re.compile(
    r"(?i)\b(?:allow (?:this|once)|permission required|(?<!-)approve|run command|"
    r"sign in|log in|enter (?:your )?password|authenticate|authorize)\b|登录|是否允许|批准执行"
)
FOOTER = re.compile(
    r"(?i)^(?:[─━╰╯│\s]+|(?:enter to (?:select|confirm)|esc to cancel|"
    r"\? for shortcuts|shift\+tab to cycle).*)$"
)
# Hints the CLIs draw inside an empty input box, for when their look alone does not settle it.
HINTS = {
    "claude": r'Try ".*"',
    "codex": r"Ask Codex to do anything",
    "opencode": r"Ask anything….*",
    "agy": r".*\(shift\+tab to cycle\)",
}
# Narrow panes cut a hint short, so its beginning has to do.
STARTS = {
    "codex": "Ask Codex to do anything",
    "agy": "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)",
}
BUSY = "the member is busy"
EMPTY = "empty input box"
UNREADABLE = "no empty input box recognised"
# How long a screen has to stand still when its CLI reports no status. Spinners and timers move.
STILL = 1.2
RULE = re.compile(r"^\s*[─━]{10}")
# One spinner glyph before a word, as Grok and Antigravity draw above the input box while working.
SPINNER = re.compile(r"^[\u2801-\u28ff]\s+\w")
# Rex answers to a program asking for its status protocol and version. When they arrive while a CLI
# is still starting, it may take them for typing.
ECHO = re.compile(r"\]?7501;\?:states=[a-z,]+(?::kinds=[a-z,]+)?(?:P?>\|rex[\w.]+)?|P?>\|rex\d[\w.]*")
LEFTOVER = "terminal answers left in the input box"


def trust_dialog(text):
    """Return the key that moves to or accepts "trust", plus the dialog it was read from."""
    lines = [s.strip() for s in text.splitlines()]
    titles = [i for i, s in enumerate(lines) if DIALOG.search(s)]
    if not titles:
        return None, None
    lines = lines[titles[-1] :]
    if DANGER.search("\n".join(lines)):
        return None, None
    for i, line in enumerate(lines[:-1]):
        if re.fullmatch(r"Yes, proceed\s+y", line) and re.fullmatch(r"No, (?:quit|exit)\s+n", lines[i + 1]):
            return "y", "\n".join(lines[: i + 2])
    # Options are one contiguous group with exactly one cursor and one way to trust.
    start = next((i for i, s in enumerate(lines) if CURSOR.match(s)), None)
    if start is None:
        return None, None
    end = start
    while start > 1 and lines[start - 1]:
        start -= 1
    while end < len(lines) and lines[end]:
        end += 1
    options = [re.sub(r"^\d+\.\s*", "", CURSOR.sub("", s)) for s in lines[start:end]]
    selected = [i for i, s in enumerate(lines[start:end]) if CURSOR.match(s)]
    positive = [i for i, s in enumerate(options) if TRUST.match(s)]
    if len(selected) != 1 or len(positive) != 1 or any(CURSOR.match(s) for s in lines[end:]):
        return None, None
    move = positive[0] - selected[0]
    return ("enter" if not move else "down" if move > 0 else "up"), "\n".join(lines[:end])


def cells(line, start, end):
    """Slice by terminal column, since wide characters shift string indexes."""
    out, column = [], 0
    for char in line:
        if start <= column < end:
            out.append(char)
        column += 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
    return "".join(out)


def composer(text, agent):
    """Return the input box content, "" when empty, or None when no box is recognised."""
    # Codex animates braille dots behind its prompt.
    lines = [re.sub("[\u2800-\u28ff]", " ", s.replace("\xa0", " ")).rstrip() for s in text.splitlines()]
    found = None
    if agent in ("claude", "agy", "pi"):
        rules = [i for i, s in enumerate(lines) if RULE.match(s)]
        for top, bottom in reversed(list(zip(rules, rules[1:]))):
            if bottom > top + 1 and CURSOR.match(lines[top + 1].strip()):
                found = lines[top + 1 : bottom]
                break
    elif agent == "codex":
        starts = [i for i, s in enumerate(lines) if s.startswith("›")]
        if starts:
            end = next((i for i in range(starts[-1], len(lines)) if not lines[i]), len(lines))
            found = lines[starts[-1] : end]
    elif agent == "opencode":
        bottom = next((i for i in range(len(lines) - 1, -1, -1) if re.search("╹▀{10}", lines[i])), None)
        if bottom is not None:
            left = lines[bottom].index("╹")
            width = len(re.search("╹▀+", lines[bottom])[0])
            top = bottom
            while top and cells(lines[top - 1], left, left + 1) == "┃":
                top -= 1
            # The last non-empty row shows the mode and model. A sidebar may follow on the right.
            box = [cells(s, left + 1, left + width).strip() for s in lines[top:bottom]]
            while box and not box[-1]:
                box.pop()
            found = box[:-1] if box else None
    elif agent == "grok":
        bottom = next((i for i in range(len(lines) - 1, -1, -1) if re.match(r"\s*╰─.*[─╯]$", lines[i])), None)
        if bottom is not None:
            top = bottom
            while top and lines[top - 1].strip().startswith("│"):
                top -= 1
            box = [s.strip().strip("│").strip() for s in lines[top:bottom]]
            if box and CURSOR.match(box[0]):
                # Suggested replies look like typed text but vanish on the first key.
                hint = any("accept suggestion" in s for s in lines[bottom:])
                found = [""] if hint else box
        elif any(re.fullmatch(r"\s*│─❯\s*─+│", s) for s in lines):
            # On a short pane the welcome page squeezes the empty box into one line.
            found = [""]
    if found is None:
        # Other CLIs and unboxed layouts. Allow only known footers below the prompt.
        while lines and (not lines[-1].strip() or FOOTER.fullmatch(lines[-1].strip())):
            lines.pop()
        start = next((i for i in range(len(lines) - 1, -1, -1) if CURSOR.match(lines[i].strip())), None)
        if start is None:
            return None
        found = lines[start:]
    content = "\n".join(s.strip() for s in found).strip()
    content = CURSOR.sub("", content, count=1).strip()
    return content


def known_hint(content, agent):
    start = re.sub(r"\s*(?:\.{3}|…)$", "", content)
    return bool(
        (agent in HINTS and re.fullmatch(HINTS[agent], content, re.DOTALL))
        or (len(start) >= 12 and STARTS.get(agent, "").startswith(start))
    )


def drawn_hint(rex, task, content):
    """Whether the CLI drew this text itself. None when the look of the screen can't tell."""
    try:
        found = style.mark(rex.styled(task["block"]) or "")
    except (RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        return None
    if not found or squash(composer(found[0], task["agent"])) != squash(content):
        return None
    signs = squash(composer(found[1], task["agent"]))
    # The cursor may cover the first character of a hint.
    if signs.count(style.CURSOR) > 1 or not set(signs) <= {style.FAINT, style.GREY, style.CURSOR}:
        return False
    if style.GREY in signs:
        # Grey may also be a theme's normal colour.
        return known_hint(content, task["agent"])
    return style.FAINT in signs


def busy(text):
    """Whether a spinner turns just above the input box. For CLIs that report no status."""
    lines = [s.strip().strip("│").strip() for s in text.splitlines()]
    box = next((i for i in range(len(lines) - 1, -1, -1) if CURSOR.match(lines[i] + " ")), 0)
    return any(SPINNER.match(s) for s in [s for s in lines[:box] if s][-5:])


def squash(text):
    return "".join((text or "").split())


def classify(text, records, agent, active, hint=None):
    states_seen = {r["state"] for r in records}
    kinds = {r.get("kind") for r in records}
    if "error" in states_seen:
        return "failed", "the program reports an error"
    if kinds & {"auth", "question"}:
        return "blocked", "waiting for the user"
    if "working" in states_seen and "blocked" in states_seen:
        return "blocked", "a subtask is waiting for someone"
    if "working" in states_seen:
        return "starting", BUSY
    # A live "blocked" report also proves the dialog is current when history can't be excluded.
    action = trust_dialog(text)[0]
    if action and states_seen <= {"blocked"} and (active or states_seen):
        return "blocked", action
    if "blocked" in states_seen or "permission" in kinds:
        return "blocked", "waiting for the user"
    if not states_seen and busy(text):
        return "starting", BUSY
    content = composer(text, agent)
    if content and ECHO.fullmatch(squash(content)):
        return "starting", LEFTOVER
    # Without styles, a draft can look just like Claude's example prompts.
    if content and (hint or (hint is None and agent != "claude" and known_hint(content, agent))):
        content = ""
    if content == "" and states_seen:
        return "ready", EMPTY
    tail = "\n".join([s.strip() for s in text.splitlines() if s.strip()][-8:])
    if DANGER.search(tail):
        return "blocked", "check the permission or login screen"
    if content == "":
        return "ready", EMPTY
    if action or any(DIALOG.search(s) for s in tail.splitlines()):
        return "blocked", "check the current dialog by hand"
    return "starting", UNREADABLE


def moving(before, after):
    """Whether anything but decorative dots changed between two looks at the screen."""
    before, after = (re.sub("[\u2800-\u28ff]", " ", s).split() for s in (before, after))
    return before != after


def observe(rex, task):
    fg = identity(rex, task)
    if not fg:
        return {"state": "starting", "reason": "waiting for the expected CLI to start"}
    block = task["block"]
    # Read status after the screen. Startup wrappers can exec a new program under
    # the same PID while these separate CLI queries are in flight.
    text, active = rex.screen(block)
    content = composer(text, task["agent"])
    hint = drawn_hint(rex, task, content) if content else None
    records = states(rex, block, fg)
    state, reason = classify(text, records, task["agent"], active, hint)
    if state == "ready" and not records:
        # Nothing vouches for the empty box, and an unknown spinner looks like any other text.
        time.sleep(STILL)
        if moving(text, rex.screen(block)[0]):
            state, reason = "starting", BUSY
    current = identity(rex, task)
    if not current or (current["pid"], current["name"]) != (fg["pid"], fg["name"]):
        return {"state": "starting", "reason": "the foreground program is changing, check again"}
    task.setdefault("pid", fg["pid"])
    fingerprint = hashlib.sha256(f"{block}\n{fg['pid']}\n{text}".encode()).hexdigest()
    return {
        "state": state,
        "reason": reason,
        "screen": text,
        "fingerprint": fingerprint,
        "reported": [r["state"] for r in records],
    }


def loading(text):
    """Whether a spinner turns anywhere, so a login or loading screen may still pass by itself."""
    return any(SPINNER.match(s.strip()) for s in text.splitlines())


def starting_up(data, task):
    """Whether this pane is ours and has not been given any work yet."""
    # A pool member starts up once, before its first ticket.
    fresh = task["state"] == "open" and not any(
        t.get("block") == task["block"] for i in data["tasks"].values() for t in [i, *i["history"]]
    )
    single = task["state"] == "prepared" and task["round"] == 1 and not task.get("member")
    return task["created"] and (fresh or single)


def clear_leftover(rex, root, data, task, result):
    """Empty a box that holds nothing but the terminal's own answer. Never touches a draft.

    Grok's welcome page hides that text and shows an empty box until the next key, so its first
    empty box is cleared once as well. Backspace does nothing there when the box really is empty.
    Other keys are not safe, ctrl+u for one resumes another tool's session on that page.
    """
    done = task.get("cleared", 0)
    hidden = result["state"] == "ready" and task["agent"] == "grok" and not done
    if not (hidden or result["reason"] == LEFTOVER) or done >= 3 or not starting_up(data, task):
        return result
    if observe(rex, task)["reason"] != result["reason"]:
        return dict(result, state="starting", reason="the screen changed, check again")
    task["cleared"] = done + 1
    save(root, data)
    rex.run("send-key", "-s", rex.session, "-b", task["block"], *["backspace"] * 120)
    return dict(result, state="starting", reason="cleared the input box, waiting for it to redraw")


def accept_trust(rex, root, data, task, result, trust):
    """Press one key per distinct dialog screen. The caller polls again for the outcome."""
    action, dialog = trust_dialog(result["screen"])
    if not (trust and starting_up(data, task) and task["agent"] in AGENTS):
        return dict(result, reason="the user has to answer the folder trust dialog")
    seen = hashlib.sha256(dialog.encode()).hexdigest()
    done = task["trust_actions"]
    if any(isinstance(a, dict) and a["dialog"] == seen for a in done):
        return dict(
            result, state="starting", reason="chose to trust the folder, waiting for the dialog to close"
        )
    if len(done) >= 10:
        return dict(result, reason="too many trust dialogs, check by hand")
    # Recheck immediately and record the attempt before typing, even on timeout.
    if trust_dialog(observe(rex, task).get("screen", "")) != (action, dialog):
        return dict(result, state="starting", reason="the screen changed, check again")
    done.append({"action": action, "dialog": seen})
    save(root, data)
    rex.run("send" if action == "y" else "send-key", "-s", rex.session, "-b", task["block"], action)
    return dict(result, state="starting", reason="chose to trust the folder, waiting for the dialog to close")


def probe(rex, root, data, ident, trust, show):
    task = holder(data, ident)
    open_member = task["state"] == "open"
    require(
        ("ticket" in task or open_member) and not task.get("closed"),
        "the pane is not registered yet, or already closed",
    )
    if not open_member:
        verify_ticket(root, ident, task)
    previous_pid = task.get("pid")
    try:
        result = observe(rex, task)
        if result["state"] == "blocked" and result["reason"] in ("enter", "up", "down", "y"):
            result = accept_trust(rex, root, data, task, result, trust)
        elif result["state"] == "blocked" and starting_up(data, task) and loading(result["screen"]):
            # Antigravity reports a login while it signs in with saved credentials.
            result["settling"] = True
        else:
            result = clear_leftover(rex, root, data, task, result)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"state": "failed", "reason": str(exc)}
    if previous_pid != task.get("pid"):
        save(root, data)
    if not show:
        result.pop("screen", None)
        result.pop("fingerprint", None)
    return result


def vouchable(result):
    """Whether a person may confirm that the box is empty. Never while the member is known to be busy."""
    return result["reason"] == UNREADABLE and set(result.get("reported", [])) <= {"idle", "done"}


def check_ready(rex, task, checked=None):
    result = observe(rex, task)
    if checked:
        require(result.get("fingerprint") == checked, "the screen changed, check it again")
        if vouchable(result):
            return
    require(result["state"] == "ready", f"not ready, {result['reason']}")


def poll(rex, task, done, seconds):
    end = time.monotonic() + seconds
    while True:
        result = observe(rex, task)
        if done(result) or time.monotonic() >= end:
            return result
        time.sleep(0.3)


def ticket_message(path, key):
    # REX tells every agent at startup to name the session on its first request. The ticket forbids it,
    # but a member may act on that hint before it has opened the ticket.
    rule = "Do not rename the session, the host takes care of it."
    return f"[rex-task] {key} {rule} Follow this ticket and write the reply it asks for {path}"


def unsent(result, task, message):
    """True when the ticket is complete in the input box and only Enter is missing."""
    return (
        set(result.get("reported", [])) <= {"idle", "done"}
        and result["state"] == "starting"
        and squash(composer(result.get("screen", ""), task["agent"])) == squash(message)
    )


def press_enter(rex, task, message, target):
    """Submit only when the box holds exactly this ticket. Never types the text again."""

    def waiting(result):
        return unsent(result, task, message)

    require(
        waiting(poll(rex, task, waiting, 5)),
        "the input box does not match the ticket. Left at sending. Check the screen and the reply, "
        "never send the text again",
    )
    for _ in range(2):
        # Some CLIs swallow an Enter that arrives while the paste is still settling.
        rex.run("send-key", *target, "enter")
        if not waiting(poll(rex, task, lambda r: not waiting(r), 3)):
            return
    raise ValueError("the ticket is still in the input box. Left at sending, check by hand")


def press_enter_checked(rex, task, message, target, acknowledged):
    """The same for a box only a person could read. Its ticket must be on screen in full.

    A submitted ticket stays visible in the conversation, so ask for signs of work instead.
    """

    def waiting(result):
        shown = re.sub("[│┃]", "", squash("\n".join(result.get("screen", "").splitlines()[-40:])))
        calm = result["reason"] != BUSY and set(result.get("reported", [])) <= {"idle", "done"}
        return calm and squash(message) in shown and not acknowledged.exists()

    require(
        waiting(poll(rex, task, waiting, 5)), "the full ticket is not on screen. Left at sending, check first"
    )
    for _ in range(2):
        rex.run("send-key", *target, "enter")
        if not waiting(poll(rex, task, lambda r: not waiting(r), 3)):
            return
    raise ValueError(
        "cannot tell whether the ticket was submitted. Left at sending. Check the screen and the reply, "
        "never send the text again"
    )


def dispatch(rex, root, data, ident, checked):
    task = data["tasks"][ident]
    require(
        task["state"] in ("prepared", "sending") and not task.get("closed"),
        "no ticket is waiting to be sent, do not send twice",
    )
    path, key = verify_ticket(root, ident, task)
    require(not os.path.lexists(path.with_name("reply.md")), "a reply already exists, do not send again")
    message = ticket_message(path, key)
    target = ["-s", rex.session, "-b", task["block"]]

    def submit_typed():
        if checked:
            press_enter_checked(rex, task, message, target, path.with_name("ack.json"))
        else:
            press_enter(rex, task, message, target)

    if task["state"] == "prepared":
        submit = rex.submit
        check_ready(rex, task, checked)
        task["state"] = "sending"
        stamp(task, "sending")
        save(root, data)
        rex.run("send", *target, *(["--submit"] if submit else []), message)
        if not submit:
            submit_typed()
    else:
        # An earlier attempt stopped before Enter. Finish it without retyping.
        if checked:
            require(observe(rex, task).get("fingerprint") == checked, "the screen changed, check it again")
        submit_typed()
    task["state"] = "sent"
    stamp(task, "sent")
    save(root, data)
    return {"state": "sent", "key": key}


def close(rex, root, data, ident, checked):
    task = holder(data, ident)
    owned = []
    if "members" in data:
        require(ident in data["members"], "a pool closes panes by member ID")
        owned = [t for t in data["tasks"].values() if t.get("member") == ident or t.get("pinned") == ident]
        left = [t["state"] for t in owned if t["state"] not in ("accepted", "dropped")]
        require(not left, f"this member still has tasks to accept or rework {left}")
    require(
        task.get("created")
        and task["state"] in ("accepted", "open")
        and not task.get("closed")
        and task["block"] != data["host"]
        and task.get("pid"),
        "only a pane opened by this batch, whose work is accepted, can be closed",
    )
    check_ready(rex, task, checked)
    rex.run("block", "close", "-s", rex.session, task["block"])
    require(task["block"] not in rex.blocks(), "the pane is still there, check it")
    for item in [task, *(t for t in owned if t.get("block") == task["block"])]:
        item["closed"] = True
        stamp(item, "closed")
    save(root, data)
    return {"closed": task["block"]}
