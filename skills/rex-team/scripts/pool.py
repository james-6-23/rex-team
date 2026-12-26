"""Shared work for a fixed team: dependencies, write conflicts and who takes the next ticket."""

import os

import batch
import changes
import monitor
from batch import MEMBER_ID, PANE_FIELDS, TASK_ID, now, one_line, require
from changes import within

FIELDS = ("id", "depends_on", "eligible_members", "reads", "writes", "review_of")
ACTIVE = ("prepared", *monitor.DELIVERED)
# Work that is on disk but not settled. Another writer would change what is being judged.
UNSETTLED = ("review", "failed", "blocked")
SETTLED = ("accepted", "dropped")


def prepare(plan, project, host):
    """Build a batch. Without members this is the original one task, one pane arrangement."""
    if not plan.get("members"):
        extra = {f for t in plan["tasks"] for f in FIELDS if f in t} | ({"max_parallel"} & set(plan))
        require(not extra, f"{sorted(extra)} 需要同时提供 members")
        return batch.prepare(plan, project, host)
    require(plan["mode"] == "dispatch", "圆桌成员必须相互独立，不能使用成员池")
    specs, tasks = plan["members"], plan["tasks"]
    require(isinstance(specs, list) and isinstance(tasks, list) and tasks, "members 和 tasks 必须是列表")
    # The same checks as before apply to panes, so let the original code run them.
    filler = {"goal": "成员", "scope": "成员", "acceptance": "成员"}
    team = batch.prepare({**plan, "tasks": [{**filler, **s} for s in specs]}, project, host)["tasks"]
    members = {}
    for i, (spec, item) in enumerate(zip(specs, team.values()), 1):
        name = spec.get("id", f"M{i:02d}")
        require(isinstance(name, str) and MEMBER_ID.fullmatch(name), f"成员编号应为 M01 这样的格式 {name}")
        require(name not in members, f"成员编号重复 {name}")
        kept = ("agent", "role", "project", "reuse", "state", "trust_actions", "times")
        members[name] = {k: item[k] for k in kept}
    for spec in tasks:
        require("agent" not in spec and "reuse" not in spec, "成员池中由 members 指定 CLI 和复用终端")
        require("role" not in spec, "成员池中 role 写在 members 里")
    owned = [{**t, "agent": "member", "role": "成员"} for t in tasks]
    data = batch.prepare({**plan, "tasks": owned}, project, host or "unused")
    items = {}
    for i, (spec, item) in enumerate(zip(tasks, data["tasks"].values()), 1):
        name = spec.get("id", f"T-{i:02d}")
        require(
            isinstance(name, str) and TASK_ID.fullmatch(name) and name[0] == "T", f"任务编号应为 T-01 {name}"
        )
        require(name not in items, f"任务编号重复 {name}")
        del item["agent"], item["role"], item["reuse"]
        items[name] = {**item, **links(spec, item, members)}
    limit = plan.get("max_parallel", len(members))
    require(type(limit) is int and limit > 0, "max_parallel 必须是正整数")
    data.update(tasks=items, members=members, max_parallel=min(limit, len(members)))
    check(data)
    return data


def links(spec, item, members):
    def names(field):
        value = spec.get(field, [])
        require(isinstance(value, list) and all(isinstance(v, str) for v in value), f"{field} 必须是文本列表")
        return list(dict.fromkeys(value))

    allowed = names("eligible_members") or list(members)
    require(set(allowed) <= set(members), f"未知成员 {sorted(set(allowed) - set(members))}")
    # A pane's working directory is fixed, so a member can only take tasks of its own project.
    able = [m for m in allowed if members[m]["project"] == item["project"]]
    require(able, f"没有工作目录相符的成员可做任务 {spec['goal']}")
    found = {"depends_on": names("depends_on"), "eligible_members": able}
    for field in ("reads", "writes"):
        # None means nobody said, which is treated as the whole project.
        found[field] = [locate(item["project"], v) for v in names(field)] if field in spec else None
    if spec.get("review_of") is not None:
        found["review_of"] = one_line(spec["review_of"])
        require(not found["writes"], "审查任务只读，writes 必须为空")
        found["writes"] = []
    return found


def locate(project, value):
    one_line(value)
    require(not set("*?") & set(value), f"读写范围写目录或文件，不用通配符 {value}")
    path = os.path.realpath(os.path.join(project, value))
    require(not os.path.isabs(value) and within(path, project), f"读写范围必须在项目内 {value}")
    return path


def overlap(a, b):
    return next((x for x in a for y in b if within(x, y) or within(y, x)), None)


def check(data):
    """Refuse plans that can never finish, before any pane is opened."""
    tasks = data["tasks"]
    for ident, task in tasks.items():
        target = task.get("review_of")
        unknown = [i for i in [*task["depends_on"], *([target] if target else [])] if i not in tasks]
        require(not unknown, f"{ident} 引用了不存在的任务 {unknown}")
        require(ident not in task["depends_on"] and ident != target, f"{ident} 不能依赖或审查自己")
        if target:
            require(not tasks[target].get("review_of"), f"{ident} 不能审查另一项审查任务")
            if task["reads"] is None:
                task["reads"] = tasks[target]["writes"]
            require(
                any(set(task["eligible_members"]) - {m} for m in tasks[target]["eligible_members"]),
                f"{ident} 没有作者以外的成员可以审查 {target}",
            )
    # Each task is delivered, then accepted. Reviews sit between the two, dependants after both.
    steps = {}
    for ident, task in tasks.items():
        steps[ident, "交付"] = [(d, "验收") for d in task["depends_on"]]
        if task.get("review_of"):
            steps[ident, "交付"].append((task["review_of"], "交付"))
        steps[ident, "验收"] = [(ident, "交付"), *((r, "验收") for r in reviews(data, ident))]
    done = set()

    def visit(step, trail):
        if step in done:
            return
        if step in trail:
            loop = [*trail[trail.index(step) :], step]
            raise ValueError("任务循环等待 " + " → ".join(f"{i} {s}" for i, s in loop))
        for earlier in steps[step]:
            visit(earlier, [*trail, step])
        done.add(step)

    for step in steps:
        visit(step, [])


def reviews(data, ident):
    return [i for i, t in data["tasks"].items() if t.get("review_of") == ident and t["state"] != "dropped"]


def outstanding(data, ident):
    """Reviews still owed before this delivery can be accepted."""
    current = data["tasks"][ident]["round"]
    found = []
    for name in reviews(data, ident):
        review = data["tasks"][name]
        fresh = review.get("reviewed", {}).get("round") == current
        if review["state"] != "accepted" or not fresh:
            found.append(name)
    return found


def authors(task):
    return {t["member"] for t in [task, *task["history"]] if t.get("member")}


def scope(task, field):
    return [task["project"]] if task[field] is None else task[field]


def conflict(task, other):
    """Why two tasks can't run together, or None."""
    clash = overlap(scope(task, "writes"), scope(other, "writes"))
    if clash:
        return f"写入范围重叠 {clash}"
    if other["state"] not in ACTIVE and (other["state"] != "planned" or other["history"]):
        return None
    clash = overlap(scope(task, "writes"), scope(other, "reads")) or overlap(
        scope(task, "reads"), scope(other, "writes")
    )
    return f"一方写入另一方的输入 {clash}" if clash else None


def before(data, ident):
    """Everything that must be delivered before a task can start."""
    task, found = data["tasks"][ident], set()
    for name in [*task["depends_on"], *([task["review_of"]] if task.get("review_of") else [])]:
        found |= {name} | before(data, name)
    return found


def serial_pairs(data):
    """Independent pairs that still can't run together, so the host can narrow a scope before starting."""
    names = list(data["tasks"])
    earlier = {n: before(data, n) for n in names}
    found = []
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            if a in earlier[b] or b in earlier[a]:
                continue
            first, second = data["tasks"][a], data["tasks"][b]
            reason = conflict(first, second)
            if reason:
                vague = [n for n in (a, b) if None in (data["tasks"][n]["reads"], data["tasks"][n]["writes"])]
                found.append({"tasks": [a, b], "reason": reason, "undeclared": vague})
    return found


def blockers(data, ident):
    """Reasons that have nothing to do with who is free."""
    tasks, task = data["tasks"], data["tasks"][ident]
    found = []
    for name in task["depends_on"]:
        if tasks[name]["state"] != "accepted":
            found.append(("dependency", f"等待 {name} 验收，当前 {tasks[name]['state']}"))
    target = task.get("review_of")
    if target and tasks[target]["state"] != "review":
        found.append(("dependency", f"等待 {target} 交回待审改动，当前 {tasks[target]['state']}"))
    if found:
        return found  # Conflicts only matter once the inputs exist.
    for name, other in tasks.items():
        # Rework that hasn't gone out yet still owns the files it is about to repair.
        queued = other["state"] == "planned" and other["history"] and ident not in before(data, name)
        if queued and task["history"] and list(tasks).index(name) > list(tasks).index(ident):
            queued = False
        if name != ident and (other["state"] in (*ACTIVE, *UNSETTLED) or queued):
            reason = conflict(task, other)
            if reason:
                found.append(("conflict", f"与 {name} 冲突，{reason}"))
    return found


def candidates(data, ident, free=False):
    """Members allowed to take a task, busy or not. free also looks past the usual owner."""
    task = data["tasks"][ident]
    able = task["eligible_members"]
    if task.get("review_of"):
        able = [m for m in able if m not in authors(data["tasks"][task["review_of"]])]
    # The usual reviewer may have taken over the rework since, and is then an author too.
    if task.get("pinned") in able and not free:
        return [task["pinned"]]
    waiting = [data["tasks"][r] for r in reviews(data, ident)]
    # Don't let the only possible reviewer write the change.
    return [m for m in able if all(set(r["eligible_members"]) - {m} - authors(task) for r in waiting)]


def current(data, member):
    """The ticket a member still owes an answer for."""
    return next(
        (i for i, t in data["tasks"].items() if t.get("member") == member and t["state"] in ACTIVE), None
    )


def available(data, views):
    """Why each member can't take work right now. None means free."""
    found = {}
    for name, member in data["members"].items():
        view = views.get(name, {"terminal": "unknown"})
        busy = current(data, name)
        if member.get("closed"):
            found[name] = "终端已关闭"
        elif member["state"] != "open":
            found[name] = "尚未启动"
        elif busy:
            found[name] = f"正在处理 {busy}"
        elif view["terminal"] != "idle":
            found[name] = f"终端未空闲 {view['terminal']} {view.get('detail', '')}".rstrip()
        else:
            found[name] = None
    return found


def assign(data, views):
    """Match free members to ready tasks in plan order. The same input always gives the same answer."""
    trial = {**data, "tasks": {i: dict(t) for i, t in data["tasks"].items()}}
    free = available(data, views)
    planned = [i for i, t in trial["tasks"].items() if t["state"] == "planned"]
    chosen, waiting = [], {}
    for ident in planned:
        found = blockers(trial, ident)
        able = candidates(trial, ident)
        running = sum(t["state"] in ACTIVE for t in trial["tasks"].values())
        if not found and not able:
            found = [("member", "没有符合条件的成员")]
        if not found and running >= data["max_parallel"]:
            found = [("parallel", f"已达并发上限 {data['max_parallel']}")]
        idle = [m for m in able if free[m] is None]
        if not found and not idle:
            found = [("member", f"{m} {free[m]}") for m in able]
        if found:
            waiting[ident] = [{"code": c, "message": m} for c, m in found]
            continue
        # Prefer whoever is least needed elsewhere, then plan order.
        others = [i for i in planned if i != ident and not blockers(trial, i)]
        demand = {m: sum(m in candidates(trial, i) for i in others) for m in idle}
        member = min(idle, key=lambda m: demand[m])
        chosen.append({"task": ident, "member": member})
        free[member] = f"即将处理 {ident}"
        trial["tasks"][ident].update(state="prepared", member=member)
    return chosen, waiting


def version(root, ident, task):
    """Pin the exact delivery that later work builds on."""
    monitor.collect(root, ident, dict(task))
    if task["state"] == "review":
        moved = changes.drift(root, ident, task)
        require(not moved, f"{ident} 交付后文件又被改动 {moved[:10]}，恢复原样，或开新轮次重新交付")
    return {"round": task["round"], "sha256": task["receipt"]["sha256"]}


def context(root, data, ident):
    """Lines for the ticket: what this task builds on and where it may write."""
    task, lines = data["tasks"][ident], []

    def show(field):
        value = task[field]
        if value is None:
            return "未声明，以上文范围为准"
        return "、".join(os.path.relpath(p, task["project"]) for p in value) or "无"

    lines.append(
        f"声明的写入范围为 {show('writes')}。声明的输入为 {show('reads')}。不得写入声明以外的项目文件。"
    )
    for name in task["depends_on"]:
        reply = batch.round_dir(root, name, data["tasks"][name]) / "reply.md"
        lines.append(f"前置任务 {name} 已验收，可只读其回执 {reply}")
    if task.get("review_of"):
        name = task["review_of"]
        target = data["tasks"][name]
        reply = batch.round_dir(root, name, target) / "reply.md"
        lines.append(
            f"审查对象为 {name}/r{target['round']}，由 {target['member']} 完成，回执 {reply}。"
            f"本轮改动为 {changes.outline(root, name, target, target['project'])}。"
            "只读审查，逐项列出触发条件、文件位置、影响和复现依据。发现缺陷仍写 done。"
        )
    if task["history"]:
        last = task["history"][-1]
        folder = batch.round_dir(root, ident, last)
        if last["state"] == "handed_over":
            lines.append(
                f"上一轮由 {last['member']} 执行，中途退出，原因为 {last['note']}。"
                f"可能留下未完成的改动，{changes.outline(root, ident, last, task['project'])}。"
                f"先核对现状再继续，不要当作已完成。上一轮目录 {folder} 只读。"
            )
        else:
            lines.append(f"上一轮由 {last['member']} 完成，目录 {folder} 只读。")
    return "\n".join(lines)


def allocate(root, data, ident, name):
    """Record the assignment and write its ticket. Nothing is typed yet."""
    task, member = data["tasks"][ident], data["members"][name]
    links_to = [*task["depends_on"], *([task["review_of"]] if task.get("review_of") else [])]
    versions = {i: version(root, i, data["tasks"][i]) for i in links_to}
    task.update({k: member[k] for k in PANE_FIELDS if k in member}, member=name, upstream=versions)
    task.pop("pinned", None)
    if task.get("review_of"):
        task["reviewed"] = {"task": task["review_of"], **versions[task["review_of"]]}
    batch.render(root, data, ident, context(root, data, ident))
    batch.save(root, data)


def verify(root, data, ident):
    """Last check before typing. The pane and everything upstream must be as assigned."""
    task = data["tasks"][ident]
    if "members" not in data:
        return
    require(task.get("member"), f"{ident} 尚未分配，先用 schedule --apply")
    member = data["members"][task["member"]]
    require(member.get("block") == task["block"] and not member.get("closed"), "成员终端已更换")
    for name, seen in task["upstream"].items():
        other = data["tasks"][name]
        wanted = "review" if name == task.get("review_of") else "accepted"
        # A ticket that may already be out can only be finished, so don't stop its Enter.
        if task["state"] == "prepared":
            require(other["state"] == wanted, f"上游 {name} 状态已变为 {other['state']}")
        require(version(root, name, other) == seen, f"上游 {name} 的交付版本已变化")


def release(root, data, ident):
    """Take back a ticket that was assigned but never typed."""
    task = data["tasks"][ident]
    require(task["state"] == "prepared" and task.get("member"), "只能收回已分配但未投递的工单")
    if task["history"] and not task.get("review_of"):
        task["pinned"] = task["member"]
    for field in ("member", "upstream", "reviewed", "ticket", *PANE_FIELDS):
        task.pop(field, None)
    task["state"] = "planned"
    batch.save(root, data)


def transfer(root, data, ident, note, to):
    """Close an unfinished round whose member is confirmed gone, and queue a fresh one."""
    note, task = one_line(note), data["tasks"][ident]
    waiting = task["state"] == "planned" and task.get("pinned")
    old = task.get("member") or task.get("pinned")
    if to:
        require(to in data["members"] and to != old, f"替补成员无效 {to}")
        require(
            to in candidates(data, ident, free=True), f"{to} 不在用户认可的候选成员中，或不能审查自己的改动"
        )
    if not waiting:
        require(task["state"] in monitor.DELIVERED, "只交接已投递、尚未交回的任务")
        changes.finish(root, data, ident)
        folder = batch.round_dir(root, ident, task)
        left = [n for n in ("ack.json", "progress.json", "reply.tmp") if os.path.lexists(folder / n)]
        past = {k: task.pop(k) for k in batch.ROUND_FIELDS if k in task}
        past.update({k: task.pop(k) for k in PANE_FIELDS if k in task})
        at = now().isoformat(timespec="seconds")
        past.update(handover={"at": at, "was": past["state"], "left": left}, state="handed_over", note=note)
        task["history"].append(past)
        task.update(state="planned", round=len(task["history"]) + 1)
        if past.get("followup"):
            task["followup"] = past["followup"]
    task.pop("pinned", None)
    if to:
        task["pinned"] = to
    batch.save(root, data)
    others = [m for m in candidates(data, ident) if m != old]
    return {
        "task": ident,
        "round": task["round"],
        "from": old,
        "candidates": others,
        "next": "用 schedule --apply 交给替补"
        if others
        else f"没有其他候选成员。重新启动 {old}，或请用户决定",
    }


def integration(data):
    """The latest integration result and whether it still describes the current versions."""
    if not data.get("integration"):
        return None
    last = data["integration"][-1]
    fresh = last["versions"] == {i: t["round"] for i, t in data["tasks"].items() if t["state"] != "dropped"}
    settled = all(t["state"] in SETTLED for t in data["tasks"].values())
    return {**last, "current": fresh and settled}


def integrate(root, data, result, note, affected):
    """Record the host's own check of the whole. Accepting every part doesn't imply it."""
    note = one_line(note)
    open_tasks = [i for i, t in data["tasks"].items() if t["state"] not in SETTLED]
    require(not open_tasks, f"还有未验收的任务 {open_tasks}")
    unknown = [i for i in affected if data["tasks"].get(i, {}).get("state") != "accepted"]
    require(not unknown, f"受影响任务必须是已验收的任务 {unknown}")
    require((result == "failed") == bool(affected), "失败时用任务编号列出受影响的任务，通过时不列")
    versions = {i: t["round"] for i, t in data["tasks"].items() if t["state"] == "accepted"}
    require(versions, "没有已验收的任务")
    entry = {"at": now().isoformat(timespec="seconds"), "result": result, "note": note}
    entry.update(affected=affected, versions=versions)
    data.setdefault("integration", []).append(entry)
    batch.save(root, data)
    return {
        "batch": str(root),
        "integration": integration(data),
        "next": "用 revise 重新打开受影响的任务，修复后重新集成" if affected else "可以 report 和 archive",
    }
