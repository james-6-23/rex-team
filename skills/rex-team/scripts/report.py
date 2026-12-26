"""Summaries and archive records. Neither deletes files nor touches terminals."""

import batch
import changes
import gates
import live
import monitor
import pool
import trees
from batch import holders, now, one_line, read_file, require, round_dir
from words import LABELS, say


def duration(value, lang):
    if value is None:
        return say(lang, "unknown")
    minutes, seconds = divmod(value, 60)
    hours, minutes = divmod(minutes, 60)
    parts = [say(lang, "{hours} h", hours=hours)] if hours else []
    parts += [say(lang, "{minutes} min", minutes=minutes)] if minutes else []
    return " ".join([*parts, say(lang, "{seconds} s", seconds=seconds)])


def verdict(root, ident, item, lang):
    """First line of a filed receipt, or why it can't be used as evidence any more."""
    if "receipt" not in item:
        return None, None
    path = round_dir(root, ident, item) / "reply.md"
    try:
        text, seen = read_file(path)
    except (OSError, ValueError) as exc:
        return None, say(lang, "cannot read the reply, {reason}", reason=exc)
    if seen != item["receipt"]:
        return None, say(lang, "the reply changed after it was registered, {path}", path=path)
    return text.splitlines()[0], None


def markdown(root, data, errors):
    # Batches from before the setting existed were all reported in Chinese.
    lang = data.get("language", "zh")

    def t(text, **values):
        return say(lang, text, **values)

    def names(values):
        return t(", ").join(values)

    count = live.overview(data)
    gaps, problems, panes, body = [], [], [], []
    for ident, task in data["tasks"].items():
        who = task.get("agent") or t("unassigned")
        body += ["", f"### {ident}  {who}  {task['goal']}", "", f"- {t('Scope')}  {task['scope']}"]
        if task.get("depends_on"):
            body.append(f"- {t('Depends on')}  {names(task['depends_on'])}")
        if task.get("review_of"):
            body.append(f"- {t('Reviews')}  {task['review_of']}")
        if task.get("focus"):
            focus = t("counterexamples") if task["focus"] == "counterexamples" else t("evidence")
            body.append(f"- {t('Focus')}  {focus}")
        if task.get("audit"):
            body.append(f"- {t('Final audit of the whole batch')}")
        if task.get("milestone"):
            body.append(f"- {t('Milestone')}  {task['milestone']}")
        for item in [*task["history"], task]:

            def problem(reason, number=item["round"], ident=ident):
                problems.append(t("{task} round {round}: {reason}", task=ident, round=number, reason=reason))

            folder = round_dir(root, ident, item) if "ticket" in item else None
            line, broken = verdict(root, ident, item, lang)
            label = t(LABELS.get(item["state"], item["state"]))
            if batch.superseded(task, item):
                label = t("not judged, replaced by round {round}", round=item["round"] + 1)
            member = f"  {item['member']}" if item.get("member") else ""
            body.append(f"- {t('Round {round}', round=item['round'])}{member}  {label}")
            if item.get("reviewed"):
                seen = item["reviewed"]
                body.append(f"  - {t('Version reviewed')}  {seen['task']}/r{seen['round']}")
            if item.get("followup"):
                body.append(f"  - {t('Follow-up')}  {item['followup']}")
            body.append(f"  - {t('Conclusion')}  {line or t('none')}")
            if "changes" in item:
                outline = changes.outline(root, ident, item, task["project"], lang)
                body.append(f"  - {t('Changes')}  {outline}")
                for other, files in item["changes"].get("others", {}).items():
                    body.append(
                        f"  - {t('In the scope of {task}, author unknown', task=other)}  {names(files)}"
                    )
                if item["changes"].get("outside"):
                    problems.append(
                        t(
                            "{task} round {round}: changes outside the declared scope  {files}",
                            task=ident,
                            round=item["round"],
                            files=names(item["changes"]["outside"]),
                        )
                    )
                if "unknown" in item["changes"]:
                    problem(outline)
            if monitor.oversize(item):
                problem(monitor.oversize(item, lang))
            if item.get("merged"):
                body.append(f"  - {t('Merged')}  {item['merged']['at']}")
            if item.get("conflict"):
                body.append(f"  - {t('Could not be merged')}  {names(item['conflict']['files'])}")
            if item.get("handover"):
                problem(t("handed over midway by {member}, {note}", member=item["member"], note=item["note"]))
            if item.get("note"):
                note = t("Host's note")
                body.append(f"  - {note}  {item['note']}")
            if "ticket" in item:
                body.append(f"  - {t('Ticket')}  `{folder / 'task.md'}`")
            if "receipt" in item:
                body.append(f"  - {t('Reply')}  `{folder / 'reply.md'}`")
            body.append(f"  - {t('Time taken')}  {duration(live.elapsed(item), lang)}")
            if broken:
                problem(broken)
        if trees.unmerged(data, ident):
            gaps.append("  ".join([ident, t("accepted, but not merged into the project")]))
        if task["state"] != "accepted":
            waits = "members" in data and task["state"] == "planned"
            reasons = [m for _, m in pool.blockers(data, ident, lang)] if waits else []
            gaps.append("  ".join([ident, t(LABELS.get(task["state"], task["state"])), *reasons]))
        if task.get("abandoned"):
            problems.append(
                t(
                    "{task}: panes that vanished before a ticket was sent  {panes}",
                    task=ident,
                    panes=names(task["abandoned"]),
                )
            )
    for ident, item in holders(data).items():
        if item.get("created") and item.get("block") and not item.get("closed"):
            panes.append(f"{ident}  {item['block']}")
    problems += [
        t("{task}: the ticket or reply is damaged, {reason}", task=i, reason=e)
        for i, e in errors.items()
        if not any(p.startswith(i) for p in problems)
    ]
    deadline = data["deadline"]
    if data.get("deadline_at"):
        deadline = t("{text} ({detail})", text=deadline, detail=data["deadline_at"])
    progress = t(
        "{accepted}/{total} accepted, {review} in review",
        accepted=count["accepted"],
        total=count["total"],
        review=count["review"],
    )
    made = now().isoformat(timespec="seconds")
    lines = [
        f"# {data['id']}  {data['goal']}",
        "",
        t("Generated {at} from batch.json and the replies of each round.", at=made),
        "",
        f"- {t('Progress')}  {progress}",
        f"- {t('Mode')}  {t('round table') if data['mode'] == 'discussion' else t('dispatch')}",
        *([f"- {t('Workspace')}  {t('one git worktree per member')}"] if data.get("worktrees") else []),
        f"- {t('Team chosen by')}  {data['source']}",
        f"- {t('Project')}  `{data['project']}`",
        f"- {t('Created')}  {data.get('created_at') or t('unknown')}",
        f"- {t('Deadline')}  {deadline}",
    ]
    if data.get("archived"):
        lines.append(f"- {t('Archived')}  {data['archived']['at']}  {data['archived']['note']}")
    if data.get("excluded"):
        lines.append(f"- {t('Not included')}  {data['excluded']}")
    if data.get("criteria"):
        lines += ["", f"## {t('Done when')}", ""]
        lines += [f"{n}. {c}" for n, c in enumerate(data["criteria"], 1)]

    def checks(number=None):
        rows = []
        for entry in data.get("integration", []):
            if entry.get("milestone") == number:
                passed = entry["result"] == "passed"
                outcome = (
                    t("passed") if passed else t("failed, affecting {tasks}", tasks=names(entry["affected"]))
                )
                rows.append(f"- {entry['at']}  {outcome}  {entry['note']}")
        return rows

    if data.get("milestones"):
        lines += ["", f"## {t('Milestones')}"]
        for number, stage in enumerate(data["milestones"], 1):
            lines += ["", f"### {number}. {stage['goal']}", "", f"- {t('Check')}  {stage['check']}"]
            if number == len(data["milestones"]):
                lines.append(f"- {t('Checked together with the whole batch, see Integration')}")
            else:
                lines += checks(number) or [f"- {t('Not recorded')}"]
    if "members" in data:
        lines += ["", f"## {t('Integration')}", "", *checks()]
        old = gates.outdated_audit(data)
        if old:
            gaps.append(t("{task} audited an older version", task=old))
        last = gates.latest(data)
        if not last or not last["current"]:
            gaps.append(t("the current version has no integration result"))
        elif last["result"] == "failed":
            gaps.append(t("integration failed"))
        if not last:
            lines.append(t("Not recorded"))
        elif not last["current"]:
            old = t("This result is for an older version. Integrate again after the updates")
            lines.append(f"- {old}")
    lines += ["", f"## {t('Open items')}", ""] + ([f"- {g}" for g in gaps] or [t("None")])
    lines += ["", f"## {t('Problems')}", ""] + ([f"- {p}" for p in problems] or [t("None")])
    if panes:
        lines += ["", f"## {t('Panes with no record of being closed')}", "", *(f"- {p}" for p in panes)]
    lines += ["", f"## {t('Tasks and rounds')}", *body]
    return "\n".join(lines) + "\n", gaps, problems, panes


def report(directory):
    data, result = monitor.scan(directory)
    root = batch.locate(directory)
    text, gaps, problems, panes = markdown(root, data, result["errors"])
    batch.atomic_write(root / "report.md", text)
    return {
        "batch": str(root),
        "report": str(root / "report.md"),
        "complete": not gaps,
        "gaps": gaps,
        "problems": problems,
        "open_panes": panes,
    }


def archive(directory, note):
    """Record when and why a batch was put away. Doing it again changes nothing."""
    note = one_line(note)
    errors = monitor.scan(directory)[1]["errors"]
    with batch.locked(directory) as (root, data):
        states = {ident: task["state"] for ident, task in data["tasks"].items()}
        busy = ("launching", "binding", *monitor.DELIVERED, "review")
        again = bool(data.get("archived"))
        if not again:
            require(not errors, f"some replies are damaged, handle them first {errors}")
            left = {i: s for i, s in states.items() if s in busy}
            require(not left, f"some tasks are still running or in review, handle them first {left}")
            data["archived"] = {"at": now().isoformat(timespec="seconds"), "note": note}
            batch.save(root, data)
        extra = {"integration": gates.latest(data)} if "members" in data else {}
        return {
            **extra,
            "batch": str(root),
            "archived": data["archived"],
            "already": again,
            "unresolved": {i: s for i, s in states.items() if s != "accepted"},
        }
