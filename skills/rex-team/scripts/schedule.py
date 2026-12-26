"""Turn the pool's decisions into at most one delivery per round."""

import time

import batch
import changes
import gates
import live
import monitor
import pool
import terminal
import trees
from batch import now, require

LOST = ("gone", "moved", "replaced")


def view_of(data, checked):
    """Terminal state of every member, queried without the batch lock."""
    root = batch.BASE / data["id"]
    ready = [m for m, v in data["members"].items() if v["state"] == "open" and not v.get("closed")]
    views = live.observe_all(data, root, ready) if ready else {}
    for name, seen in checked.items():
        # The host looked at this very screen and found the input box empty.
        if name in views and views[name].get("fingerprint") == seen:
            views[name] = {"terminal": "idle"}
    return views


def parse_checked(items, data, apply):
    """Turn M01=fingerprint pairs into a table."""
    pairs = [item.partition("=") for item in items or []]
    require(not pairs or apply, "--checked only works together with --apply")
    for name, _, seen in pairs:
        require(name in data["members"] and seen, "write --checked as member=fingerprint")
    return {name: seen for name, _, seen in pairs}


def advice(data, ready, applied, views, waiting):
    states = {i: t["state"] for i, t in data["tasks"].items()}
    owed = [
        i
        for i, task in data["tasks"].items()
        if task.get("review_of") and batch.outdated(data, i) and states[task["review_of"]] == "review"
    ]
    stuck = [m for m, v in views.items() if v["terminal"] == "waiting" and not pool.current(data, m)]
    if stuck:
        return f"Members show a dialog. Handle each with probe first {stuck}, then run schedule again"
    if ready and not applied:
        return "Check the list, then add --apply to send"
    merging = [i for i in states if trees.unmerged(data, i)]
    stuck = [i for i in merging if data["tasks"][i].get("conflict")]
    if stuck:
        return f"These conflict with the project. Use revise to have them redone on the current files {stuck}"
    if merging:
        return f"Accepted, but not in the project yet. Run merge for each {merging}"
    number = gates.due(data)
    if number:
        last = gates.latest(data, number)
        if last and last["current"]:
            return (
                f"Milestone {number} did not pass. Reopen the affected tasks with revise {last['affected']}"
            )
        check = data["milestones"][number - 1]["check"]
        return (
            f"Milestone {number} is settled. Run its check in the project ({check}), "
            f"then record the result with integrate --milestone {number}"
        )
    if all(s in gates.SETTLED for s in states.values()):
        last = gates.latest(data)
        if last and last["current"] and last["result"] == "failed":
            return f"Integration failed. Reopen the affected tasks with revise {last['affected']}"
        old = gates.outdated_audit(data)
        if old:
            return f"The work changed since the audit. Use revise to have {old} look again"
        if not last or not last["current"]:
            return (
                "All tasks are settled. Run an integration check against the goal and criteria of the "
                "batch, then record the result with integrate"
            )
        return "Integration passed. Run report and archive"
    if owed:
        return f"A new version was delivered. Use revise to have {owed} review it again"
    if any(s in monitor.DELIVERED for s in states.values()):
        return "Wait for replies with watch, review them, then run schedule again"
    unread = [m for m, v in views.items() if v.get("fingerprint") and not pool.current(data, m)]
    if unread:
        return (
            f"Cannot read the input box of {unread}. Check with probe --show that it is empty, "
            "then vouch for it with --apply --checked member=fingerprint"
        )
    if settling(data, views, waiting):
        return "Members are still finishing up. Run schedule again once their panes are idle"
    if any(s in pool.UNSETTLED for s in states.values()):
        return (
            "Nothing is out with a member. Handle the tasks in review, "
            "failed or blocked, then run schedule again"
        )
    return "Nothing can be sent. Handle the reasons listed under waiting"


def hand_over(root, data, views):
    """Under the lock: take back stale tickets, then record new assignments."""
    released, errors = [], {}
    for ident, task in data["tasks"].items():
        if task["state"] != "prepared":
            continue
        try:
            require(views.get(task["member"], {}).get("terminal") not in LOST, "the member's pane changed")
            pool.verify(root, data, ident)
        except (ValueError, OSError):
            # It was never typed, so giving it to someone else can't run it twice.
            pool.release(root, data, ident)
            released.append(ident)
    chosen, _ = pool.assign(data, views)
    for item in chosen:
        try:
            pool.allocate(root, data, item["task"], item["member"])
        except (ValueError, OSError) as exc:
            errors[item["task"]] = str(exc)
    return released, errors


def dispatch(rex, root, data, ident, checked=None):
    pool.verify(root, data, ident)
    task = data["tasks"][ident]
    if task.get("member") and task["state"] == "prepared":
        changes.begin(root, ident, task)
    result = terminal.dispatch(rex, root, data, ident, checked)
    if task.get("member"):
        data["members"][task["member"]].setdefault("pid", task["pid"])
        batch.save(root, data)
    return result


def deliver(directory, views, blocks, checked):
    """Assign under one lock, then type each ticket under its own, so others can work in between."""
    sent, errors = [], {}
    with batch.locked(directory) as (root, data):
        for name, member in data["members"].items():
            if member.get("block") != blocks[name]:
                views[name] = {"terminal": "stale"}
        released, errors = hand_over(root, data, views)
        queue = [i for i, t in data["tasks"].items() if t["state"] == "prepared"]
    for ident in queue:
        with batch.locked(directory) as (root, data):
            task = data["tasks"][ident]
            if task["state"] != "prepared":
                continue  # Another scheduler got here first.
            try:
                rex = terminal.Rex(data["server"], data["session"])
                dispatch(rex, root, data, ident, checked.pop(task["member"], None))
                sent.append({"task": ident, "member": task["member"], "round": task["round"]})
            except live.FAILURES as exc:
                errors[ident] = str(exc)
    return sent, released, errors


def settling(data, views, waiting):
    """Members often need a few seconds after their receipt before the prompt is free."""
    busy = [
        m
        for m, v in views.items()
        if v["terminal"] in ("working", "unknown", "starting") and not pool.current(data, m)
    ]
    return any(
        all(w["code"] == "member" for w in why) and set(busy) & set(pool.candidates(data, ident))
        for ident, why in waiting.items()
    )


def schedule(directory, apply=False, timeout=0, checked=()):
    require(0 <= timeout < float("inf"), "the timeout must be a finite number of seconds, zero or more")
    end = time.monotonic() + timeout
    sent, released, vouched = [], [], None
    while True:
        data, collected = monitor.scan(directory)
        root = batch.locate(directory)
        require(
            "members" in data, "this batch gives each member one fixed task, so there is no pool to schedule"
        )
        require(not apply or not data.get("archived"), "the batch is archived")
        if vouched is None:
            vouched = parse_checked(checked, data, apply)
        views, errors = view_of(data, vouched), dict(collected["errors"])
        if apply:
            blocks = {m: v.get("block") for m, v in data["members"].items()}
            done, back, failed = deliver(directory, views, blocks, vouched)
            sent += done
            released += back
            errors.update(failed)
            _, data = batch.load(root)
        ready, waiting = pool.assign(data, views)
        if errors or time.monotonic() >= end or not settling(data, views, waiting):
            break
        time.sleep(1)
    free = pool.available(data, views)
    result = {
        "batch": str(root),
        "applied": apply,
        "checked_at": now().isoformat(timespec="seconds"),
        "dispatched": sent,
        "released": released,
        "ready": ready,
        "waiting": waiting,
        "active": {i: t["member"] for i, t in data["tasks"].items() if t["state"] in pool.ACTIVE},
        "members": {
            m: {"agent": v["agent"], "free": free[m] is None, "reason": free[m]}
            for m, v in data["members"].items()
        },
        "max_parallel": data["max_parallel"],
        "progress": live.overview(data),
        "errors": errors,
        "next": advice(data, ready, apply, views, waiting),
    }
    for name in ("unverified", "over_limit"):
        if name in collected:
            result[name] = collected[name]
    return result
