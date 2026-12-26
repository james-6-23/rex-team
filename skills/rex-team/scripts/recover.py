"""Find earlier batches and work out how to continue them. Reads only."""

import copy
import os
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path

import batch
import live
import monitor
import pool
import terminal
from batch import read_file, require

OPEN = ("planned", "launching", "binding", "prepared", *monitor.DELIVERED, "review", "failed", "blocked")


def same_path(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normpath(a) == os.path.normpath(b)


def last_activity(root, data):
    """Newest evidence of work. Viewing a batch rewrites batch.json, so its own time proves nothing."""
    seen = [batch.when(data["created_at"])] if data.get("created_at") else []
    for ident, task in data["tasks"].items():
        for item in [*task["history"], task]:
            seen += [batch.when(t) for t in (item.get("times") or {}).values()]
            folder = batch.round_dir(root, ident, item)
            for path in (folder / n for n in ("task.md", "ack.json", "progress.json", "reply.md")):
                try:
                    seen.append(datetime.fromtimestamp(path.lstat().st_mtime, timezone.utc))
                except OSError:
                    continue
    return max(seen).astimezone().isoformat(timespec="seconds") if seen else None


def legacy(root):
    """A batch from before batch.json existed. Only a person can judge what its files mean."""
    found = sorted(p for p in root.rglob("*.md") if p.name in ("task.md", "reply.md") and not p.is_symlink())
    return {
        "batch": str(root),
        "legacy": True,
        "index": str(root / "index.md"),
        "files": [str(p) for p in found],
        "next": "旧版批次没有 batch.json。请对照 index.md、工单和回执人工核对，不要重复投递",
    }


def listing(project, server, everything):
    project = os.path.realpath(project)
    rows, old, broken, elsewhere, archived = [], [], {}, 0, 0
    base = batch.BASE
    for root in sorted(base.glob("B-*")) if base.is_dir() else []:
        if root.is_symlink() or not root.is_dir():
            continue
        if not os.path.lexists(root / "batch.json"):
            try:
                text = read_file(root / "index.md")[0]
            except (OSError, ValueError) as exc:
                broken[str(root)] = f"没有可读的批次记录 {exc}"
                continue
            if everything or re.search(re.escape(project) + r"(?![\w.-])", text):
                old.append({k: v for k, v in legacy(root).items() if k != "files"})
            else:
                elsewhere += 1
            continue
        try:
            _, data = batch.load(root.resolve())
            homes = [data["project"], *(t["project"] for t in data["tasks"].values())]
            if (data["server"] or None) != (server or None) or not any(same_path(h, project) for h in homes):
                elsewhere += 1
                continue
            if data.get("archived") and not everything:
                archived += 1
                continue
            states = [t["state"] for t in data["tasks"].values()]
            row = {
                "id": data["id"],
                "batch": str(root.resolve()),
                "goal": data["goal"],
                "mode": data["mode"],
                "session": data["session"],
                "session_label": data["original_label"],
                "created_at": data.get("created_at"),
                "last_activity": last_activity(root, data),
                "open": sum(s in OPEN for s in states),
                "states": {s: states.count(s) for s in dict.fromkeys(states)},
            }
            if data.get("archived"):
                row["archived"] = data["archived"]
            rows.append(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            broken[str(root)] = str(exc)
    rows.sort(
        key=lambda r: batch.when(r["last_activity"]).timestamp() if r["last_activity"] else 0, reverse=True
    )
    waiting = [r["id"] for r in rows if r["open"] and "archived" not in r]
    if not waiting:
        advice = "没有未决批次"
    elif len(waiting) == 1:
        advice = f"只有 {waiting[0]} 未决，核对目标后可 resume"
    else:
        advice = "有多个未决批次，请用户指定要继续哪一个，不要直接选最新的"
    return {
        "project": project,
        "server": server,
        "batches": rows,
        "unfinished": waiting,
        "legacy": old,
        "broken": broken,
        "hidden": {"other_project_or_host": elsewhere, "archived": archived},
        "next": advice,
    }


def past(root, ident, task):
    rows = []
    for item in task["history"]:
        row = {k: item[k] for k in ("round", "member", "state", "note", "followup") if k in item}
        row["reply"] = str(batch.round_dir(root, ident, item) / "reply.md")
        rows.append(row)
    return rows


def headline(folder):
    try:
        return read_file(folder / "reply.md")[0].splitlines()[0]
    except (OSError, ValueError, IndexError):
        return None


def plan_task(root, data, ident, view, panes):
    """Decide one task's next step from what is on disk and on screen. Changes nothing."""
    task = data["tasks"][ident]
    name = view["terminal"]
    evidence, risks = [], []

    def answer(action, advice, command=None):
        row = {k: task[k] for k in ("agent", "member", "round", "state", "block") if k in task}
        row.update(terminal=name, evidence=evidence, risks=risks, action=action, advice=advice)
        if command:
            verb, *flags = command.split()
            target = [str(root)] if verb in ("status", "schedule") else [str(root), ident]
            row["command"] = shlex.join([verb, *target, *flags])
        if task["history"]:
            row["history"] = past(root, ident, task)
        return row

    if view.get("detail") and "receipt" not in task:
        risks.append(view["detail"])
    probe = copy.deepcopy(task)
    try:
        ignored = monitor.collect(root, ident, probe)
    except (OSError, ValueError) as exc:
        risks.append(str(exc))
        return answer("inspect", "工单或回执异常，保留证据，停止操作该任务")
    risks.extend(ignored)
    state = task["state"]
    folder = batch.round_dir(root, ident, task)
    if "ticket" in task:
        evidence.append(f"工单未改动 {folder / 'task.md'}")
    if "receipt" in probe:
        evidence.append(f"回执 {folder / 'reply.md'}  {headline(folder)}")
    if probe.get("ack"):
        evidence.append(f"已接单 {probe['ack']['at']}")
    if probe.get("progress"):
        evidence.append(f"进展 {probe['progress']['stage']}  {probe['progress']['summary']}")
    if task.get("note"):
        evidence.append(f"记录 {task['note']}")

    if state == "accepted":
        return answer("skip", "已验收且回执未变化，跳过")
    if state == "dropped":
        return answer("skip", "已放弃，跳过")
    if "receipt" in probe and "receipt" not in task:
        return answer("collect", "回执已到但未登记，先 status 收取，再复核原轮", "status")
    if state == "review" and pool.outstanding(data, ident):
        return answer("schedule", f"等待交叉审查 {pool.outstanding(data, ident)}", "schedule")
    if state == "review":
        return answer("review", "复核回执、附件和改动后再 mark")
    if state in ("failed", "blocked"):
        return answer("decide", "查看原因和历史轮次，按原规则决定是否 revise")
    if name == "stale":
        return answer("retry", "查询期间任务有更新，重新执行 resume")
    if "members" in data and state in ("planned", "prepared"):
        # Never typed, so the scheduler may still send it once or give it to someone else.
        if state == "prepared" and name not in ("idle", *live.MESSAGES):
            return answer("inspect", "已分配但终端未空闲，核对成员现场", "probe --show")
        return answer("schedule", "尚未投递，由 schedule 核对依赖和成员后投递一次", "schedule")
    if state == "planned":
        label = terminal.pane_label(root, ident)
        if panes is None:
            return answer("wait", "Rex 不可达，恢复连接后再启动")
        if any(p.get("label") == label for p in panes):
            risks.append(f"已有同名终端 {label}")
            return answer("inspect", "记录为未启动但现场已有同名终端，人工核对")
        anchor = data["host"] if data["layout"] == "here" else None
        if data["layout"] == "shared" and not task["reuse"]:
            anchor, first = terminal.shared_anchor(data, task, [p["block_id"] for p in panes])
            if not (anchor or first):
                return answer("wait", "先启动同一 tab 的首位成员")
        if anchor and not task["reuse"] and all(p["block_id"] != anchor for p in panes):
            risks.append(f"分屏所依附的终端 {anchor} 已不存在")
            return answer("inspect", "布局锚点已消失，请用户决定新的终端位置")
        return answer("launch", "尚未启动，按原计划启动", "launch")
    if state in ("launching", "binding"):
        if panes is None:
            return answer("wait", "Rex 不可达，无法核对现场，不要重新启动")
        label = terminal.pane_label(root, ident)
        found = [
            p["block_id"]
            for p in panes
            if (p["block_id"] == task["block"] if "block" in task else p.get("label") == label)
        ]
        evidence.append(f"按标签 {label} 和已有 ID 找到 {len(found)} 个终端 {found}")
        if len(found) == 1:
            return answer("adopt", "唯一匹配，核实后补登记，不重新启动", "adopt")
        if found or task["reuse"]:
            return answer("inspect", "无法唯一确定终端，保留现场并人工核对")
        risks.append("成员可能启动后立即退出，或从未创建")
        return answer("reset", "现场没有该终端。确认后退回待启动，再 launch", "adopt --missing")
    if name in ("gone", "moved", "replaced", "session_missing"):
        risks.append(live.MESSAGES[name])
        if state == "prepared":
            if name == "gone" and task["created"] and task["round"] == 1:
                return answer("reset", "从未投递且终端已不存在。确认后退回待启动", "adopt --missing")
            return answer("inspect", "成员现场已变化，不要投递，请用户决定")
        if "members" in data and name == "gone":
            return answer("handover", "成员已退出且没有回执。核对残留改动后用 handover 交给替补，旧轮保留")
        return answer("inspect", "工单已投递但成员现场已变化。保留原轮等待可能的迟到回执，请用户决定后续")
    if name == "unreachable":
        return answer("wait", "Rex 不可达，回执仍可用 status 收取，其他操作等恢复连接")
    if name == "waiting":
        return answer(
            "dialog", "终端有弹窗等待处理，处理后继续原轮。登录、权限和命令请求交给用户", "probe --show"
        )
    if state == "prepared":
        return answer("dispatch", "先 probe 核实空输入框，再 dispatch 一次", "probe")
    if state == "sending" and not probe.get("ack"):
        if view.get("unsent"):
            evidence.append("完整工单仍在输入框，尚未提交")
            return answer("enter", "再执行一次 dispatch，只补 Enter，不重发正文", "dispatch")
        risks.append("无法确认正文是否送达")
        return answer(
            "inspect", "核对画面。成员在处理就 mark received，否则请用户决定，禁止重发", "probe --show"
        )
    if name == "idle":
        risks.append("终端空闲但没有回执")
        return answer("inspect", "核对画面，继续等原轮回执，不另开一轮", "probe --show")
    return answer("watch", "继续原轮，等待回执", "watch")


def plan_member(root, data, name, view, panes):
    member = data["members"][name]
    row = {"agent": member["agent"], "state": member["state"], "block": member.get("block"), **view}
    label = terminal.pane_label(root, name)
    found = [p["block_id"] for p in panes or [] if p.get("label") == label or p["block_id"] == row["block"]]
    row["found"] = found
    busy = pool.current(data, name)
    command = None
    if member.get("closed"):
        action, advice = "skip", "终端已关闭"
    elif panes is None:
        action, advice = "wait", "Rex 不可达，无法核对现场，不要重新启动"
    elif member["state"] == "planned" and found:
        action, advice = "inspect", "记录为未启动但现场已有同名终端，人工核对"
    elif member["state"] == "planned":
        action, advice, command = "launch", "尚未启动，按原计划启动", ["launch"]
    elif member["state"] in ("launching", "binding") and len(found) == 1:
        action, advice, command = "adopt", "唯一匹配，核实后补登记，不重新启动", ["adopt"]
    elif found and (len(found) > 1 or view["terminal"] in live.URGENT):
        action, advice = "inspect", "终端无法唯一确定，或需要人工处理"
    elif found:
        action, advice = "keep", "成员仍在，不要重新启动"
    elif busy and data["tasks"][busy]["state"] != "prepared":
        action, advice = (
            "inspect",
            f"终端已不存在，但 {busy} 已投递，相关写入已冻结。先核对并 handover {busy}，再处理该成员",
        )
    elif busy:
        action, advice = "schedule", f"先用 schedule --apply 收回未投递的 {busy}，再重新启动成员"
    elif member["reuse"]:
        action, advice = "inspect", "复用的终端已不存在，请用户决定"
    else:
        action, advice = "reset", "终端已不存在。确认后退回待启动，再 launch"
        command = ["adopt", "--missing"]
    row.update(action=action, advice=advice)
    if command:
        row["command"] = shlex.join([command[0], str(root), name, *command[1:]])
    return row


def resume(directory):
    """Build the recovery list. Running it twice gives the same list and leaves no trace."""
    path = Path(directory)
    if not os.path.lexists(path / "batch.json"):
        root = batch.locate(path)
        require(os.path.lexists(root / "index.md"), "目录中没有批次记录")
        return legacy(root)
    root, data, views = live.snapshot(path, collect=False)
    session = {"id": data["session"], "original_label": data["original_label"]}
    host = {"recorded": data["host"], "previous": data.get("previous_hosts", [])}
    panes = None
    try:
        rex = terminal.Rex(data["server"], data["session"])
        session.update(state="found", label=rex.inspect())
        panes = rex.everywhere()
        host["present"] = any(p["block_id"] == data["host"] for p in panes) if data["host"] else None
    except live.FAILURES as exc:
        problem = live.failure(exc)
        session.update(state=problem["terminal"], detail=problem["detail"])
    if session["state"] == "session_missing":
        panes = None
    tasks = {ident: plan_task(root, data, ident, views[ident], panes) for ident in data["tasks"]}
    result = {
        "batch": str(root),
        "goal": data["goal"],
        "mode": data["mode"],
        "layout": data["layout"],
        "deadline": data["deadline"],
        "deadline_at": data.get("deadline_at"),
        "session": session,
        "host": host,
        "progress": live.overview(data),
        "tasks": tasks,
        "next": "只生成了恢复清单，没有改动批次或终端。逐项核对后再执行 command，先处理 inspect 和 dialog",
    }
    if "members" in data:
        seen = live.observe_all(data, root, list(data["members"]))
        result["members"] = {m: plan_member(root, data, m, seen[m], panes) for m in data["members"]}
        result["waiting"] = pool.assign(data, seen)[1]
        result["integration"] = pool.integration(data)
    if data.get("archived"):
        result["archived"] = data["archived"]
    if data["mode"] == "discussion":
        result["note"] = "圆桌首轮仍须相互独立，不要把其他成员的答案或进展写进追问以外的消息"
    return result
