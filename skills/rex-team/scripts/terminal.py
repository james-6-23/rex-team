"""REX CLI adapter. Never select a pane by focus or inherited shell state."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from functools import cached_property
from pathlib import Path

from batch import AGENTS, paths, render, require, save, verify_ticket


class Rex:
    def __init__(self, server=None, session=None):
        self.session = session
        binary = shutil.which("rex")
        if not binary and os.getenv("REX_BIN_DIR"):
            binary = shutil.which(str(Path(os.environ["REX_BIN_DIR"]) / "rex"))
        require(binary, "找不到 rex")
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
            raise RuntimeError(p.stderr.strip() or f"rex {args[0]} 返回 {p.returncode}")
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
        require(session["session_id"] == self.session, "请使用完整的 session ID")
        return session.get("label", "")

    def blocks(self):
        return {b["block_id"]: b for b in self.json("block", "ls", "-s", self.session, "--json")["blocks"]}

    def target(self, block):
        row = self.blocks().get(block)
        require(
            row and row.get("window_id") and row["creator_name"] == "com.superlogical.terminal",
            f"找不到指定会话内的终端，请核实完整 ID {block}",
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
        return "\n".join(text.rstrip().splitlines()[-60:]), alternate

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
        else:
            require(not host, "-b 必须与 -s 一起使用")
            result["sessions"] = self.json("ls", "--json")["sessions"]
        return result


def launch(rex, root, data, ident, cli_args, interactive):
    task = data["tasks"][ident]
    require(task["state"] == "planned", "已尝试创建，先核实索引和现场，不要重复启动")
    label = f"{root.name}-{ident.replace('/', '-')}"
    existing = rex.blocks()
    if task["reuse"]:
        block = task["reuse"]
        require(not cli_args and not interactive, "复用时不可传启动参数")
        rex.target(block)
        require(all(t.get("block") != block for t in data["tasks"].values()), "成员 block 已占用")
    else:
        require(not any(b.get("label") == label for b in existing.values()), "同名终端已存在")
        anchor = None
        if data["layout"] == "here":
            anchor = data["host"]
        elif data["layout"] == "shared":
            first = next(t for t in data["tasks"].values() if not t["reuse"])
            if task is not first:
                anchor = first.get("block")
                require(anchor, "请先创建新 tab 的首位成员")
        args = ["split" if anchor else "run", "-s", rex.session]
        if anchor:
            rex.target(anchor)
            args.extend(["-b", anchor, "--split=right"])
        if interactive:
            args.append("--interactive")
        args += ["--focus=false", "--cwd", task["project"], "--label", label, "--json", "--", task["agent"]]
        if task["agent"] in ("codex", "agy"):
            args += ["--add-dir", str(root / ident)]
        # The client may time out after the server already created the pane.
        task.update(state="launching", label=label)
        save(root, data)
        result = rex.json(*args, *cli_args)
        (block,) = result["block_ids"]
        require(block not in existing and block != anchor, "创建结果异常，勿重试")
    task.update(block=block, created=not task["reuse"], state="binding")
    save(root, data)
    row = rex.target(block)
    if task["created"]:
        require(row.get("label") == label, "新终端标签不符")
    task["window"] = row["window_id"]
    render(root, data, ident)
    save(root, data)
    return {"block": block, "window": task["window"], "task": str(paths(root, ident, task)[0] / "task.md")}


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
        "终端已移动或更名",
    )
    process = rex.call(block, "process")
    require(process.get("last_exit") is None, "成员进程已退出")
    fg = process.get("foreground") or {}
    if not fg or not matches(fg, task["agent"]):
        require("pid" not in task, "前台进程已切换")
        return None
    require(fg.get("cwd") and Path(fg["cwd"]).resolve() == Path(task["project"]), "成员工作目录不符")
    require(fg["pid"] == task.get("pid", fg["pid"]), "成员进程已更换")
    return fg


def states(rex, block, fg):
    records = rex.call(block, "program_status")["records"]
    return [r for r in records if not r.get("owner") or all(r["owner"][k] == fg[k] for k in ("name", "pid"))]


# Restrict automatic actions to known directory dialogs, never arbitrary "trust" text.
DIALOG = re.compile(
    r"(?i)(?:do you trust (?:the (?:contents|files) (?:of|in) )?"
    r"(?:this (?:folder|directory|workspace|project)|the files in this folder)"
    r"|(?:quick safety check:\s*)?is this a project you created or one you trust)\??"
)
OPTIONS = re.compile(
    r"^(?P<cursor>[❯›>]\s*)?(?:\d+\.\s*)?"
    r"(?P<answer>(?:yes,?\s+)?(?:i )?trust (?:this |the )?(?:folder|workspace|project|directory)"
    r"|no,? (?:exit|i do(?:n't| not) trust (?:this )?(?:folder|directory|workspace|project)))$",
    re.IGNORECASE,
)
DANGER = re.compile(
    r"(?i)\b(?:allow (?:this|once)|permission required|approve|run command|"
    r"sign in|log in|enter (?:your )?password|authenticate|authorize)\b|登录|是否允许|批准执行"
)
FOOTER = re.compile(
    r"(?i)^(?:[─━╰╯│\s]+|(?:enter to (?:select|confirm)|esc to cancel|"
    r"\? for shortcuts|shift\+tab to cycle).*)$"
)


def trust_action(text, project, agent):
    lines = [s.strip() for s in text.splitlines() if s.strip() and not FOOTER.fullmatch(s.strip())]
    if DANGER.search(text) or lines.count(project) != 1:
        return None
    if any(s.startswith(("/", "~/")) and s != project for s in lines):
        return None
    if sum(bool(DIALOG.fullmatch(s)) for s in lines) != 1:
        return None
    if (
        agent == "grok"
        and len(lines) >= 2
        and re.fullmatch(r"Yes, proceed\s+y", lines[-2])
        and re.fullmatch(r"No, exit\s+n", lines[-1])
    ):
        return "y"
    options = [OPTIONS.fullmatch(s) for s in lines[-2:]]
    if len(options) != 2 or not all(options):
        return None
    positive = [not opt["answer"].lower().startswith("no") for opt in options]
    selected = [i for i, opt in enumerate(options) if opt["cursor"]]
    if sum(positive) == 1 and len(selected) == 1:
        i = selected[0]
        return "enter" if positive[i] else ("down" if i == 0 else "up")
    return None


def classify(text, records, project, agent, active):
    states_seen = {r["state"] for r in records}
    if "error" in states_seen:
        return "failed", "程序报告错误"
    if any(r.get("kind") in ("auth", "permission", "question") for r in records):
        return "blocked", "等待用户处理"
    if "working" in states_seen and "blocked" in states_seen:
        return "blocked", "存在待处理的子任务"
    if "working" in states_seen:
        return "starting", "成员忙碌"
    tail = [s.strip() for s in text.splitlines() if s.strip()][-8:]
    if DANGER.search("\n".join(tail)):
        return "blocked", "需核对授权或登录画面"
    while tail and FOOTER.fullmatch(tail[-1]):
        tail.pop()
    empty = tail and tail[-1] in (">", "❯", "›")
    if empty and states_seen <= {"idle", "done"}:
        return "ready", "空输入框"
    if "blocked" in states_seen or DIALOG.search("\n".join(tail)):
        action = trust_action(text, project, agent) if active and states_seen <= {"blocked"} else None
        if action and (agent != "grok" or "blocked" in states_seen):
            return "blocked", action
        return "blocked", "需人工核对当前弹窗"
    return "starting", "未识别空输入框"


def observe(rex, task):
    fg = identity(rex, task)
    if not fg:
        return {"state": "starting", "reason": "等待预期 CLI 启动"}
    block = task["block"]
    # Read status after the screen. Startup wrappers can exec a new program under
    # the same PID while these separate CLI queries are in flight.
    text, active = rex.screen(block)
    records = states(rex, block, fg)
    current = identity(rex, task)
    if not current or (current["pid"], current["name"]) != (fg["pid"], fg["name"]):
        return {"state": "starting", "reason": "前台程序正在切换，需重新检查"}
    task.setdefault("pid", fg["pid"])
    state, reason = classify(text, records, task["project"], task["agent"], active)
    fingerprint = hashlib.sha256(f"{block}\n{fg['pid']}\n{text}".encode()).hexdigest()
    return {
        "state": state,
        "reason": reason,
        "screen": text,
        "fingerprint": fingerprint,
        "reported": [r["state"] for r in records],
    }


def probe(rex, root, data, ident, trust, show):
    task = data["tasks"][ident]
    require("ticket" in task and not task.get("closed"), "尚未绑定或已关闭")
    verify_ticket(root, ident, task)
    previous_pid = task.get("pid")
    while True:
        try:
            result = observe(rex, task)
        except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            return {"state": "failed", "reason": str(exc)}
        action = result["reason"]
        if result["state"] == "blocked" and action in ("enter", "up", "down", "y"):
            allowed = (
                trust
                and task["created"]
                and task["state"] == "prepared"
                and task["round"] == 1
                and task["agent"] in AGENTS
            )
            actions = task["trust_actions"]
            if not allowed or action in actions or (actions and action != "enter"):
                result["reason"] = "目录信任未授权、重复或状态不确定"
                break
            # Recheck immediately and record the attempt before typing, even on timeout.
            if observe(rex, task) != result:
                result = {"state": "blocked", "reason": "画面已变化，请重新检查"}
                break
            actions.append(action)
            save(root, data)
            rex.run("send" if action == "y" else "send-key", "-s", rex.session, "-b", task["block"], action)
        else:
            break
        time.sleep(0.3)
    if previous_pid != task.get("pid"):
        save(root, data)
    if not show:
        result.pop("screen", None)
        result.pop("fingerprint", None)
    return result


def check_ready(rex, task, checked=None):
    result = observe(rex, task)
    if checked:
        require(result.get("fingerprint") == checked, "画面已变化，需重新核实")
        if result["reason"] == "未识别空输入框" and set(result["reported"]) <= {"idle", "done"}:
            return
    require(result["state"] == "ready", f"未就绪 {result['reason']}")


def pending_input(text, message):
    """Permit line wrapping and recognized footers, never extra input or a new prompt."""
    lines = text.rstrip().splitlines()
    while lines and FOOTER.fullmatch(lines[-1].strip()):
        lines.pop()
    joined = "".join("".join(lines).split())
    expected = "".join(message.split())
    return joined.count(expected) == 1 and any(joined.endswith(p + expected) for p in (">", "❯", "›"))


def dispatch(rex, root, data, ident, checked):
    task = data["tasks"][ident]
    require(task["state"] == "prepared" and not task.get("closed"), "没有待投递工单，勿重复发送")
    path, key = verify_ticket(root, ident, task)
    require(not os.path.lexists(path.with_name("reply.md")), "回执已存在，禁止重发")
    block = task["block"]
    message = f"[rex-task] {key} 请读取并执行工单，按约定写回执 {path}"
    target = ["-s", rex.session, "-b", block]
    submit = rex.submit
    check_ready(rex, task, checked)
    task["state"] = "sending"
    save(root, data)
    if submit:
        rex.run("send", *target, "--submit", message)
    else:
        rex.run("send", *target, message)
        time.sleep(1)
        result = observe(rex, task)
        text = result.get("screen", "")
        # The paste can wrap. Submit only if the entire pending message is still visible.
        require(
            set(result.get("reported", [])) <= {"idle", "done"}
            and result["state"] == "starting"
            and result["reason"] == "未识别空输入框"
            and pending_input(text, message),
            "无法确认粘贴内容，已停在 sending，核对画面与回执，切勿重发",
        )
        rex.run("send-key", *target, "enter")
    task["state"] = "sent"
    save(root, data)
    return {"state": "sent", "key": key}


def close(rex, root, data, ident, checked):
    task = data["tasks"][ident]
    require(
        task["created"]
        and task["state"] == "accepted"
        and not task.get("closed")
        and task["block"] != data["host"]
        and task.get("pid"),
        "仅关闭本批新建且已验收的成员终端",
    )
    check_ready(rex, task, checked)
    rex.run("block", "close", "-s", rex.session, task["block"])
    require(task["block"] not in rex.blocks(), "终端仍存在，请核对现场")
    task["closed"] = True
    save(root, data)
    return {"closed": task["block"]}
