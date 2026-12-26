"""Shared work for a fixed team: dependencies, write conflicts and who takes the next ticket."""

import os

import batch
import changes
import monitor
import trees
from batch import MEMBER_ID, PANE_FIELDS, TASK_ID, now, one_line, require
from changes import within
from words import LABELS, say

FIELDS = ("id", "depends_on", "eligible_members", "reads", "writes", "review_of")
ACTIVE = ("prepared", *monitor.DELIVERED)
# Work that is on disk but not settled. Another writer would change what is being judged.
UNSETTLED = ("review", "failed", "blocked")
SETTLED = ("accepted", "dropped")


def prepare(plan, project, host):
    """Build a batch. Without members this is the original one task, one pane arrangement."""
    if not plan.get("members"):
        extra = {f for t in plan["tasks"] for f in FIELDS if f in t} | ({"max_parallel"} & set(plan))
        require(not extra, f"{sorted(extra)} only work together with members")
        return batch.prepare(plan, project, host)
    require(plan["mode"] == "dispatch", "members of a round table are independent, so it cannot use a pool")
    specs, tasks = plan["members"], plan["tasks"]
    require(isinstance(specs, list) and isinstance(tasks, list) and tasks, "members and tasks must be lists")
    # The same checks as before apply to panes, so let the original code run them.
    filler = dict.fromkeys(("goal", "scope", "acceptance"), "member")
    team = batch.prepare({**plan, "tasks": [{**filler, **s} for s in specs]}, project, host)["tasks"]
    members = {}
    for i, (spec, item) in enumerate(zip(specs, team.values()), 1):
        name = spec.get("id", f"M{i:02d}")
        require(isinstance(name, str) and MEMBER_ID.fullmatch(name), f"member IDs look like M01 {name}")
        require(name not in members, f"duplicate member ID {name}")
        kept = ("agent", "role", "project", "reuse", "state", "trust_actions", "times")
        members[name] = {k: item[k] for k in kept}
    for spec in tasks:
        require("agent" not in spec and "reuse" not in spec, "in a pool, agent and reuse belong to members")
        require("role" not in spec, "in a pool, role belongs to members")
    owned = [{**t, "agent": "member", "role": "member"} for t in tasks]
    data = batch.prepare({**plan, "tasks": owned}, project, host or "unused")
    items = {}
    for i, (spec, item) in enumerate(zip(tasks, data["tasks"].values()), 1):
        name = spec.get("id", f"T-{i:02d}")
        require(
            isinstance(name, str) and TASK_ID.fullmatch(name) and name[0] == "T",
            f"task IDs look like T-01 {name}",
        )
        require(name not in items, f"duplicate task ID {name}")
        del item["agent"], item["role"], item["reuse"]
        items[name] = {**item, **links(spec, item, members)}
    limit = plan.get("max_parallel", len(members))
    require(type(limit) is int and limit > 0, "max_parallel must be a positive integer")
    data.update(tasks=items, members=members, max_parallel=min(limit, len(members)))
    if plan.get("worktrees"):
        require(plan["worktrees"] is True, "worktrees must be true or left out")
        require(not any(m["reuse"] for m in members.values()), "a reused pane cannot move to a worktree")
        places = {i["project"] for i in [*members.values(), *items.values()]}
        require(places == {data["project"]}, "in worktree mode leave project out of members and tasks")
        trees.check(data["project"])
        data["worktrees"] = True
    check(data)
    return data


def links(spec, item, members):
    def names(field):
        value = spec.get(field, [])
        require(
            isinstance(value, list) and all(isinstance(v, str) for v in value),
            f"{field} must be a list of text",
        )
        return list(dict.fromkeys(value))

    allowed = names("eligible_members") or list(members)
    require(set(allowed) <= set(members), f"unknown members {sorted(set(allowed) - set(members))}")
    # A pane's working directory is fixed, so a member can only take tasks of its own project.
    able = [m for m in allowed if members[m]["project"] == item["project"]]
    require(able, f"no allowed member works in the folder of this task {spec['goal']}")
    found = {"depends_on": names("depends_on"), "eligible_members": able}
    for field in ("reads", "writes"):
        # None means nobody said, which is treated as the whole project.
        found[field] = [locate(item["project"], v) for v in names(field)] if field in spec else None
    if spec.get("review_of") is not None:
        found["review_of"] = one_line(spec["review_of"])
        require(not found["writes"], "a review is read only, so writes must be empty")
        found["writes"] = []
    return found


def locate(project, value):
    one_line(value)
    require(not set("*?") & set(value), f"list folders or files in reads and writes, not wildcards {value}")
    path = os.path.realpath(os.path.join(project, value))
    require(
        not os.path.isabs(value) and within(path, project),
        f"reads and writes must stay inside the project {value}",
    )
    return path


def overlap(a, b):
    return next((x for x in a for y in b if within(x, y) or within(y, x)), None)


def check(data):
    """Refuse plans that can never finish, before any pane is opened."""
    tasks = data["tasks"]
    for ident, task in tasks.items():
        target = task.get("review_of")
        unknown = [i for i in [*task["depends_on"], *([target] if target else [])] if i not in tasks]
        require(not unknown, f"{ident} refers to tasks that do not exist {unknown}")
        require(
            ident not in task["depends_on"] and ident != target, f"{ident} cannot depend on or review itself"
        )
        if target:
            require(not tasks[target].get("review_of"), f"{ident} cannot review another review")
            if task["reads"] is None:
                task["reads"] = tasks[target]["writes"]
            require(
                any(set(task["eligible_members"]) - {m} for m in tasks[target]["eligible_members"]),
                f"{ident} has nobody but the author to review {target}",
            )
    # Each task is delivered, then accepted. Reviews sit between the two, dependants after both.
    steps = {}
    for ident, task in tasks.items():
        steps[ident, "delivery"] = [(d, "acceptance") for d in task["depends_on"]]
        if task.get("review_of"):
            steps[ident, "delivery"].append((task["review_of"], "delivery"))
        steps[ident, "acceptance"] = [(ident, "delivery"), *((r, "acceptance") for r in reviews(data, ident))]
    done = set()

    def visit(step, trail):
        if step in done:
            return
        if step in trail:
            loop = [*trail[trail.index(step) :], step]
            raise ValueError("tasks wait for each other in a loop " + " → ".join(f"{i} {s}" for i, s in loop))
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


def conflict(task, other, lang="en"):
    """Why two tasks can't run together, or None."""
    clash = overlap(scope(task, "writes"), scope(other, "writes"))
    if clash:
        return say(lang, "both write {path}", path=clash)
    if other["state"] not in ACTIVE and (other["state"] != "planned" or other["history"]):
        return None
    clash = overlap(scope(task, "writes"), scope(other, "reads")) or overlap(
        scope(task, "reads"), scope(other, "writes")
    )
    return say(lang, "one writes what the other reads, {path}", path=clash) if clash else None


def before(data, ident):
    """Everything that must be delivered before a task can start."""
    task, found = data["tasks"][ident], set()
    for name in [*task["depends_on"], *([task["review_of"]] if task.get("review_of") else [])]:
        found |= {name} | before(data, name)
    return found


def serial_pairs(data):
    """Independent pairs that still can't run together, so the host can narrow a scope before starting."""
    names = list(data["tasks"])
    apart = data.get("worktrees")
    earlier = {n: before(data, n) for n in names}
    found = []
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            if a in earlier[b] or b in earlier[a]:
                continue
            first, second = data["tasks"][a], data["tasks"][b]
            clash = apart and overlap(scope(first, "writes"), scope(second, "writes"))
            # Copies let them run together, but the second one to be merged may conflict.
            reason = clash and f"both write {clash}" if apart else conflict(first, second)
            if reason:
                vague = [n for n in (a, b) if None in (data["tasks"][n]["reads"], data["tasks"][n]["writes"])]
                found.append({"tasks": [a, b], "reason": reason, "undeclared": vague})
    return found


def blockers(data, ident, lang="en"):
    """Reasons that have nothing to do with who is free."""
    tasks, task = data["tasks"], data["tasks"][ident]
    found = []

    def shown(name):
        state = tasks[name]["state"]
        return state if lang == "en" else say(lang, LABELS.get(state, state))

    for name in task["depends_on"]:
        if tasks[name]["state"] != "accepted":
            text = say(lang, "waiting for {task} to be accepted, now {state}", task=name, state=shown(name))
            found.append(("dependency", text))
        elif trees.unmerged(data, name):
            found.append(("dependency", say(lang, "waiting for {task} to be merged", task=name)))
    target = task.get("review_of")
    if target and tasks[target]["state"] != "review":
        text = say(
            lang,
            "waiting for {task} to deliver work to review, now {state}",
            task=target,
            state=shown(target),
        )
        found.append(("dependency", text))
    if found:
        return found  # Conflicts only matter once the inputs exist.
    if data.get("worktrees"):
        return found  # Everyone has a copy, so nobody writes over anyone.
    for name, other in tasks.items():
        # Rework that hasn't gone out yet still owns the files it is about to repair.
        queued = other["state"] == "planned" and other["history"] and ident not in before(data, name)
        if queued and task["history"] and list(tasks).index(name) > list(tasks).index(ident):
            queued = False
        if name != ident and (other["state"] in (*ACTIVE, *UNSETTLED) or queued):
            reason = conflict(task, other, lang)
            if reason:
                found.append(
                    ("conflict", say(lang, "conflicts with {task}, {reason}", task=name, reason=reason))
                )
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
            found[name] = "its pane is closed"
        elif member["state"] != "open":
            found[name] = "not started yet"
        elif busy:
            found[name] = f"working on {busy}"
        elif view["terminal"] != "idle":
            found[name] = f"its pane is not idle, {view['terminal']} {view.get('detail', '')}".rstrip()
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
            found = [("member", "no member qualifies")]
        if not found and running >= data["max_parallel"]:
            found = [("parallel", f"reached the limit of parallel tasks {data['max_parallel']}")]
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
        free[member] = f"about to take {ident}"
        trial["tasks"][ident].update(state="prepared", member=member)
    return chosen, waiting


def version(root, ident, task):
    """Pin the exact delivery that later work builds on."""
    monitor.collect(root, ident, dict(task))
    if task["state"] == "review":
        moved = changes.drift(root, ident, task)
        require(
            not moved,
            f"{ident} files were changed after delivery {moved[:10]}. Restore them, or start a new round",
        )
    return {"round": task["round"], "sha256": task["receipt"]["sha256"]}


def context(root, data, ident):
    """Lines for the ticket: what this task builds on and where it may write."""
    task, lines = data["tasks"][ident], []

    def show(field):
        value = task[field]
        if value is None:
            return "not declared, go by the scope above"
        return ", ".join(os.path.relpath(p, task["project"]) for p in value) or "none"

    lines.append(
        f"Declared writes: {show('writes')}. Declared inputs: {show('reads')}. "
        "Do not write any other project file."
    )
    if data.get("worktrees"):
        lines.append(
            f"You work in your own copy of the project, a git worktree. Paths above are relative to it. "
            f"Do not write to the original at {data['project']}. Do not commit or switch branches here, "
            "the host saves your files as they are when you reply and merges them once accepted. "
            "Files git ignores, such as installed dependencies, are not in this copy."
        )
    for name in task["depends_on"]:
        reply = batch.round_dir(root, name, data["tasks"][name]) / "reply.md"
        lines.append(f"Prerequisite {name} is accepted. You may read its reply, read only: {reply}")
    if task.get("review_of"):
        name = task["review_of"]
        target = data["tasks"][name]
        reply = batch.round_dir(root, name, target) / "reply.md"
        lines.append(
            f"Review {name}/r{target['round']}, done by {target['member']}, reply {reply}. "
            f"What that round changed: {changes.outline(root, name, target, target['project'])}. "
            "Review read only. For every issue give the trigger, file and line, impact and how to "
            "reproduce it. Finding defects still counts as done."
        )
        if data.get("worktrees"):
            lines.append(
                "Your copy already shows the delivered version. To see only what it changed, run "
                f"git diff {target['base']} {target['snap']}"
            )
    if task["history"]:
        last = task["history"][-1]
        # Still owed when somebody else has to finish the round that was meant to resolve it.
        clash = next((r for r in reversed(task["history"]) if r["state"] != "handed_over"), {})
        if clash.get("conflict"):
            lines.append(
                "The project moved on, and an accepted change no longer fitted. Your copy starts from the "
                "newer project without that change. Bring it back in a way that keeps both sides. "
                "It is shown by "
                f"git diff {clash['base']} {clash['snap']}. "
                f"Files in conflict: {', '.join(clash['conflict']['files'])}"
            )
        folder = batch.round_dir(root, ident, last)
        if last["state"] == "handed_over":
            lines.append(
                f"The last round was done by {last['member']}, who left midway. Reason: {last['note']}. "
                "It may have left unfinished changes: "
                f"{changes.outline(root, ident, last, task['project'])}. "
                f"Check what is there before you go on, and do not treat it as finished. "
                f"The folder of that round is read only: {folder}"
            )
        else:
            lines.append(f"The last round was done by {last['member']}. Its folder is read only: {folder}")
    return "\n".join(lines)


def allocate(root, data, ident, name):
    """Record the assignment and write its ticket. Nothing is typed yet."""
    task, member = data["tasks"][ident], data["members"][name]
    links_to = [*task["depends_on"], *([task["review_of"]] if task.get("review_of") else [])]
    versions = {i: version(root, i, data["tasks"][i]) for i in links_to}
    task.update({k: member[k] for k in PANE_FIELDS if k in member}, member=name, upstream=versions)
    task.pop("pinned", None)
    if data.get("worktrees"):
        trees.prepare(root, data, ident, name)
    if task.get("review_of"):
        task["reviewed"] = {"task": task["review_of"], **versions[task["review_of"]]}
    batch.render(root, data, ident, context(root, data, ident))
    batch.save(root, data)


def verify(root, data, ident):
    """Last check before typing. The pane and everything upstream must be as assigned."""
    task = data["tasks"][ident]
    if "members" not in data:
        return
    require(task.get("member"), f"{ident} has no member yet, run schedule --apply first")
    member = data["members"][task["member"]]
    require(
        member.get("block") == task["block"] and not member.get("closed"), "the member has another pane now"
    )
    for name, seen in task["upstream"].items():
        other = data["tasks"][name]
        wanted = "review" if name == task.get("review_of") else "accepted"
        # A ticket that may already be out can only be finished, so don't stop its Enter.
        if task["state"] == "prepared":
            require(other["state"] == wanted, f"{name}, which this builds on, is now {other['state']}")
        require(version(root, name, other) == seen, f"{name}, which this builds on, has another version now")


def release(root, data, ident):
    """Take back a ticket that was assigned but never typed."""
    task = data["tasks"][ident]
    require(
        task["state"] == "prepared" and task.get("member"),
        "only a ticket that was assigned but never sent can be taken back",
    )
    if task["history"] and not task.get("review_of"):
        task["pinned"] = task["member"]
    for field in ("member", "upstream", "reviewed", "ticket", "base", *PANE_FIELDS):
        task.pop(field, None)
    task["state"] = "planned"
    batch.save(root, data)


def transfer(root, data, ident, note, to):
    """Close an unfinished round whose member is confirmed gone, and queue a fresh one."""
    note, task = one_line(note), data["tasks"][ident]
    waiting = task["state"] == "planned" and task.get("pinned")
    old = task.get("member") or task.get("pinned")
    if to:
        require(to in data["members"] and to != old, f"not a valid replacement {to}")
        require(
            to in candidates(data, ident, free=True),
            f"{to} is not an eligible member the user agreed to, or would review its own work",
        )
    if not waiting:
        require(
            task["state"] in monitor.DELIVERED,
            "only a task that was sent and not delivered can be handed over",
        )
        changes.finish(root, data, ident)
        trees.deliver(root, data, ident)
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
        "next": "Run schedule --apply to give it to the replacement"
        if others
        else f"No other eligible member. Start {old} again, or ask the user to decide",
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
    require(not open_tasks, f"some tasks are not accepted yet {open_tasks}")
    waiting = [i for i in data["tasks"] if trees.unmerged(data, i)]
    require(not waiting, f"accepted work is not merged yet {waiting}")
    unknown = [i for i in affected if data["tasks"].get(i, {}).get("state") != "accepted"]
    require(not unknown, f"affected tasks must be accepted ones {unknown}")
    require(
        (result == "failed") == bool(affected),
        "name the affected tasks when it failed, and none when it passed",
    )
    versions = {i: t["round"] for i, t in data["tasks"].items() if t["state"] == "accepted"}
    require(versions, "no task is accepted")
    entry = {"at": now().isoformat(timespec="seconds"), "result": result, "note": note}
    entry.update(affected=affected, versions=versions)
    data.setdefault("integration", []).append(entry)
    batch.save(root, data)
    return {
        "batch": str(root),
        "integration": integration(data),
        "next": "Reopen the affected tasks with revise, then integrate again"
        if affected
        else "Run report and archive",
    }
