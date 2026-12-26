"""Larger projects: what the user agreed to, milestones with a check in between, and the final audit."""

import batch
import trees
from batch import now, one_line, require

SETTLED = ("accepted", "dropped")
PLAN_FIELDS = ("criteria", "excluded", "milestones")
TASK_FIELDS = ("milestone", "focus", "audit")
# What a review concentrates on, as told to the reviewer.
FOCUS = {
    "counterexamples": (
        "Concentrate on breaking it. Try inputs, orders of events and failures that the author's tests leave "
        "out, such as empty, huge, malformed, repeated, concurrent and interrupted ones. Run them for real, "
        "with scripts and data only in the folder of this round. List every counterexample with its command, "
        "expected and actual result, and name what you tried that held."
    ),
    "evidence": (
        "Concentrate on whether the evidence is real. Run every check the reply names again yourself and "
        "compare the output with what it claims. Look for tests that were skipped, deleted, weakened or "
        "never run, for mocks that replace the very thing under test, for expected values copied from the "
        "implementation and for results written in by hand. Say for each claim whether it is confirmed, "
        "wrong or cannot be checked."
    ),
}


def fields(spec):
    """The optional fields of one task."""
    found = {}
    if "milestone" in spec:
        found["milestone"] = spec["milestone"]
    if "focus" in spec:
        require(spec.get("review_of"), "focus belongs to a task with review_of")
        require(spec["focus"] in FOCUS, f"focus must be one of {list(FOCUS)}")
        found["focus"] = spec["focus"]
    if "audit" in spec:
        require(spec["audit"] is True, "audit must be true or left out")
        extra = [f for f in ("review_of", "depends_on", "writes") if spec.get(f)]
        require(not extra, f"an audit is read only and follows every other task, leave out {extra}")
        found.update(audit=True, writes=[])
    return found


def prepare(plan, data):
    if "criteria" in plan:
        given = plan["criteria"]
        require(isinstance(given, list) and given, "criteria must be a list with at least one line of text")
        data["criteria"] = [one_line(c) for c in given]
    if "excluded" in plan:
        data["excluded"] = one_line(plan["excluded"])
    if "milestones" in plan:
        stages = plan["milestones"]
        require(
            isinstance(stages, list) and len(stages) > 1,
            "milestones must be a list of two or more, leave it out when there is only one stage",
        )
        data["milestones"] = [{k: one_line(s[k]) for k in ("goal", "check")} for s in stages]
    place(data)
    choose_auditor(data)


def place(data):
    """Give every task its milestone. A review goes with what it reviews, the audit comes last."""
    tasks, count = data["tasks"], len(data.get("milestones", []))
    if not count:
        stray = [i for i, t in tasks.items() if "milestone" in t]
        require(not stray, f"list the milestones of the batch before giving one to tasks {stray}")
        return
    for ident, task in tasks.items():
        fixed = count if task.get("audit") else tasks.get(task.get("review_of"), {}).get("milestone")
        number = task.setdefault("milestone", fixed)
        require(type(number) is int and 1 <= number <= count, f"{ident} needs a milestone from 1 to {count}")
        require(fixed in (None, number), f"{ident} belongs to milestone {fixed}")
    for ident, task in tasks.items():
        late = [d for d in task["depends_on"] if tasks.get(d, task)["milestone"] > task["milestone"]]
        require(not late, f"{ident} depends on tasks of a later milestone {late}")
    used = {t["milestone"] for t in tasks.values() if not t.get("review_of") and not t.get("audit")}
    empty = sorted(set(range(1, count + 1)) - used)
    require(not empty, f"milestones without any work {empty}")


def choose_auditor(data):
    """Only members that can never be given a change may judge the result."""
    audits = [i for i, t in data["tasks"].items() if t.get("audit")]
    if not audits:
        return
    require(len(audits) == 1, f"a batch has one audit at most {audits}")
    require(data.get("criteria"), "an audit needs criteria to check against")
    require(needs(data, audits[0]), "there is nothing to audit")
    writers = [t for t in data["tasks"].values() if t["writes"] != []]
    task = data["tasks"][audits[0]]
    able = [
        m for m in task["eligible_members"] if not any(m in writer["eligible_members"] for writer in writers)
    ]
    require(
        able,
        "the audit needs a member that changes nothing. Set eligible_members of the tasks that write, "
        "so that one member is left out of all of them",
    )
    task["eligible_members"] = able


def needs(data, ident):
    """Tasks that have to be accepted before this one starts."""
    task = data["tasks"][ident]
    if not task.get("audit"):
        return task["depends_on"]
    # Dropped work is not part of the result any more, so the audit does not wait for it.
    return [
        i
        for i, t in data["tasks"].items()
        if i != ident and not t.get("review_of") and t["state"] != "dropped"
    ]


def earlier(data, ident):
    """Every task of the milestones before the one this task belongs to."""
    number = data["tasks"][ident].get("milestone", 1)
    return {i for i, t in data["tasks"].items() if t.get("milestone", 1) < number}


def covered(data, number):
    """Tasks a check speaks for: everything up to its milestone, or the whole batch."""
    return {i: t for i, t in data["tasks"].items() if number is None or t["milestone"] <= number}


def latest(data, number=None):
    """The last check of a milestone, or of the batch, and whether it fits the current versions."""
    found = [e for e in data.get("integration", []) if e.get("milestone") == number]
    if not found:
        return None
    tasks = covered(data, number)
    fresh = found[-1]["versions"] == {i: t["round"] for i, t in tasks.items() if t["state"] != "dropped"}
    settled = all(t["state"] in SETTLED for t in tasks.values())
    return {**found[-1], "current": fresh and settled}


def passed(data, number):
    """A later check covers the earlier milestones as well."""
    checks = (latest(data, n) for n in range(number, len(data["milestones"])))
    return any(c and c["current"] and c["result"] == "passed" for c in checks)


def gate(data, ident):
    """The milestone whose check still holds this task back. Rework has been let through before."""
    task = data["tasks"][ident]
    if task["history"]:
        return None
    return next((n for n in range(1, task.get("milestone", 1)) if not passed(data, n)), None)


def due(data):
    """The milestone that is finished and only waits for its check."""
    held = [gate(data, i) for i, t in data["tasks"].items() if t["state"] == "planned"]
    number = min((n for n in held if n), default=None)
    if number and all(t["state"] in SETTLED for t in covered(data, number).values()):
        return number
    return None


def outdated_audit(data):
    return next((i for i, t in data["tasks"].items() if t.get("audit") and batch.outdated(data, i)), None)


def integrate(root, data, result, note, affected, number=None):
    """Record the host's own check of the whole. Accepting every part doesn't imply it."""
    note = one_line(note)
    if number is not None:
        count = len(data.get("milestones", []))
        require(
            1 <= number < count,
            "only the milestones before the last one have a check of their own. "
            "The last one is checked together with the whole batch, without --milestone",
        )
    tasks = covered(data, number)
    open_tasks = [i for i, t in tasks.items() if t["state"] not in SETTLED]
    require(not open_tasks, f"some tasks are not accepted yet {open_tasks}")
    waiting = [i for i in tasks if trees.unmerged(data, i)]
    require(not waiting, f"accepted work is not merged yet {waiting}")
    unknown = [i for i in affected if tasks.get(i, {}).get("state") != "accepted"]
    require(not unknown, f"affected tasks must be accepted ones that this check covers {unknown}")
    require(
        (result == "failed") == bool(affected),
        "name the affected tasks when it failed, and none when it passed",
    )
    versions = {i: t["round"] for i, t in tasks.items() if t["state"] == "accepted"}
    require(versions, "no task is accepted")
    old = outdated_audit(data) if number is None and result == "passed" else None
    require(not old, f"{old} audited an older version. Use revise to have it look again first")
    entry = {"at": now().isoformat(timespec="seconds"), "result": result, "note": note}
    entry.update(affected=affected, versions=versions, **({"milestone": number} if number else {}))
    data.setdefault("integration", []).append(entry)
    batch.save(root, data)
    if affected:
        advice = "Reopen the affected tasks with revise, then integrate again"
    else:
        advice = "Run schedule for the next milestone" if number else "Run report and archive"
    return {"batch": str(root), "integration": latest(data, number), "next": advice}


def brief(data, ident):
    """Lines for the ticket: what the user agreed to and where this task stands in it."""
    task, lines = data["tasks"][ident], []
    if task.get("milestone"):
        stage = data["milestones"][task["milestone"] - 1]
        lines.append(f"Milestone {task['milestone']} of {len(data['milestones'])}: {stage['goal']}")
    if data.get("criteria"):
        lines.append("The user considers the whole batch done when:")
        lines += [f"{n}. {c}" for n, c in enumerate(data["criteria"], 1)]
        if not task.get("audit"):
            lines.append("Your part is only the task above. Do not work on the rest of the list.")
    if data.get("excluded"):
        lines.append(f"Not part of this batch: {data['excluded']}")
    if task.get("audit"):
        lines.append(
            "This is the final audit. You changed nothing in this batch, so judge the finished project by "
            "itself and do not rely on what others reported. Go through the list one by one, run a real "
            "check for each, and write met, not met or cannot tell with the command and its result. Then "
            "look for anything the batch broke or left half done, and anything it did that is not part of "
            "it. Work read only, with scripts and data only in the folder of this round. Finding defects "
            "still counts as done."
        )
    return lines
