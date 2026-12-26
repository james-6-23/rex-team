"""Find earlier batches and work out how to continue them. Reads only."""

import copy
import os
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path

import batch
import gates
import live
import monitor
import pool
import terminal
import trees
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
        "next": "This old batch has no batch.json. Check index.md, the tickets "
        "and the replies by hand. Do not send again",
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
                broken[str(root)] = f"no readable batch record {exc}"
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
        advice = "No unfinished batch"
    elif len(waiting) == 1:
        advice = f"Only {waiting[0]} is unfinished. Check its goal, then run resume"
    else:
        advice = (
            "Several batches are unfinished. Ask the user which one to continue, do not just take the newest"
        )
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
        return answer(
            "inspect", "The ticket or reply is damaged. Keep the evidence and leave this task alone"
        )
    risks.extend(ignored)
    state = task["state"]
    folder = batch.round_dir(root, ident, task)
    if "ticket" in task:
        evidence.append(f"ticket unchanged {folder / 'task.md'}")
    if "receipt" in probe:
        evidence.append(f"reply {folder / 'reply.md'}  {headline(folder)}")
    if probe.get("ack"):
        evidence.append(f"taken on {probe['ack']['at']}")
    if probe.get("progress"):
        evidence.append(f"progress {probe['progress']['stage']}  {probe['progress']['summary']}")
    if task.get("note"):
        evidence.append(f"note {task['note']}")

    if trees.unmerged(data, ident):
        if task.get("conflict"):
            return answer("decide", "Accepted, but it conflicts with the project. Usually revise it")
        return answer("merge", "Accepted, but not in the project yet", "merge")
    if state == "accepted":
        return answer("skip", "Accepted and the reply is unchanged, skip it")
    if state == "dropped":
        return answer("skip", "Dropped, skip it")
    if "receipt" in probe and "receipt" not in task:
        return answer(
            "collect",
            "A reply arrived but is not registered. Collect it with status, then review that round",
            "status",
        )
    if state == "review" and pool.outstanding(data, ident):
        return answer("schedule", f"Waiting for its review {pool.outstanding(data, ident)}", "schedule")
    if state == "review":
        return answer("review", "Review the reply, attachments and changes, then mark it")
    if state in ("failed", "blocked"):
        return answer(
            "decide",
            "Look at the reason and earlier rounds, then decide by the usual rules whether to revise",
        )
    if name == "stale":
        return answer("retry", "The task changed during the query, run resume again")
    if "members" in data and state in ("planned", "prepared"):
        # Never typed, so the scheduler may still send it once or give it to someone else.
        if state == "prepared" and name not in ("idle", *live.MESSAGES):
            return answer("inspect", "Assigned, but the pane is not idle. Check the member", "probe --show")
        return answer(
            "schedule",
            "Not sent yet. schedule checks its dependencies and members, then sends it once",
            "schedule",
        )
    if state == "planned":
        label = terminal.pane_label(root, ident)
        if panes is None:
            return answer("wait", "Cannot reach Rex. Launch once it is back")
        if any(p.get("label") == label for p in panes):
            risks.append(f"a pane named {label} already exists")
            return answer(
                "inspect", "On record as not started, yet a pane with its name exists. Check by hand"
            )
        anchor = data["host"] if data["layout"] == "here" else None
        if data["layout"] == "shared" and not task["reuse"]:
            anchor, first = terminal.shared_anchor(data, task, [p["block_id"] for p in panes])
            if not (anchor or first):
                return answer("wait", "Launch the first member of the same tab first")
        if anchor and not task["reuse"] and all(p["block_id"] != anchor for p in panes):
            risks.append(f"the pane to split beside is gone {anchor}")
            return answer(
                "inspect", "The pane to split beside is gone. Ask the user where to put the new one"
            )
        return answer("launch", "Not started yet, launch it as planned", "launch")
    if state in ("launching", "binding"):
        if panes is None:
            return answer("wait", "Cannot reach Rex to check the panes. Do not launch again")
        label = terminal.pane_label(root, ident)
        found = [
            p["block_id"]
            for p in panes
            if (p["block_id"] == task["block"] if "block" in task else p.get("label") == label)
        ]
        evidence.append(f"{len(found)} panes match the name {label} or the ID on record {found}")
        if len(found) == 1:
            return answer(
                "adopt", "Exactly one match. Check it, then register it. Do not launch again", "adopt"
            )
        if found or task["reuse"]:
            return answer("inspect", "Cannot tell which pane it is. Leave them alone and check by hand")
        risks.append("the member may have exited right away, or was never created")
        return answer(
            "reset",
            "The pane is not there. Confirm that, return it to not started, then launch",
            "adopt --missing",
        )
    if name in ("gone", "moved", "replaced", "session_missing"):
        risks.append(live.MESSAGES[name])
        if state == "prepared":
            if name == "gone" and task["created"] and task["round"] == 1:
                return answer(
                    "reset",
                    "Never sent, and the pane is gone. Confirm that, then return it to not started",
                    "adopt --missing",
                )
            return answer("inspect", "The member's pane changed. Do not send, ask the user to decide")
        if "members" in data and name == "gone":
            return answer(
                "handover",
                "The member left without a reply. Check what it left behind, "
                "then use handover. The old round is kept",
            )
        return answer(
            "inspect",
            "The ticket was sent, but the member's pane changed. "
            "Keep the round in case a late reply arrives, "
            "and ask the user what to do next",
        )
    if name == "unreachable":
        return answer(
            "wait", "Cannot reach Rex. Replies can still be collected with status, the rest has to wait"
        )
    if name == "waiting":
        return answer(
            "dialog",
            "A dialog is waiting. Continue the same round once it is "
            "handled. Logins, permissions and commands "
            "are up to the user",
            "probe --show",
        )
    if state == "prepared":
        return answer("dispatch", "Check for an empty input box with probe, then dispatch once", "probe")
    if state == "sending" and not probe.get("ack"):
        if view.get("unsent"):
            evidence.append("the full ticket is still in the input box, not submitted")
            return answer(
                "enter",
                "Run dispatch once more. It only presses Enter and does not send the text again",
                "dispatch",
            )
        risks.append("cannot tell whether the text arrived")
        return answer(
            "inspect",
            "Check the screen. If the member is on it, mark it received. "
            "If not, ask the user to decide. Never send again",
            "probe --show",
        )
    if name == "idle":
        risks.append("the pane is idle but there is no reply")
        return answer(
            "inspect",
            "Check the screen and keep waiting for this round. Do not start another",
            "probe --show",
        )
    return answer("watch", "Same round, wait for the reply", "watch")


def plan_member(root, data, name, view, panes):
    member = data["members"][name]
    row = {"agent": member["agent"], "state": member["state"], "block": member.get("block"), **view}
    label = terminal.pane_label(root, name)
    found = [p["block_id"] for p in panes or [] if p.get("label") == label or p["block_id"] == row["block"]]
    row["found"] = found
    busy = pool.current(data, name)
    command = None
    if member.get("closed"):
        action, advice = "skip", "The pane is closed"
    elif panes is None:
        action, advice = "wait", "Cannot reach Rex to check the panes. Do not launch again"
    elif member["state"] == "planned" and found:
        action, advice = "inspect", "On record as not started, yet a pane with its name exists. Check by hand"
    elif member["state"] == "planned":
        action, advice, command = "launch", "Not started yet, launch it as planned", ["launch"]
    elif member["state"] in ("launching", "binding") and len(found) == 1:
        action, advice, command = (
            "adopt",
            "Exactly one match. Check it, then register it. Do not launch again",
            ["adopt"],
        )
    elif found and (len(found) > 1 or view["terminal"] in live.URGENT):
        action, advice = "inspect", "Cannot tell which pane it is, or it needs someone to look"
    elif found:
        action, advice = "keep", "The member is still there, do not launch again"
    elif busy and data["tasks"][busy]["state"] != "prepared":
        action, advice = (
            "inspect",
            f"The pane is gone, but {busy} was sent and its files "
            f"are frozen. Check and handover {busy} first",
        )
    elif busy:
        action, advice = (
            "schedule",
            f"Take back {busy}, which was never sent, with schedule --apply. Then start the member again",
        )
    elif member["reuse"]:
        action, advice = "inspect", "The reused pane is gone, ask the user to decide"
    else:
        action, advice = "reset", "The pane is gone. Confirm that, return it to not started, then launch"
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
        require(os.path.lexists(root / "index.md"), "no batch record in this folder")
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
        "next": "This is only a list. No batch or pane was changed. "
        "Check each item before running its command, "
        "inspect and dialog first",
    }
    if "members" in data:
        seen = live.observe_all(data, root, list(data["members"]))
        result["members"] = {m: plan_member(root, data, m, seen[m], panes) for m in data["members"]}
        result["waiting"] = pool.assign(data, seen)[1]
        result["integration"] = gates.latest(data)
        result.update({k: data[k] for k in gates.PLAN_FIELDS if k in data})
    if data.get("archived"):
        result["archived"] = data["archived"]
    if data["mode"] == "discussion":
        result["note"] = (
            "The first round of a round table stays independent. "
            "Only a follow-up may mention what others said"
        )
    return result
