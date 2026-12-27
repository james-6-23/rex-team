"""Command-line entry point for the host. All results are JSON."""

import argparse
import copy
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import batch
import changes
import gates
import layout
import live
import monitor
import pool
import recover
import report
import schedule
import terminal
import trees
from batch import require

SETTLE = 2


def arguments():
    cli = argparse.ArgumentParser(
        description="Tool for the host of a REX team. Use full session and block IDs"
    )
    commands = cli.add_subparsers(dest="command", required=True)
    for name, help_text in [
        ("doctor", "list local CLIs and what REX supports, and check a target"),
        ("list", "list the batches of this project and machine"),
        ("resume", "check the panes and list how to continue, changing nothing"),
        ("create", "create a batch from a JSON plan on standard input"),
        ("launch", "open or bind a pane and write its ticket"),
        ("adopt", "register a pane whose launch was interrupted, or a new host"),
        ("probe", "check the foreground process, status and input box"),
        ("schedule", "list which pool tasks can go out and why others wait, sent only with --apply"),
        ("dispatch", "send a prepared ticket, once"),
        ("status", "collect replies and refresh the index"),
        ("wait", "wait a limited time for the replies of the given tasks, all by default"),
        ("watch", "wait for replies, returning early when a member is stuck or gone"),
        ("handover", "give an unfinished task to a replacement once its member is known to have stopped"),
        ("integrate", "record the host's own check of the whole batch or a milestone"),
        ("merge", "bring an accepted task from its worktree into the project, uncommitted"),
        ("clean", "remove the worktrees of a finished batch, keeping unmerged work as patches"),
        ("mark", "record that a ticket was taken on, is overdue, or how it was judged"),
        ("revise", "write the ticket of the next round, keeping earlier ones"),
        ("close", "close a pane that is confirmed to be free after delivery"),
        ("report", "write a Markdown summary, report.md"),
        ("archive", "record the batch as archived, keeping all files and panes"),
    ]:
        p = commands.add_parser(name, help=help_text)
        if name in ("doctor", "create"):
            p.add_argument("-S", "--server", help="REX host, which has to share the same paths")
            p.add_argument("-s", "--session", required=name == "create")
            p.add_argument("-b", "--host", help="block of the host, once confirmed")
        elif name == "list":
            p.add_argument("-S", "--server", help="REX host, this machine by default")
            p.add_argument(
                "--all",
                action="store_true",
                help="include archived batches and all batches from old versions",
            )
        else:
            p.add_argument("batch", type=Path)
            if name not in ("status", "resume", "report", "archive", "schedule", "clean"):
                p.add_argument(
                    "task", nargs={"wait": "*", "watch": "*", "integrate": "*", "adopt": "?"}.get(name)
                )
        if name in ("create", "list"):
            p.add_argument("--project", type=Path, default=Path.cwd())
        if name == "status":
            p.add_argument("--live", action="store_true", help="also look at every member's pane, read only")
        if name == "watch":
            p.add_argument(
                "--all", action="store_true", help="wait for all replies instead of returning on the first"
            )
            p.add_argument(
                "--receipts", action="store_true", help="only look at replies, ignoring dialogs and exits"
            )
        if name == "adopt":
            p.add_argument(
                "--missing",
                action="store_true",
                help="confirm that the pane does not exist and return to not started",
            )
            p.add_argument("--host", help="full block ID of the new host, the old one stays on record")
        if name == "schedule":
            p.add_argument("--apply", action="store_true", help="assign and send, at most once per round")
            p.add_argument(
                "--timeout", type=float, default=15, help="seconds to wait for members to finish up"
            )
            p.add_argument(
                "--checked",
                action="append",
                help="a member whose input box you checked to be empty, as M01=fingerprint, repeatable",
            )
        if name == "archive":
            p.add_argument("--note", required=True, help="outcome to put on record")
        if name == "launch":
            p.add_argument("--interactive", action="store_true")
            p.add_argument(
                "--arg", action="append", default=[], help="a verified CLI option, one per --arg=value"
            )
        if name == "probe":
            p.add_argument(
                "--no-trust",
                action="store_true",
                help="leave the folder trust dialog to the user, whatever the access",
            )
            p.add_argument(
                "--show",
                action="store_true",
                help="print a screen that needs a person to check it, which may hold private text",
            )
        if name in ("probe", "wait", "watch"):
            p.add_argument("--timeout", type=float, default=0 if name == "probe" else 100)
        if name in ("dispatch", "close"):
            p.add_argument(
                "--checked", help="fingerprint of a screen whose input box the host checked to be empty"
            )
        if name == "mark":
            p.add_argument("state", choices=("received", "pending", "accepted", "failed", "dropped"))
            p.add_argument("--note", required=True)
        if name == "handover":
            p.add_argument("--note", required=True, help="why the member left and what you checked")
            p.add_argument("--to", help="the replacement, chosen by schedule by default")
            p.add_argument(
                "--stopped",
                action="store_true",
                help="the user confirmed that the old member's session has stopped",
            )
        if name == "integrate":
            p.add_argument("--result", required=True, choices=("passed", "failed"))
            p.add_argument("--note", required=True, help="commands you ran and their results")
            p.add_argument("--milestone", type=int, help="check up to this milestone, not the whole batch")
        if name == "revise":
            p.add_argument("--instruction", required=True)
        if name == "close":
            p.add_argument(
                "--released",
                required=True,
                action="store_true",
                help="delivered, not taken over, nothing typed and not to be kept",
            )
    return cli.parse_args()


def probe_until_ready(args):
    # Don't hold the batch lock while a slow CLI starts. Other members can proceed.
    require(0 <= args.timeout < float("inf"), "invalid timeout")
    end = time.monotonic() + args.timeout
    rex = calm = None
    while True:
        with batch.locked(args.batch) as (root, data):
            rex = rex or terminal.Rex(data["server"], data["session"])
            result = terminal.probe(rex, root, data, args.task, not args.no_trust, args.show)
        if result["state"] == "ready" and not result["reported"]:
            # Codex shows an empty prompt for a moment before its trust dialog. Without a status
            # report to go by, believe the prompt only once it has stayed for a while.
            calm = calm or time.monotonic()
            if time.monotonic() - calm < SETTLE:
                time.sleep(0.5)
                continue
        else:
            calm = None
        # A login that is still turning its spinner gets the rest of the time to finish.
        waiting = result.pop("settling", False) or result["state"] == "starting"
        if not waiting or time.monotonic() >= end:
            return result
        time.sleep(min(0.5, max(0, end - time.monotonic())))


def interrupted(number, _):
    # Turn a host timeout into a normal exit, so the event listener is always reaped.
    sys.exit(128 + number)


def take_over(rex, root, data, host):
    """Register a new host pane. The old identity stays on record."""
    rex.target(host)
    require(
        all(t.get("block") != host for t in batch.holders(data).values()),
        "a member's pane cannot be the host",
    )
    if host != data["host"]:
        old = {"host": data["host"], "until": batch.now().isoformat(timespec="seconds")}
        data.setdefault("previous_hosts", []).append(old)
        data["host"] = host
        batch.save(root, data)
    return {"host": host, "previous": data.get("previous_hosts", [])}


def execute(args):
    command = args.command
    if command == "list":
        return recover.listing(args.project, args.server, args.all)
    if command == "resume":
        return recover.resume(args.batch)
    if command == "report":
        return report.report(args.batch)
    if command == "archive":
        return report.archive(args.batch, args.note)
    if command == "watch":
        for number in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, interrupted)
        return live.watch(args.batch, args.timeout, args.task, args.all, args.receipts)
    if command == "status" and args.live:
        return live.status(args.batch)
    if command == "adopt":
        require(bool(args.task) != bool(args.host), "give either a task ID or --host, not both")
        with batch.locked(args.batch) as (root, data):
            require(not data.get("archived"), "the batch is archived")
            rex = terminal.Rex(data["server"], data["session"])
            if args.host:
                return take_over(rex, root, data, args.host)
            return terminal.adopt(rex, root, data, args.task, args.missing)
    if command in ("doctor", "create"):
        rex = terminal.Rex(args.server, args.session)
        if command == "doctor":
            return rex.doctor(args.host)
        project = args.project.resolve(strict=True)
        require(project.is_dir(), "the project folder does not exist")
        data = pool.prepare(json.load(sys.stdin), project, args.host)
        data.update(server=args.server, session=args.session, original_label=rex.inspect(), host=args.host)
        if args.host:
            rex.target(args.host)
        for task in batch.holders(data).values():
            if task["reuse"]:
                rex.target(task["reuse"])
        require(not (args.server and data.get("worktrees")), "worktrees only work on this machine")
        root = batch.create(data)
        if data.get("worktrees"):
            trees.setup(root, data)
        result = monitor.summary(root, data)
        if "members" in data:
            result.update(members=list(data["members"]), max_parallel=data["max_parallel"])
            result["overlaps" if data.get("worktrees") else "serial"] = pool.serial_pairs(data)
        result["grid"] = layout.preview(rex, data, sum(not t["reuse"] for t in batch.holders(data).values()))
        return result
    if command == "schedule":
        return schedule.schedule(args.batch, args.apply, args.timeout, args.checked)
    if command in ("status", "wait"):
        return monitor.wait(args.batch, args.timeout if command == "wait" else 0, getattr(args, "task", None))
    if command == "probe":
        return probe_until_ready(args)
    with batch.locked(args.batch) as (root, data):
        if command == "integrate":
            require(
                "members" in data and not data.get("archived"), "only for a pool batch that is not archived"
            )
            return gates.integrate(root, data, args.result, args.note, args.task, args.milestone)
        if command == "clean":
            rex = terminal.Rex(data["server"], data["session"])
            return trees.clean(root, data, {b["block_id"] for b in rex.everywhere()})
        ident = args.task
        require(
            command == "close" or not data.get("archived"),
            "the batch is archived, so it can only be queried, reported on or have its panes closed",
        )
        if ident in data.get("members", {}):
            require(command in ("launch", "close"), f"{command} needs a task ID")
            rex = terminal.Rex(data["server"], data["session"])
            if command == "launch":
                return terminal.launch(rex, root, data, ident, args.arg, args.interactive)
            return terminal.close(rex, root, data, ident, args.checked)
        require(ident in data["tasks"], f"the batch has no task {ident}")
        task = data["tasks"][ident]
        before = copy.deepcopy(task)
        monitor.receive(root, data, ident)
        if task != before:
            batch.save(root, data)
        if command == "mark":
            allowed = {
                "received": ("sent", "sending", "pending", "received"),
                "pending": ("received", "sent", "sending"),
                "accepted": ("review",),
                "failed": ("review",),
                "dropped": ("planned", "review", "failed", "blocked"),
            }
            require(
                task["state"] in allowed[args.state]
                and (task["state"] != "review" or before["state"] == "review"),
                "wrong state, or the reply only just arrived. Run status and review it yourself first",
            )
            owed = pool.outstanding(data, ident) if args.state == "accepted" else []
            require(not owed, f"finish the review of the current version first {owed}")
            if args.state == "accepted":
                # What gets accepted must be what was handed in and, for a review, what was read.
                for name in filter(None, (ident, task.get("review_of"))):
                    target = data["tasks"][name]
                    if name == ident or target["round"] == task["reviewed"]["round"]:
                        moved = changes.drift(root, name, target)
                        require(
                            not moved,
                            f"{name} files were changed after delivery "
                            f"{moved[:10]}. Restore them or deliver again",
                        )
            task.update(state=args.state, note=batch.one_line(args.note))
            if args.state != "pending" and args.state not in task.get("times", {}):
                batch.stamp(task, args.state)
            batch.save(root, data)
            reason = changes.unverified(task)
            if args.state == "accepted" and reason:
                return dict(monitor.summary(root, data), unverified={ident: reason})
        elif command == "merge":
            return trees.merge(root, data, ident)
        elif command == "revise":
            batch.revise(root, data, ident, args.instruction)
        elif command == "handover":
            rex = terminal.Rex(data["server"], data["session"])
            require("members" in data, "a batch with fixed tasks has no replacements, ask the user to decide")
            owner = task.get("member") or task.get("pinned")
            require(owner, "the task has no member yet, just use schedule")
            pane = task if task.get("block") else data["members"][owner]
            terminal.confirm_stopped(rex, data, pane, owner, args.stopped)
            return pool.transfer(root, data, ident, args.note, args.to)
        else:
            rex = terminal.Rex(data["server"], data["session"])
            if command == "launch":
                return terminal.launch(rex, root, data, ident, args.arg, args.interactive)
            if command == "dispatch":
                return schedule.dispatch(rex, root, data, ident, args.checked)
            if command == "close":
                return terminal.close(rex, root, data, ident, args.checked)
        return monitor.summary(root, data)


if __name__ == "__main__":
    trees.UMASK = os.umask(0o077)
    options = arguments()
    try:
        output = execute(options)
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    print(json.dumps(output, ensure_ascii=False))
    if output.get("errors"):
        sys.exit(2)
    if (
        (options.command == "wait" and output["pending"])
        or (options.command == "watch" and output["reason"] not in ("receipt", "complete"))
        or (options.command == "merge" and "conflicts" in output)
        or (options.command == "probe" and output["state"] != "ready")
    ):
        sys.exit(1)
