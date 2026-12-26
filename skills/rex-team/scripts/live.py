"""Read-only view of a running batch. Never presses keys, answers dialogs or opens panes."""

import copy
import json
import queue
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import batch
import monitor
import pool
import terminal
from batch import now, require, when

WAITING = ("sending", "sent", "received", "pending")
QUIET_MINUTES = 10
# Alerts that need someone to act. The rest only suggest a closer look.
URGENT = ("waiting", "help", "gone", "moved", "replaced", "session_missing", "error")
MESSAGES = {
    "gone": "成员已退出或终端已关闭",
    "moved": "终端已移动或更名，可能被人接管",
    "replaced": "前台进程或工作目录已改变，可能被人接管",
    "session_missing": "原会话不存在",
    "unreachable": "无法查询 Rex，终端状态未知",
    "error": "成员程序报告错误",
}
FAILURES = (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.TimeoutExpired)


def failure(exc):
    kind = getattr(exc, "kind", None)
    if not kind:
        text = str(exc)
        missing = "session target" in text and "not found" in text
        gone = "block target" in text and "not found" in text
        kind = "session_missing" if missing else "gone" if gone else "unreachable"
    return {"terminal": kind, "detail": str(exc)}


def observe(rex, root, ident, task):
    """Look at one member. task must be a copy, because observing may note its pid."""
    if task.get("closed"):
        return {"terminal": "closed"}
    if task.get("member") and "receipt" in task:
        # The member may already be on its next ticket, so its screen says nothing about this one.
        return {"terminal": "released"}
    if "block" not in task or "window" not in task:
        return {"terminal": "unregistered"}
    try:
        result = terminal.observe(rex, task)
    except FAILURES as exc:
        return failure(exc)
    reported = result.get("reported", [])
    if result["state"] == "ready":
        name = "idle"
    elif result["state"] == "blocked":
        name = "waiting"
    elif result["state"] == "failed":
        name = "error"
    elif "working" in reported or result["reason"] == "成员忙碌":
        name = "working"
    else:
        name = "unknown"
    view = {"terminal": name}
    if result["reason"] in ("enter", "up", "down", "y"):
        view["detail"] = "目录信任弹窗"
    elif name in ("waiting", "unknown"):
        view["detail"] = result["reason"]
    if terminal.vouchable(result):
        view["fingerprint"] = result["fingerprint"]
    if task["state"] == "sending":
        folder, key = batch.paths(root, ident, task)
        message = terminal.ticket_message(folder / "task.md", key)
        view["unsent"] = terminal.unsent(result, task, message)
    return view


def observe_all(data, root, ids):
    """Query Rex without the batch lock, so a slow server never blocks other commands."""
    try:
        rex = terminal.Rex(data["server"], data["session"])
        rex.blocks()
    except FAILURES as exc:
        return {ident: failure(exc) for ident in ids}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = {
            ident: pool.submit(observe, rex, root, ident, copy.deepcopy(batch.holder(data, ident)))
            for ident in ids
        }
        return {ident: job.result() for ident, job in jobs.items()}


def same_target(old, new):
    return all(old.get(k) == new.get(k) for k in ("round", "block", "window", "closed"))


def seconds(start, end):
    if not start or not end:
        return None
    value = int((end - start).total_seconds())
    return value if value >= 0 else None


def moment(task, *names):
    times = task.get("times") or {}
    return next((when(times[n]) for n in names if times.get(n)), None)


def elapsed(task, end=None):
    """Seconds from delivery to receipt. None means unknown, never a guess."""
    return seconds(moment(task, "sent", "sending"), moment(task, "reply") or end)


def alerts_for(data, task, view):
    found = []

    def add(code, message):
        found.append({"code": code, "message": message})

    name = view["terminal"]
    if "receipt" in task:
        # The answer is already on file, so the pane no longer matters.
        return found
    if task["state"] not in WAITING and task["state"] != "prepared":
        return found
    if name == "waiting":
        add("waiting", f"等待处理  {view.get('detail', '')}".rstrip())
    elif name in MESSAGES:
        add(name, MESSAGES[name] + (f"  {view['exit']}" if view.get("exit") else ""))
    if task["state"] == "prepared":
        return found
    progress = task.get("progress")
    if progress and progress["stage"].lower() == "blocked":
        add("help", f"成员请求协助  {progress['summary']}")
    if task["state"] in ("sending", "sent") and not task.get("ack"):
        add("unconfirmed", "已投递，未确认接单")
    if name == "idle":
        add("idle", "终端空闲但没有回执，请核对画面")
    due = data.get("deadline_at")
    if due and now() > when(due):
        add("overdue", f"已超过截止时间 {due}")
    latest = [when(progress["at"])] if progress else []
    latest += [t for t in (moment(task, "received"), moment(task, "sent", "sending")) if t]
    quiet = seconds(max(latest), now()) if latest else None
    if quiet is not None and quiet >= QUIET_MINUTES * 60:
        add("quiet", f"{quiet // 60} 分钟没有新进展，仅提示核查，不代表失败")
    return found


def overview(data):
    """Progress counts accepted work only. Reviews wait for the host, so they are listed apart."""
    states = [t["state"] for t in data["tasks"].values()]
    return {
        "accepted": states.count("accepted"),
        "review": states.count("review"),
        "failed": states.count("failed"),
        "blocked": states.count("blocked"),
        "dropped": states.count("dropped"),
        "total": len(states),
    }


def describe(data, ident, view):
    task = data["tasks"][ident]
    row = {k: task[k] for k in ("agent", "member", "goal", "round", "state", "block") if k in task}
    row.update(view)
    row.pop("unsent", None)
    row["elapsed_seconds"] = elapsed(task, now())
    row["times"] = task.get("times") or None
    row["progress"] = task.get("progress")
    if task.get("changes"):
        row["changes"] = task["changes"]
    row["alerts"] = alerts_for(data, task, view)
    return row


def snapshot(directory, selected=None, collect=True):
    """Return (root, data, views). Members whose record moved on meanwhile are marked stale."""
    root, data = batch.load(directory)
    if collect:
        data, _ = monitor.scan(root, selected)
    ids = selected or list(data["tasks"])
    views = observe_all(data, root, ids)
    _, latest = batch.load(root)
    for ident in ids:
        if not same_target(data["tasks"][ident], latest["tasks"][ident]):
            views[ident] = {"terminal": "stale", "detail": "查询期间任务已更新，请重新查询"}
    return root, latest, views


def team(data, root, views):
    """One line per member of a pool, plus why each remaining task is not running."""
    busy = {m: pool.current(data, m) for m in data["members"]}
    spare = [m for m, v in data["members"].items() if v["state"] == "open" and not busy[m]]
    seen = observe_all(data, root, spare) if spare else {}
    members = {}
    for name, member in data["members"].items():
        view = views.get(busy[name]) if busy[name] else seen.get(name) or observe(None, root, name, member)
        members[name] = {
            "agent": member["agent"],
            "block": member.get("block"),
            **{k: v for k, v in view.items() if k != "unsent"},
            "task": busy[name],
            "delivered": [i for i, t in data["tasks"].items() if t.get("member") == name and "receipt" in t],
        }
    ready, waiting = pool.assign(data, seen)
    return {"members": members, "ready": ready, "waiting": waiting, "max_parallel": data["max_parallel"]}


def status(directory):
    result = monitor.scan(directory, force=True)[1]
    root, data, views = snapshot(directory, collect=False)
    for ident, view in views.items():
        result["tasks"][ident] = describe(data, ident, view)
    result.update(
        checked_at=now().isoformat(timespec="seconds"),
        progress=overview(data),
        deadline=data["deadline"],
        deadline_at=data.get("deadline_at"),
    )
    if "members" in data:
        result.update(team(data, root, views))
    return result


class Events:
    """Follow one session's events. They only prompt a recheck and are never trusted as results."""

    def __init__(self, rex, blocks):
        self.blocks, self.exits = set(blocks), {}
        self.changed, self.live, self.lost = queue.Queue(), threading.Event(), False
        self.process = None
        try:
            self.process = subprocess.Popen(
                [*rex.base, "events", "-s", rex.session, "--json"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                errors="replace",
            )
        except OSError:
            self.lost = True
            self.live.set()
            return
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for line in self.process.stdout:
            self.live.set()
            try:
                self.handle(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        self.lost = True
        self.live.set()
        self.changed.put(None)

    def handle(self, value):
        # Every rex command connects a client, including ours. Only pane events matter.
        event = value["payload"]["event"]
        payload = event["payload"]
        block = payload.get("block_id")
        if block not in self.blocks:
            return
        if payload.get("name") == "child_exited":
            self.exits[block] = f"退出码 {payload['payload'].get('exit_code')}"
        self.changed.put(block)

    def wait(self, limit):
        """Sleep until something relevant happens. A burst of events counts once."""
        try:
            self.changed.get(timeout=max(0, limit))
        except queue.Empty:
            return False
        end = time.monotonic() + 1
        while time.monotonic() < end:
            try:
                self.changed.get(timeout=0.2)
            except queue.Empty:
                break
        return True

    def close(self):
        if not self.process:
            return
        self.process.terminate()
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(2)
        self.process.stdout.close()


def watch(directory, timeout, selected=None, every=False, receipts=False):
    """Return at the first receipt, or when all arrive, or when a member needs someone."""
    require(0 <= timeout < float("inf"), "等待秒数必须是有限非负数")
    began = time.monotonic()
    root, data = batch.load(directory)
    selected = selected or [i for i, t in data["tasks"].items() if t["state"] not in pool.SETTLED]
    for ident in selected:
        require(ident in data["tasks"], f"批次中没有任务 {ident}")
    # A delivery waiting for its cross review can't be settled yet, so it isn't news either.
    known = {
        i
        for i in selected
        if "receipt" in data["tasks"][i]
        and (data["tasks"][i]["state"] != "review" or pool.outstanding(data, i))
    }
    look = Watch(root, selected, known, every, receipts)
    result = look.check()
    if result or not timeout:
        return look.report(result or ("timeout", []), "not_started", began)
    blocks = [t["block"] for i, t in data["tasks"].items() if i in selected and t.get("block")]
    events = Events(terminal.Rex(data["server"], data["session"]), blocks)
    try:
        # Our own query produces an event, so the first line proves the subscription is live.
        # Scan again after that, or a receipt written in between would wait for the next poll.
        for _ in range(3):
            if events.live.is_set():
                break
            look.observe(events)
            events.live.wait(1)
        look.next_look = 0
        while True:
            left = timeout - (time.monotonic() - began)
            if left <= 0:
                look.next_look = 0  # Report what is true now, not at the last poll.
            result = look.check(events)
            if result or left <= 0:
                break
            if events.wait(min(2, left)):
                look.soon()
        return look.report(result or ("timeout", []), "lost" if events.lost else "active", began)
    finally:
        events.close()


class Watch:
    def __init__(self, root, selected, known, every, receipts):
        self.root, self.selected, self.known = root, selected, known
        self.every, self.receipts = every, receipts
        self.views, self.suspects, self.next_look, self.last_look = {}, {}, 0, 0
        self.data = self.result = None

    def observe(self, events=None):
        ids = [i for i in self.selected if i in self.result["pending"]]
        self.data, self.result = monitor.scan(self.root, self.selected)
        _, self.data, self.views = snapshot(self.root, ids, collect=False) if ids else (0, self.data, {})
        for ident, view in self.views.items():
            code = events and events.exits.get(self.data["tasks"][ident].get("block"))
            if code and view["terminal"] == "gone":
                view["exit"] = code
        self.last_look = time.monotonic()
        self.next_look = self.last_look + (15 if events and not events.lost else 5)

    def soon(self):
        """Look again after an event, but a busy member must not cause nonstop queries."""
        self.next_look = min(self.next_look, self.last_look + 2)

    def urgent(self):
        found = {}
        for ident, view in self.views.items():
            codes = [a["code"] for a in alerts_for(self.data, self.data["tasks"][ident], view)]
            codes = [c for c in codes if c in URGENT]
            if codes:
                found[ident] = codes
        return found

    def check(self, events=None):
        """One pass. Returns (reason, task ids) once there is something to tell the host."""
        self.data, self.result = monitor.scan(self.root, self.selected)
        done = self.finished()
        if done or self.receipts:
            return done
        if time.monotonic() < self.next_look:
            return None
        self.observe(events)
        found = self.urgent()
        # Dialogs can flash by and a pane can close right after its receipt was written.
        if any(self.suspects.get(i) != codes for i, codes in found.items()):
            time.sleep(1)
            self.observe(events)
            found = self.urgent()
        self.suspects = found
        self.data, self.result = monitor.scan(self.root, self.selected)
        done = self.finished()
        if done:
            return done
        found = {i: c for i, c in found.items() if i in self.result["pending"]}
        return ("attention", sorted(found)) if found else None

    def finished(self):
        pending, errors = self.result["pending"], self.result["errors"]
        arrived = [i for i in self.selected if i not in {*pending, *errors, *self.known}]
        if arrived and pending and not self.every:
            return "receipt", arrived
        if errors:
            return "error", sorted(errors)
        if not pending:
            return "complete", arrived
        if all(self.data["tasks"][i]["state"] not in WAITING for i in pending):
            return "not_dispatched", pending
        return None

    def report(self, outcome, stream, began):
        reason, triggered = outcome
        pending = self.result["pending"]
        result = dict(
            self.result,
            reason=reason,
            triggered=triggered,
            undelivered=[i for i in pending if self.data["tasks"][i]["state"] not in WAITING],
            alerts={},
            events=stream,
            waited_seconds=round(time.monotonic() - began, 1),
        )
        for ident, view in self.views.items():
            if ident in pending:
                found = alerts_for(self.data, self.data["tasks"][ident], view)
                if found:
                    result["alerts"][ident] = found
        if result["errors"]:
            result["next"] = "异常回执不会自行恢复。人工核对后，指定其余任务编号再执行 watch"
        elif pending:
            if "members" in self.data and reason != "timeout":
                result["next"] = "复核或处理触发项后执行 schedule 安排下一批，再执行 watch"
                return result
            result["next"] = "仍有未收回执。本命令结束后不会自动唤醒主持人，处理触发项后需再次执行 watch"
        return result
