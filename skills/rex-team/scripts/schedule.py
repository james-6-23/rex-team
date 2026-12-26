"""Turn the pool's decisions into at most one delivery per round."""

import time

import batch
import changes
import live
import monitor
import pool
import terminal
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
    require(not pairs or apply, "--checked 只能与 --apply 一起使用")
    for name, _, seen in pairs:
        require(name in data["members"] and seen, "--checked 的格式为 成员编号=画面指纹")
    return {name: seen for name, _, seen in pairs}


def advice(data, ready, applied, views, waiting):
    states = {i: t["state"] for i, t in data["tasks"].items()}
    owed = [i for i, s in states.items() if s == "accepted" and data["tasks"][i].get("review_of")]
    owed = [
        i
        for i in owed
        for target in [data["tasks"][i]["review_of"]]
        if states[target] == "review" and i in pool.outstanding(data, target)
    ]
    stuck = [m for m, v in views.items() if v["terminal"] == "waiting" and not pool.current(data, m)]
    if stuck:
        return f"成员有弹窗，先用 probe 逐个处理 {stuck}，再次 schedule"
    if ready and not applied:
        return "核对后加 --apply 投递"
    if all(s in pool.SETTLED for s in states.values()):
        last = pool.integration(data)
        if not last or not last["current"]:
            return "全部任务已结束，按批次目标做集成检查，再用 integrate 登记结论"
        if last["result"] == "failed":
            return f"集成未通过，用 revise 重新打开受影响的任务 {last['affected']}"
        return "集成已通过，可以 report 和 archive"
    if owed:
        return f"被审任务已交回新版本，用 revise 让 {owed} 重新审查"
    if any(s in monitor.DELIVERED for s in states.values()):
        return "用 watch 等待回执，收到后复核并再次 schedule"
    unread = [m for m, v in views.items() if v.get("fingerprint") and not pool.current(data, m)]
    if unread:
        return (
            f"认不出 {unread} 的输入框。用 probe --show 核实是空输入框后，"
            "加 --apply --checked 成员编号=fingerprint 放行"
        )
    if settling(data, views, waiting):
        return "成员还在收尾，终端空闲后再次 schedule"
    if any(s in pool.UNSETTLED for s in states.values()):
        return "没有在途任务。先处理待审、失败或阻塞的任务，再次 schedule"
    return "没有可派任务，按 waiting 中的原因处理"


def hand_over(root, data, views):
    """Under the lock: take back stale tickets, then record new assignments."""
    released, errors = [], {}
    for ident, task in data["tasks"].items():
        if task["state"] != "prepared":
            continue
        try:
            require(views.get(task["member"], {}).get("terminal") not in LOST, "成员终端已变化")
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
    require(0 <= timeout < float("inf"), "等待秒数必须是有限非负数")
    end = time.monotonic() + timeout
    sent, released, vouched = [], [], None
    while True:
        data, collected = monitor.scan(directory)
        root = batch.locate(directory)
        require("members" in data, "该批次按固定分工创建，没有成员池")
        require(not apply or not data.get("archived"), "批次已归档")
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
