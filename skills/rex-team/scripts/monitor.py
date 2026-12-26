"""Receipt collection is separate from the host's acceptance decision."""

import re
import time

from batch import locked, read_file, require, save, verify_ticket


def collect(root, ident, task):
    if "ticket" not in task:
        return
    path, key = verify_ticket(root, ident, task)
    try:
        text, stamp = read_file(path.with_name("reply.md"))
    except FileNotFoundError:
        require("receipt" not in task, f"{key} 定稿回执消失")
        return
    if "receipt" in task:
        require(task["receipt"] == stamp, f"{key} 定稿回执发生变化，禁止验收")
        return
    require(task["state"] in ("sending", "sent", "received", "pending"), f"{key} 投递前已有回执")
    lines = text.splitlines()
    require(
        len(lines) >= 3 and lines[1:3] == [f"KEY {key}", f"BLOCK {task['block']}"],
        f"{key} 回执编号或成员身份不符",
    )
    status = re.fullmatch(r"(done|failed|blocked)\s+\S.*", lines[0])
    require(
        status and "（一句结论" not in lines[0] and any(s.strip() for s in lines[3:]),
        f"{key} 回执首行或正文无效",
    )
    task.update(receipt=stamp, state="review" if status[1] == "done" else status[1])


def summary(root, data):
    return {
        "batch": str(root),
        "tasks": {
            ident: {k: task[k] for k in ("agent", "round", "state", "block", "closed") if k in task}
            for ident, task in data["tasks"].items()
        },
    }


def wait(directory, seconds, selected=None):
    require(0 <= seconds < float("inf"), "等待秒数必须是有限非负数")
    end = time.monotonic() + seconds
    while True:
        with locked(directory) as (root, data):
            tasks = data["tasks"]
            ids = selected or list(tasks)
            pending, errors, changed = [], {}, False
            for ident in ids:
                task = tasks[ident]
                before = task["state"]
                try:
                    collect(root, ident, task)
                except (OSError, ValueError) as exc:
                    # One broken receipt should not hide progress made by other members.
                    errors[ident] = str(exc)
                    continue
                changed |= before != task["state"]
                if "receipt" not in task:
                    pending.append(ident)
            if changed or not seconds or not (root / "index.md").exists():
                save(root, data)
            result = dict(summary(root, data), pending=pending, errors=errors)
        if errors or not pending or time.monotonic() >= end:
            return result
        time.sleep(min(2, max(0, end - time.monotonic())))
