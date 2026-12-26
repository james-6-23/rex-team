"""Receipt collection is separate from the host's acceptance decision."""

import copy
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import changes
import trees
from batch import locked, now, one_line, read_file, require, round_dir, save, stamp, verify_ticket, when
from words import say

DELIVERED = ("sending", "sent", "received", "pending")
STAGE, SUMMARY = 40, 200
CONCLUSION = "## Conclusion"
# Tickets written before the skill switched to English ask for this one.
CONCLUSIONS = (CONCLUSION, "## 结论")
# Each Chinese character or kana counts as one, and so does each run of letters and digits.
HAN = r"\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"
WORD = re.compile(rf"[{HAN}]|[^\W_{HAN}]+(?:[.'_-][^\W_{HAN}]+)*")


# How the first line of the reply template ends, now and before. Left in place, nothing was reported.
PLACEHOLDER = ("say failed or blocked instead if that is the outcome)", "将首词改为 failed 或 blocked）")


def measure(text, limit):
    """Size of the conclusion section. count is None when the member left the section out."""
    lines = [line.rstrip() for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if line in CONCLUSIONS), None)
    if start is None:
        return {"count": None, "limit": limit}
    body = lines[start + 1 :]
    end = next((i for i, line in enumerate(body) if line.startswith("## ")), len(body))
    return {"count": len(WORD.findall("\n".join(body[:end]))), "limit": limit}


def oversize(item, lang="en"):
    """Why a round breaks its length limit, or None. Rounds from older tickets were never measured."""
    size = item.get("length")
    if not size:
        return None
    if size["count"] is None:
        return say(lang, "the reply has no Conclusion section, so its length cannot be checked")
    if size["count"] > size["limit"]:
        return say(lang, "the conclusion has {count} words, over the limit of {limit}", **size)
    return None


def read_note(folder, name, key, task):
    """Validate one optional member file. The caller reports problems without failing the task."""
    value = json.loads(read_file(folder / name, 8192)[0])
    require(isinstance(value, dict), "not a JSON object")
    require(value.get("key") == key, "task ID or round does not match")
    require(value.get("block") == task["block"], "member identity does not match")
    at = when(value.get("at"))
    # Members write whole seconds, so compare from the start of the second we began sending.
    since = task.get("times", {}).get("sending")
    require(not since or at >= when(since), "dated before this round was sent")
    require(at <= now() + timedelta(minutes=1), "dated in the future")
    note = {"at": at.astimezone().isoformat(timespec="seconds")}
    if name == "progress.json":
        for field, longest in (("stage", STAGE), ("summary", SUMMARY)):
            note[field] = one_line(value.get(field))
            require(len(note[field]) <= longest, f"{field} is longer than {longest} characters")
        last = task.get("progress")
        require(not last or at >= when(last["at"]), "older than the progress already on record")
    return note


def collect_notes(folder, key, task):
    """Acknowledgement and progress are optional hints. They never replace a receipt."""
    ignored = []
    for name in ("ack.json", "progress.json"):
        field = name.split(".")[0]
        if name == "ack.json" and field in task:
            continue
        try:
            task[field] = read_note(folder, name, key, task)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError) as exc:
            ignored.append(f"{key}/{name} ignored, {exc}")
            continue
        if name == "ack.json":
            if task["state"] in ("sending", "sent"):
                task["state"] = "received"
            if "received" not in task.get("times", {}):
                stamp(task, "received", when(task["ack"]["at"]))
    return ignored


def collect(root, ident, task):
    """Record what the member has written. Returns notes that were ignored and why."""
    if "ticket" not in task:
        return []
    path, key = verify_ticket(root, ident, task)
    ignored = []
    if "receipt" not in task and task["state"] in DELIVERED:
        ignored = collect_notes(path.parent, key, task)
    try:
        text, seen = read_file(path.with_name("reply.md"))
    except FileNotFoundError:
        require("receipt" not in task, f"{key} the final reply disappeared")
        return ignored
    if "receipt" in task:
        require(task["receipt"] == seen, f"{key} the final reply was changed, do not accept it")
        return ignored
    require(task["state"] in DELIVERED, f"{key} had a reply before the ticket was sent")
    # Members sometimes put a blank line after the conclusion. Identity is still checked exactly.
    lines = [s.rstrip() for s in text.splitlines() if s.strip()]
    require(
        len(lines) >= 3 and lines[1:3] == [f"KEY {key}", f"BLOCK {task['block']}"],
        f"{key} the reply names another task or member",
    )
    status = re.fullmatch(r"(done|failed|blocked)\s+\S.*", lines[0])
    require(
        status and not lines[0].endswith(PLACEHOLDER) and len(lines) > 3,
        f"{key} the first line or body of the reply is not valid",
    )
    task.update(receipt=seen, state="review" if status[1] == "done" else status[1])
    # Only tickets that asked for the section can be held to it.
    if set(CONCLUSIONS) & set(read_file(path)[0].splitlines()):
        task["length"] = measure(text, task["limit"])
    stamp(task, "reply", datetime.fromtimestamp(seen["mtime_ns"] / 1e9, timezone.utc))
    return ignored


def receive(root, data, ident):
    """Collect one task and, for a pool, note what its round changed the moment it is delivered."""
    task = data["tasks"][ident]
    waiting = "receipt" not in task
    ignored = collect(root, ident, task)
    if waiting and "receipt" in task and task.get("member"):
        changes.finish(root, data, ident)
    if "receipt" in task:
        trees.deliver(root, data, ident)
    for item in task["history"]:
        late = round_dir(root, ident, item) / "reply.md"
        if item["state"] == "handed_over" and os.path.lexists(late):
            ignored.append(
                f"{ident}/r{item['round']} replied after the handover. "
                "It stays with its own round and does not "
                f"count as delivery. Check that the old member has stopped {late}"
            )
    return ignored


def summary(root, data):
    return {
        "batch": str(root),
        "tasks": {
            ident: {k: task[k] for k in ("agent", "member", "round", "state", "block", "closed") if k in task}
            for ident, task in data["tasks"].items()
        },
    }


def scan(directory, selected=None, force=False):
    """Collect once under the lock. Returns the batch as saved and the result for the host."""
    with locked(directory) as (root, data):
        tasks = data["tasks"]
        pending, errors, ignored, changed = [], {}, {}, False
        for ident in selected or list(tasks):
            require(ident in tasks, f"the batch has no task {ident}")
            task = tasks[ident]
            before = copy.deepcopy(task)
            try:
                notes = receive(root, data, ident)
            except (OSError, ValueError) as exc:
                # One broken receipt should not hide progress made by other members.
                errors[ident] = str(exc)
            else:
                if notes:
                    ignored[ident] = notes
                if "receipt" not in task and task["state"] != "dropped":
                    pending.append(ident)
            changed |= before != task
        if changed or force or not (root / "index.md").exists():
            save(root, data)
        result = dict(summary(root, data), pending=pending, errors=errors)
        if ignored:
            result["ignored"] = ignored
        # Files nobody declared may be a member out of bounds or the user's own edit.
        outside = {
            i: t["changes"]["outside"]
            for i, t in tasks.items()
            if t["state"] in ("review", "failed", "blocked") and t.get("changes", {}).get("outside")
        }
        if outside:
            result["outside_scope"] = outside
        others = {
            i: t["changes"]["others"]
            for i, t in tasks.items()
            if t["state"] in ("review", "failed", "blocked") and t.get("changes", {}).get("others")
        }
        if others:
            result["other_scope"] = others
        unchecked = {
            i: changes.unverified(t)
            for i, t in tasks.items()
            if t["state"] in ("review", "failed", "blocked")
        }
        if any(unchecked.values()):
            result["unverified"] = {i: reason for i, reason in unchecked.items() if reason}
        long = {i: oversize(t) for i, t in tasks.items() if t["state"] in ("review", "failed", "blocked")}
        if any(long.values()):
            result["over_limit"] = {i: reason for i, reason in long.items() if reason}
        return data, result


def wait(directory, seconds, selected=None):
    require(0 <= seconds < float("inf"), "the timeout must be a finite number of seconds, zero or more")
    end = time.monotonic() + seconds
    while True:
        result = scan(directory, selected, force=not seconds)[1]
        if result["errors"] or not result["pending"] or time.monotonic() >= end:
            return result
        time.sleep(min(2, max(0, end - time.monotonic())))
