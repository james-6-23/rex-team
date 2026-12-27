"""Recovery, live status, member notes, watch, report and archive, all against a fake Rex."""

import json
import os
import subprocess
import sys
import time
import unittest
from argparse import Namespace
from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "skills/rex-team/scripts")]
import batch
import live
import monitor
import recover
import report
import rex_team
import terminal
import test_rex_team as base


class TeamRex(base.FakeRex):
    """A fake server with several members, each with its own process, screen and status."""

    base = ["false"]

    def __init__(self, root):
        super().__init__(root)
        self.members, self.down, self.missing = {}, False, False

    def blocks(self):
        if self.down:
            raise RuntimeError("Error: no Rex server is running")
        if self.missing:
            raise RuntimeError(f'Error: session target "{self.session}" not found')
        return self.rows.copy()

    def inspect(self):
        self.blocks()
        return "project"

    def everywhere(self):
        return list(self.blocks().values())

    def json(self, *args):
        self.commands.append(args)
        n = len(self.members) + 1
        block = f"block:m{n}"
        self.rows[block] = {
            "block_id": block,
            "window_id": "window:host",
            "label": args[args.index("--label") + 1],
            "creator_name": "com.superlogical.terminal",
        }
        self.members[block] = {
            "fg": {**self.fg, "pid": 100 + n, "cwd": args[args.index("--cwd") + 1]},
            "screen": "❯",
            "records": [],
            "exit": None,
        }
        return {"block_ids": [block]}

    def call(self, block, method):
        member = self.members[block]
        if member.get("fail"):
            raise subprocess.TimeoutExpired("rex", 15)
        if method == "process":
            return {"foreground": member["fg"], "last_exit": member["exit"]}
        return {"records": member["records"]}

    def screen(self, block):
        return self.members[block]["screen"], True


class Phase3(unittest.TestCase):
    def setUp(self):
        base.HostTests.setUp(self)
        self.rex = TeamRex(self.project)
        stub = patch.object(terminal, "Rex", return_value=self.rex)
        stub.start()
        self.addCleanup(stub.stop)

    def make(self, count=1, launch=True, dispatch=False, **extra):
        self.plan["tasks"] = self.plan["tasks"][:1] * count
        self.plan.update(extra)
        data = batch.prepare(self.plan, self.project, "block:host")
        data.update(host="block:host", session=self.rex.session, server=None, original_label="project")
        self.root = batch.create(data)
        self.ids = list(data["tasks"])
        for ident in self.ids if launch or dispatch else []:
            self.run_cli("launch", task=ident, arg=[], interactive=False)
        for ident in self.ids if dispatch else []:
            self.run_cli("dispatch", task=ident, checked=None)
            self.member(ident)["screen"] = "❯"
            self.member(ident)["records"] = [{"state": "working"}]
        self.rex.commands.clear()

    def run_cli(self, command, **kw):
        return rex_team.execute(Namespace(**{"command": command, "batch": self.root, "task": None, **kw}))

    def data(self):
        return batch.load(self.root)[1]

    def task(self, ident="T-01"):
        return self.data()["tasks"][ident]

    def edit(self, ident="T-01", drop=(), **fields):
        with batch.locked(self.root) as (root, data):
            data["tasks"][ident].update(fields)
            for name in drop:
                data["tasks"][ident].pop(name, None)
            batch.save(root, data)

    def member(self, ident="T-01"):
        return self.rex.members[self.task(ident)["block"]]

    def folder(self, ident="T-01"):
        return batch.paths(self.root, ident, self.task(ident))

    def reply(self, ident="T-01", state="done"):
        folder, key = self.folder(ident)
        path = folder / "reply.md"
        path.write_text(f"{state} 已核实\nKEY {key}\nBLOCK {self.task(ident)['block']}\n\n关键证据")
        return path

    def note(self, name, ident="T-01", **fields):
        folder, key = self.folder(ident)
        value = {"key": key, "block": self.task(ident)["block"], "at": batch.now().isoformat(), **fields}
        (folder / name).write_text(json.dumps(value))

    def progress(self, ident="T-01", stage="核对", summary="已读完输入", **fields):
        self.note("progress.json", ident, stage=stage, summary=summary, **fields)

    def files(self):
        return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def plan_for(self, ident="T-01"):
        """Resume twice. Neither run may touch files or type anything."""
        before = self.files()
        first, second = recover.resume(self.root), recover.resume(self.root)
        self.assertEqual(first, second)
        self.assertEqual(self.files(), before)
        self.assertFalse(self.rex.commands)
        return first["tasks"][ident]


class Recovery(Phase3):
    def test_interrupted_before_pane_exists(self):
        self.make(launch=False)
        self.assertEqual(self.plan_for()["action"], "launch")
        lost = patch.object(self.rex, "json", side_effect=subprocess.TimeoutExpired("rex", 15))
        with lost, self.assertRaises(subprocess.TimeoutExpired):
            self.run_cli("launch", arg=[], interactive=False, task="T-01")
        step = self.plan_for()
        self.assertEqual((step["state"], step["action"]), ("launching", "reset"))
        self.assertIn("--missing", step["command"])
        adopt = {"task": "T-01", "host": None}
        with self.assertRaises(ValueError):
            self.run_cli("adopt", missing=True, **adopt)  # Rex may still be creating it.
        self.edit(times={"launching": (batch.now() - timedelta(minutes=2)).isoformat()})
        self.run_cli("adopt", missing=True, **adopt)
        self.run_cli("launch", task="T-01", arg=[], interactive=False)
        self.assertEqual(self.task()["state"], "prepared")
        self.assertEqual(len(self.rex.members), 1)

    def test_interrupted_after_pane_exists(self):
        """The server created the pane but the reply never reached the script."""
        for stop in ("before_block_saved", "before_ticket", "after_ticket_file"):
            with self.subTest(stop=stop):
                self.rex.__init__(self.project)
                self.make(launch=False)
                original, make = batch.save, self.rex.json

                def lost(*args, make=make):
                    make(*args)
                    raise subprocess.TimeoutExpired("rex", 15)

                def killed(root, data, original=original):
                    if data["tasks"]["T-01"]["state"] == "prepared":
                        raise OSError("killed")
                    original(root, data)

                broken = {
                    "before_block_saved": patch.object(self.rex, "json", side_effect=lost),
                    "before_ticket": patch.object(terminal, "bind", side_effect=OSError("killed")),
                    "after_ticket_file": patch.object(terminal, "save", side_effect=killed),
                }[stop]
                with broken, self.assertRaises((OSError, subprocess.TimeoutExpired)):
                    self.run_cli("launch", task="T-01", arg=[], interactive=False)
                self.rex.commands.clear()
                step = self.plan_for()
                self.assertEqual(step["action"], "adopt", step)
                with self.assertRaises(ValueError):
                    self.run_cli("launch", task="T-01", arg=[], interactive=False)
                with self.assertRaises(ValueError):
                    self.run_cli("adopt", task="T-01", missing=True, host=None)
                self.run_cli("adopt", task="T-01", missing=False, host=None)
                self.assertEqual(self.task()["block"], "block:m1")
                self.assertEqual(self.plan_for()["action"], "dispatch")
                with self.assertRaises(ValueError):
                    self.run_cli("adopt", task="T-01", missing=False, host=None)
                self.assertEqual(len(self.rex.members), 1)

    def label(self, n=1):
        return self.rex.rows[f"block:m{n}"]["label"]

    def test_panes_get_readable_titles(self):
        self.make()
        self.assertEqual((self.label(), self.task()["label"]), ("复现", "复现"))
        self.rex.__init__(self.project)
        self.make(2)
        self.assertEqual([self.label(1), self.label(2)], ["复现 1", "复现 2"])
        self.run_cli("dispatch", task="T-01", checked=None)

    def test_title_is_optional_and_never_blocks_a_launch(self):
        run = self.rex.run
        for renamed in (False, True):  # The server may have done it before the client gave up.
            with self.subTest(renamed=renamed):
                self.rex.__init__(self.project)
                self.make(launch=False)

                def late(*args, renamed=renamed):
                    if args[:2] != ("block", "rename"):
                        return run(*args)
                    if renamed:
                        run(*args)
                    raise subprocess.TimeoutExpired("rex", 15)

                with patch.object(self.rex, "run", side_effect=late):
                    self.run_cli("launch", task="T-01", arg=[], interactive=False)
                label = "复现" if renamed else terminal.pane_label(self.root, "T-01")
                self.assertEqual((self.label(), self.task()["label"]), (label, label))
                self.run_cli("dispatch", task="T-01", checked=None)

    def test_interrupted_right_after_the_title_changed(self):
        self.make(launch=False)
        original = batch.save

        def killed(root, data):
            if data["tasks"]["T-01"].get("label") == "复现":
                raise OSError("killed")
            original(root, data)

        with patch.object(terminal, "save", side_effect=killed), self.assertRaises(OSError):
            self.run_cli("launch", task="T-01", arg=[], interactive=False)
        self.rex.commands.clear()
        self.assertEqual(self.label(), "复现")
        self.assertEqual(self.task()["label"], terminal.pane_label(self.root, "T-01"))
        self.assertEqual(self.plan_for()["action"], "adopt")
        self.run_cli("adopt", task="T-01", missing=False, host=None)
        self.assertEqual((self.task()["state"], self.task()["label"]), ("prepared", "复现"))

    def test_ambiguous_or_replaced_pane_is_left_alone(self):
        self.make()
        self.edit(state="launching", drop=("block", "window", "ticket", "pid"))
        self.rex.rows["block:m1"]["label"] = terminal.pane_label(self.root, "T-01")
        self.rex.rows["block:twin"] = {**self.rex.rows["block:m1"], "block_id": "block:twin"}
        step = self.plan_for()
        self.assertEqual(step["action"], "inspect")
        with self.assertRaises(ValueError):
            self.run_cli("adopt", task="T-01", missing=False, host=None)
        del self.rex.rows["block:twin"]
        self.rex.members["block:m1"]["fg"]["cwd"] = "/"
        with self.assertRaises(ValueError):
            self.run_cli("adopt", task="T-01", missing=False, host=None)
        self.assertEqual(self.task()["state"], "launching")

    def test_prepared_member_that_exited_can_start_over(self):
        self.make()
        self.edit(times={}, trust_actions=[{"action": "enter", "dialog": "seen"}])
        with self.assertRaises(ValueError):
            self.run_cli("adopt", task="T-01", missing=True, host=None)
        del self.rex.rows["block:m1"]
        self.assertEqual(self.plan_for()["action"], "reset")
        self.edit(cleared=1)
        self.run_cli("adopt", task="T-01", missing=True, host=None)
        task = self.task()
        # The next pane is a fresh start.
        self.assertFalse({"cleared", "slot"} & set(task))
        self.assertEqual(
            (task["state"], task["abandoned"], task["trust_actions"]), ("planned", ["block:m1"], [])
        )
        self.run_cli("launch", task="T-01", arg=[], interactive=False)
        self.assertIn("BLOCK block:m2", (self.folder()[0] / "task.md").read_text())

    def test_interrupted_while_sending(self):
        self.make()
        folder, key = self.folder()
        self.edit(state="sending")
        step = self.plan_for()
        self.assertEqual(step["action"], "inspect")
        self.assertIn("Never send again", step["advice"])
        self.member()["screen"] = "❯ " + terminal.ticket_message(folder / "task.md", key)
        self.member()["records"] = [{"state": "idle"}]
        self.assertEqual(self.plan_for()["action"], "enter")
        # The member got it after all, so its own acknowledgement settles the question.
        self.member()["screen"] = "❯"
        self.member()["records"] = [{"state": "working"}]
        self.note("ack.json")
        self.assertEqual(self.plan_for()["action"], "watch")
        monitor.wait(self.root, 0)
        self.assertEqual(self.task()["state"], "received")
        with self.assertRaises(ValueError):
            self.run_cli("dispatch", task="T-01", checked=None)
        self.assertFalse(self.rex.commands)

    def test_busy_member_without_status_reports_is_not_called_idle(self):
        self.plan["tasks"][0]["agent"] = "grok"
        self.rex.fg["name"] = "grok"
        self.make(dispatch=True)
        self.member().update(screen=base.SCREENS["grok"]["busy"], records=[])
        result = live.status(self.root)
        self.assertEqual(result["tasks"]["T-01"]["terminal"], "working")
        self.assertNotIn("idle", [a["code"] for a in result["tasks"]["T-01"]["alerts"]])
        self.member()["screen"] = base.SCREENS["grok"]["finished"]
        result = live.status(self.root)
        self.assertIn("idle", [a["code"] for a in result["tasks"]["T-01"]["alerts"]])

    def test_late_receipt_stays_in_its_round(self):
        self.make(dispatch=True)
        self.edit(state="pending")
        del self.rex.rows["block:m1"]
        self.assertEqual(self.plan_for()["action"], "inspect")
        self.reply()
        step = self.plan_for()
        self.assertEqual((step["action"], step["state"]), ("collect", "pending"))
        self.assertEqual(step["command"], f"status {self.root}")
        monitor.wait(self.root, 0)
        self.assertEqual((self.task()["state"], self.task()["round"]), ("review", 1))
        self.assertEqual(self.plan_for()["action"], "review")

    def test_finished_changed_and_failed_tasks(self):
        self.make(3, dispatch=True)
        paths = [self.reply("T-01"), self.reply("T-02"), self.reply("T-03", "blocked")]
        monitor.wait(self.root, 0)
        for ident in ("T-01", "T-02"):
            self.run_cli("mark", task=ident, state="accepted", note="已复核")
        paths[1].write_text("done 被改过")
        self.assertEqual(self.plan_for("T-01")["action"], "skip")
        self.assertEqual(self.plan_for("T-02")["action"], "inspect")
        self.assertEqual(self.plan_for("T-03")["action"], "decide")
        self.run_cli("revise", task="T-03", instruction="换一种方法")
        self.rex.commands.clear()
        self.member("T-03")["records"] = []
        step = self.plan_for("T-03")
        self.assertEqual((step["action"], step["round"]), ("dispatch", 2))
        self.assertEqual(step["history"][0]["state"], "blocked")

    def test_interrupted_revision_can_run_again(self):
        self.make(dispatch=True)
        self.reply(state="blocked")
        monitor.wait(self.root, 0)
        with patch.object(batch, "save", side_effect=OSError("killed")), self.assertRaises(OSError):
            self.run_cli("revise", task="T-01", instruction="继续")
        self.assertEqual(self.task()["round"], 1)
        self.run_cli("revise", task="T-01", instruction="继续")
        self.assertEqual((self.task()["round"], len(self.task()["history"])), (2, 1))

    def test_dialog_and_unreachable_server(self):
        self.make(dispatch=True)
        self.member()["records"] = [{"state": "blocked", "kind": "permission"}]
        self.assertEqual(self.plan_for()["action"], "dialog")
        self.rex.down = True
        self.assertEqual(self.plan_for()["action"], "wait")
        self.rex.down, self.rex.missing = False, True
        self.assertEqual(recover.resume(self.root)["session"]["state"], "session_missing")
        self.assertEqual(self.plan_for()["action"], "inspect")

    def test_new_host_keeps_the_old_record(self):
        self.make()
        self.rex.rows["block:next"] = {**self.rex.rows["block:host"], "block_id": "block:next"}
        with self.assertRaises(ValueError):
            self.run_cli("adopt", host="block:m1", missing=False)
        for _ in range(2):
            self.run_cli("adopt", host="block:next", missing=False)
        data = self.data()
        self.assertEqual((data["host"], len(data["previous_hosts"])), ("block:next", 1))
        self.assertEqual(data["previous_hosts"][0]["host"], "block:host")
        self.assertFalse(self.rex.commands)

    def test_layout_anchor_must_still_exist(self):
        self.make(2, launch=False)
        del self.rex.rows["block:host"]
        self.assertEqual(self.plan_for()["action"], "inspect")
        self.make(2, launch=False, layout="shared")
        self.assertEqual(self.plan_for("T-01")["action"], "launch")
        self.assertEqual(self.plan_for("T-02")["action"], "wait")


class Listing(Phase3):
    def find(self, project=None, server=None, everything=False):
        return recover.listing(project or self.project, server, everything)

    def test_filters_and_never_picks_for_the_user(self):
        self.make(2)
        first = self.root.name
        result = self.find()
        self.assertEqual((result["unfinished"], result["batches"][0]["open"]), ([first], 2))
        self.make()
        result = self.find()
        self.assertEqual(set(result["unfinished"]), {first, self.root.name})
        self.assertIn("Ask the user", result["next"])
        link = self.project / "link"
        link.symlink_to(self.project)
        self.assertEqual(len(self.find(link)["batches"]), 2)
        for other in (self.find("/"), self.find(server="other")):
            self.assertEqual((other["batches"], other["hidden"]["other_project_or_host"]), ([], 2))

    def test_legacy_corrupt_and_future_batches(self):
        self.make()
        old = batch.BASE / "B-old"
        (old / "T-01/r1").mkdir(parents=True, mode=0o700)
        old.chmod(0o700)
        (old / "index.md").write_text(f"项目 {self.project}\n")
        (old / "T-01/r1/reply.md").write_text("done")
        data = json.loads((self.root / "batch.json").read_text())
        (self.root / "batch.json").write_text(json.dumps({**data, "version": 9}))
        result = self.find()
        self.assertEqual([x["batch"] for x in result["legacy"]], [str(old)])
        self.assertEqual(list(result["broken"]), [str(self.root)])
        with self.assertRaises(ValueError):
            recover.resume(self.root)
        found = recover.resume(old)
        self.assertTrue(found["legacy"])
        self.assertEqual(found["files"], [str(old / "T-01/r1/reply.md")])
        self.assertFalse((old / "batch.json").exists())

    def test_old_batch_without_new_fields(self):
        self.make(dispatch=True)
        with batch.locked(self.root) as (root, data):
            for field in ("created_at", "deadline_at"):
                data.pop(field)
            data["tasks"]["T-01"].pop("times")
            batch.save(root, data)
        self.assertIsNone(self.find()["batches"][0]["created_at"])
        self.assertIsNotNone(self.find()["batches"][0]["last_activity"])
        row = live.status(self.root)["tasks"]["T-01"]
        self.assertIsNone(row["elapsed_seconds"])
        self.assertIsNone(row["times"])
        self.assertEqual(self.plan_for()["action"], "watch")
        self.reply()
        self.assertIn("Time taken  unknown", Path(report.report(self.root)["report"]).read_text())


class Live(Phase3):
    def codes(self, result, ident="T-01"):
        return [a["code"] for a in result["tasks"][ident]["alerts"]]

    def test_one_broken_member_never_hides_the_rest(self):
        self.make(6, dispatch=True)
        del self.rex.rows["block:m1"]
        self.member("T-02")["fg"]["name"] = "vim"
        self.member("T-03")["fail"] = True
        self.reply("T-04").write_text("坏回执")
        self.member("T-05")["records"] = [{"state": "blocked", "kind": "permission"}]
        self.progress("T-06")
        # A pid is only on record after a probe.
        self.edit("T-02", pid=102)
        result = live.status(self.root)
        seen = {i: t["terminal"] for i, t in result["tasks"].items()}
        self.assertEqual(
            seen,
            {
                "T-01": "gone",
                "T-02": "replaced",
                "T-03": "unreachable",
                "T-04": "working",
                "T-05": "waiting",
                "T-06": "working",
            },
        )
        self.assertIn("T-04", result["errors"])
        self.assertEqual(result["tasks"]["T-06"]["progress"]["summary"], "已读完输入")
        self.assertIn("unconfirmed", self.codes(result, "T-06"))
        self.assertFalse(self.rex.commands)

    def test_trust_dialog_is_reported_not_answered(self):
        self.make()
        self.member()["records"] = [{"state": "blocked"}]
        self.member()["screen"] = base.SCREENS["codex"]["trust"]
        row = live.status(self.root)["tasks"]["T-01"]
        self.assertEqual((row["terminal"], row["detail"]), ("waiting", "folder trust dialog"))
        self.assertFalse(self.rex.commands)
        self.assertEqual(self.task()["trust_actions"], [])

    def test_idle_is_not_delivery_and_progress_counts_acceptance(self):
        self.make(3, dispatch=True, deadline_at="2020-01-01T00:00:00Z")
        self.member()["records"] = [{"state": "done"}]
        self.reply("T-02")
        self.reply("T-03")
        monitor.wait(self.root, 0)
        self.run_cli("mark", task="T-03", state="accepted", note="已复核")
        result = live.status(self.root)
        self.assertEqual(result["tasks"]["T-01"]["state"], "sent")
        self.assertEqual(self.codes(result), ["unconfirmed", "idle", "overdue"])
        progress = result["progress"]
        self.assertEqual([progress[k] for k in ("accepted", "review", "total")], [1, 1, 3])
        self.assertEqual(self.codes(result, "T-02"), [])
        self.assertIsNotNone(result["tasks"]["T-02"]["elapsed_seconds"])
        old = (batch.now() - timedelta(hours=1)).isoformat()
        self.edit(times={"sending": old, "sent": old})
        self.assertIn("quiet", self.codes(live.status(self.root)))
        self.assertEqual(self.task()["state"], "sent")

    def test_record_changing_during_the_query_is_flagged(self):
        self.make(dispatch=True)

        def meanwhile(rex, root, ident, task):
            self.edit(round=2)
            return {"terminal": "idle"}

        with patch.object(live, "observe", side_effect=meanwhile):
            result = live.status(self.root)
        self.assertEqual(result["tasks"]["T-01"]["terminal"], "stale")

    def test_query_runs_without_the_batch_lock(self):
        self.make(dispatch=True)

        def locks(rex, root, ident, task):
            self.edit(note="锁可用")
            return {"terminal": "idle"}

        with patch.object(live, "observe", side_effect=locks):
            live.status(self.root)
        self.assertEqual(self.task()["note"], "锁可用")

    def test_deadline_needs_a_zone(self):
        for bad in ("2026-01-01T00:00:00", "明天", 5):
            self.plan["deadline_at"] = bad
            with self.subTest(value=bad), self.assertRaises(ValueError):
                batch.prepare(self.plan, self.project, "block:host")


class Notes(Phase3):
    def collect(self):
        return monitor.wait(self.root, 0)

    def test_valid_notes_and_history(self):
        self.make(dispatch=True)
        self.note("ack.json")
        self.progress()
        result = self.collect()
        self.assertNotIn("ignored", result)
        self.assertEqual(result["tasks"]["T-01"]["state"], "received")
        self.assertIn("received", self.task()["times"])
        self.reply(state="failed")
        self.progress(stage="改写", summary="回执之后的进展")
        self.collect()
        self.assertEqual(self.task()["state"], "failed")
        self.collect()
        self.run_cli("revise", task="T-01", instruction="补证据")
        task = self.task()
        self.assertFalse({"ack", "progress"} & set(task))
        self.assertTrue({"ack", "progress", "times"} <= set(task["history"][0]))

    def test_member_times_are_kept_in_local_time(self):
        self.make(dispatch=True)
        at = batch.now().replace(microsecond=0) + timedelta(seconds=1)
        local = at.isoformat()
        # A zone no test machine uses, so the check also holds where local time is UTC.
        foreign = at.astimezone(timezone(timedelta(hours=5, minutes=45))).isoformat()
        self.note("ack.json", at=foreign)
        self.progress(at=foreign)
        self.assertNotIn("ignored", self.collect())
        task = self.task()
        self.assertEqual(
            [task["times"]["received"], task["ack"]["at"], task["progress"]["at"]], [local, local, local]
        )

    def test_bad_notes_are_ignored_and_reported(self):
        self.make(dispatch=True)
        folder, key = self.folder()
        past = (batch.now() - timedelta(hours=1)).isoformat()
        future = (batch.now() + timedelta(hours=1)).isoformat()
        for fields in (
            {"key": key.replace("r1", "r2")},
            {"key": key.replace("T-01", "T-02")},
            {"block": "block:other"},
            {"at": past},
            {"at": future},
            {"at": "2026-01-01T00:00:00"},
            {"at": None},
        ):
            with self.subTest(fields=fields):
                self.note("ack.json", **fields)
                self.assertIn("T-01", self.collect()["ignored"])
                self.assertEqual(self.task()["state"], "sent")
        (folder / "ack.json").unlink()
        (folder / "ack.json").symlink_to(self.root / "batch.json")
        self.assertIn("T-01", self.collect()["ignored"])
        for text in ("[]", "{", "x" * 9000):
            (folder / "progress.json").write_text(text)
            self.assertEqual(len(self.collect()["ignored"]["T-01"]), 2)
        self.progress(summary="长" * 201)
        self.assertEqual(len(self.collect()["ignored"]["T-01"]), 2)
        self.assertNotIn("progress", self.task())
        # Delivery still works without either note.
        self.reply()
        self.assertEqual(self.collect()["tasks"]["T-01"]["state"], "review")

    def test_blank_lines_in_a_receipt_are_harmless(self):
        self.make(dispatch=True)
        path = self.reply()
        path.write_text(path.read_text().replace("\nKEY", "\n\nKEY"))
        self.assertEqual(self.collect()["tasks"]["T-01"]["state"], "review")

    def test_older_progress_does_not_replace_newer(self):
        self.make(dispatch=True)
        sent = (batch.now() - timedelta(minutes=10)).isoformat()
        self.edit(times={"sending": sent, "sent": sent})
        self.progress(summary="较新")
        self.collect()
        self.progress(summary="较旧", at=(batch.now() - timedelta(minutes=5)).isoformat())
        self.assertIn("ignored", self.collect())
        self.assertEqual(self.task()["progress"]["summary"], "较新")

    def test_ticket_commands_really_produce_valid_notes(self):
        self.make(dispatch=True)
        text = (self.folder()[0] / "task.md").read_text()
        commands = [part.split("\n```", 1)[0] for part in text.split("```sh\n")[1:]]
        self.assertEqual(len(commands), 2)
        for command in commands:
            subprocess.run(["/bin/sh", "-c", command], check=True)
        self.assertNotIn("ignored", self.collect())
        self.assertEqual(self.task()["progress"]["stage"], "STAGE")
        self.assertEqual(self.task()["state"], "received")

    def test_manual_mark_still_works_with_an_ack(self):
        self.make(dispatch=True)
        self.note("ack.json")
        self.run_cli("mark", task="T-01", state="received", note="看到成员读取工单")
        self.assertEqual(self.task()["state"], "received")
        self.reply()
        with self.assertRaises(ValueError):
            self.run_cli("mark", task="T-01", state="accepted", note="没看就验收")


class FakeEvents:
    """Scripted event stream. Each step runs when watch goes to sleep."""

    steps = ()
    lost_from = 99

    def __init__(self, rex, blocks):
        self.blocks, self.exits, self.lost = set(blocks), {}, False
        self.live = live.threading.Event()
        self.live.set()
        self.count, self.closed = 0, False
        type(self).last = self

    def wait(self, limit):
        self.count += 1
        self.lost = self.count >= self.lost_from
        if self.count <= len(self.steps):
            self.steps[self.count - 1](self)
            return True
        time.sleep(min(limit, 0.01))
        return False

    def close(self):
        self.closed = True


class Watch(Phase3):
    def watch(self, steps=(), timeout=0.3, lost_from=99, **kw):
        events = type("Scripted", (FakeEvents,), {"steps": steps, "lost_from": lost_from})
        with patch.object(live, "Events", events), patch.object(live.time, "sleep"):
            result = live.watch(self.root, timeout, **kw)
        self.assertFalse(self.rex.commands)
        if hasattr(events, "last"):
            self.assertTrue(events.last.closed)
        return result

    def test_first_receipt_then_the_rest(self):
        self.make(3, dispatch=True)
        result = self.watch([lambda _: self.reply("T-02")])
        self.assertEqual((result["reason"], result["triggered"]), ("receipt", ["T-02"]))
        self.assertEqual(result["pending"], ["T-01", "T-03"])
        self.assertIn("again", result["next"])
        # An unreviewed receipt comes straight back. An accepted one never does.
        self.assertEqual(self.watch()["triggered"], ["T-02"])
        self.run_cli("mark", task="T-02", state="accepted", note="已复核")
        result = self.watch([lambda _: self.reply("T-01"), lambda _: self.reply("T-03")], every=True)
        self.assertEqual((result["reason"], result["pending"]), ("complete", []))
        self.assertNotIn("next", result)

    def test_receipt_written_between_scan_and_subscription(self):
        self.make(dispatch=True)
        original = FakeEvents.__init__

        def slow(events, rex, blocks):
            original(events, rex, blocks)
            self.reply()

        with patch.object(FakeEvents, "__init__", slow):
            self.assertEqual(self.watch()["reason"], "complete")

    def test_handled_failure_does_not_trigger_again(self):
        self.make(2, dispatch=True)
        self.reply("T-01", "failed")
        self.assertEqual(self.watch()["triggered"], ["T-01"])
        self.assertEqual(self.watch()["reason"], "timeout")

    def test_permission_exit_and_help(self):
        self.make(3, dispatch=True)

        def ask(_):
            self.member("T-01")["records"] = [{"state": "blocked", "kind": "permission"}]

        result = self.watch([ask, ask, ask])
        self.assertEqual((result["reason"], result["triggered"]), ("attention", ["T-01"]))
        self.assertEqual(result["alerts"]["T-01"][0]["code"], "waiting")

        def leave(events):
            self.rex.rows.pop("block:m2", None)
            events.exits["block:m2"] = "exit code 3"

        result = self.watch([leave], selected=["T-02"])
        self.assertIn("exit code 3", result["alerts"]["T-02"][0]["message"])
        result = self.watch([lambda _: self.progress("T-03", "blocked", "缺少依赖")], selected=["T-03"])
        self.assertIn("缺少依赖", str(result["alerts"]["T-03"]))
        # The host already knows about these and only wants receipts.
        self.assertEqual(self.watch(receipts=True)["reason"], "timeout")

    def test_member_that_stops_without_a_reply_wakes_the_host(self):
        self.make(2, dispatch=True)
        busy, resting = [{"state": "working"}], [{"state": "idle"}]
        for ident, records in (("T-01", resting), ("T-02", busy)):
            self.member(ident)["records"] = records
        # Members pause for a moment now and then, which is no news.
        self.assertEqual(self.watch()["reason"], "timeout")
        with patch.object(live, "STALLED", 0.1):
            result = self.watch()
            self.assertEqual((result["reason"], result["triggered"]), ("attention", ["T-01"]))
            self.assertIn("idle", [a["code"] for a in result["alerts"]["T-01"]])
            self.assertEqual(self.watch(receipts=True)["reason"], "timeout")

    def test_work_in_between_starts_the_idle_count_again(self):
        self.make(dispatch=True)
        look = live.Watch(self.root, ["T-01"], set(), False, False)
        look.data, look.result = monitor.scan(self.root, ["T-01"])
        with patch.object(live.time, "monotonic") as clock:
            for at, state, told in ((0, "idle", 0), (29, "idle", 0), (31, "idle", 1), (32, "working", 0)):
                self.member()["records"] = [{"state": state}]
                clock.return_value = at
                look.observe()
                self.assertEqual(bool(look.urgent()), bool(told), at)
            self.member()["records"] = [{"state": "idle"}]
            for at, told in ((40, 0), (69, 0), (70, 1)):
                clock.return_value = at
                look.observe()
                self.assertEqual(bool(look.urgent()), bool(told), at)

    def test_receipt_wins_when_the_member_exits_after_delivery(self):
        self.make(dispatch=True)

        def finish(_):
            self.reply()
            self.rex.rows.pop("block:m1", None)

        self.assertEqual(self.watch([finish])["reason"], "complete")

    def test_passing_dialog_is_not_reported(self):
        self.make(dispatch=True)
        flashes = iter([[{"state": "blocked", "kind": "permission"}]])
        original = self.rex.call

        def call(block, method):
            if method == "program_status":
                return {"records": next(flashes, [{"state": "working"}])}
            return original(block, method)

        with patch.object(self.rex, "call", side_effect=call):
            self.assertEqual(self.watch()["reason"], "timeout")

    def test_lost_events_and_unreachable_rex_fall_back_to_files(self):
        self.make(dispatch=True)

        def nothing(_):
            pass

        result = self.watch([nothing, nothing, lambda _: self.reply()], lost_from=1)
        self.assertEqual((result["reason"], result["events"]), ("complete", "lost"))
        self.make(dispatch=True)
        self.rex.down = True
        self.assertEqual(self.watch([lambda _: self.reply()])["reason"], "complete")

    def test_nothing_sent_bad_receipt_and_bad_arguments(self):
        self.make()
        result = self.watch()
        self.assertEqual((result["reason"], result["undelivered"]), ("not_dispatched", ["T-01"]))
        self.make(2, dispatch=True)
        self.reply().write_text("坏回执")
        result = self.watch()
        self.assertEqual((result["reason"], result["triggered"]), ("error", ["T-01"]))
        self.assertIn("other tasks", result["next"])
        # The broken receipt stays on report, but the good one is still delivered.
        self.assertEqual(self.watch([lambda _: None], selected=["T-02"])["reason"], "timeout")
        self.make(3, dispatch=True)
        self.reply("T-01").write_text("坏回执")
        self.reply("T-02")
        result = self.watch()
        self.assertEqual((result["reason"], result["triggered"]), ("receipt", ["T-02"]))
        self.assertIn("T-01", result["errors"])
        for kw in ({"selected": ["T-09"]}, {"timeout": float("nan")}):
            with self.assertRaises(ValueError):
                self.watch(**kw)

    def test_listener_filters_events_and_is_reaped(self):

        def event(kind, **payload):
            return json.dumps({"payload": {"event": {"type": kind, "payload": payload}}})

        exited = {"block_id": "block:m1", "name": "child_exited", "payload": {"exit_code": 3}}
        lines = [
            event("client_connected", client_id="client:x"),
            "not json",
            "[]",
            event("block_closed", block_id="block:other"),
            *[event("block_event", **exited)] * 5,
        ]
        script = f"import time\nprint({chr(10).join(lines)!r}, flush=True)\ntime.sleep(60)"
        self.rex.base = [sys.executable, "-c", script]
        events = live.Events(self.rex, ["block:m1"])
        try:
            self.assertTrue(events.live.wait(5))
            self.assertTrue(events.wait(5))
            self.assertEqual(events.exits, {"block:m1": "exit code 3"})
            self.assertFalse(events.wait(0.1))
            self.assertFalse(events.lost)
        finally:
            events.close()
        self.assertIsNotNone(events.process.returncode)
        self.assertFalse(events.reader.is_alive())


class Length(Phase3):
    def answer(self, ident, conclusion):
        path = self.reply(ident)
        section = "" if conclusion is None else f"\n\n## Conclusion\n{conclusion}"
        path.write_text(path.read_text().replace("\n\n关键证据", f"{section}\n\n## 关键证据\n" + "多" * 50))

    def test_words(self):
        for text, count in (
            ("推荐 B，约 300ms。", 5),
            ("fetcher.py:9-18", 2),
            ("- **429** `a_b`", 2),
            ("", 0),
            ("甲\n### 小标题\n乙", 5),
        ):
            with self.subTest(text=text):
                found = monitor.measure(f"done 好\n## 结论\n{text}\n## 其他\n很多字", 400)
                self.assertEqual(found, {"count": count, "limit": 400})

    def test_long_or_missing_conclusions_are_listed_but_do_not_block(self):
        self.plan["tasks"][0]["limit"] = 10
        self.make(count=3, dispatch=True)
        for ident, text in zip(self.ids, ("字" * 11, None, "字" * 10)):
            self.answer(ident, text)
        result = monitor.wait(self.root, 0)
        self.assertFalse(result["errors"])
        self.assertEqual(set(result["over_limit"]), {"T-01", "T-02"})
        self.assertIn("11 words, over the limit of 10", result["over_limit"]["T-01"])
        self.assertIn("no Conclusion", result["over_limit"]["T-02"])
        self.run_cli("mark", task="T-01", state="accepted", note="内容可用")
        self.assertEqual(set(monitor.wait(self.root, 0)["over_limit"]), {"T-02"})
        self.assertEqual(len([p for p in self.run_cli("report")["problems"] if "onclusion" in p]), 2)

    def test_tickets_that_never_asked_for_the_section_are_not_measured(self):
        self.make(dispatch=True)
        path = self.folder()[0] / "task.md"
        path.write_text(path.read_text().replace("## Conclusion\n", ""))
        self.edit(ticket=batch.read_file(path)[1])
        self.reply()
        self.assertNotIn("over_limit", monitor.wait(self.root, 0))
        self.assertNotIn("length", self.task())

    def test_a_replaced_round_is_not_shown_as_waiting_for_review(self):
        self.make(dispatch=True)
        self.answer("T-01", "字")
        monitor.wait(self.root, 0)
        self.run_cli("revise", task="T-01", instruction="补证据")
        self.assertIn("length", self.task()["history"][0])
        self.assertNotIn("length", self.task())
        self.run_cli("report")
        text = (self.root / "report.md").read_text()
        self.assertIn("Round 1  not judged, replaced by round 2", text)
        self.assertNotIn("waiting for the host", text)
        self.assertIn("T-01/r1  superseded by r2", (self.root / "index.md").read_text())


class Reports(Phase3):
    def test_partial_report_lists_gaps(self):
        self.make(3, dispatch=True)
        self.reply("T-01", "failed")
        monitor.wait(self.root, 0)
        self.run_cli("revise", task="T-01", instruction="补充反例")
        changed = self.reply("T-02")
        monitor.wait(self.root, 0)
        changed.write_text("done 被改过")
        result = self.run_cli("report")
        text = Path(result["report"]).read_text()
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["gaps"]), 3)
        self.assertTrue(any("T-02" in p for p in result["problems"]))
        for piece in ("failed 已核实", "补充反例", "T-01/r1/reply.md", "T-01/r2/task.md", "0/3 accepted"):
            self.assertIn(piece, text)

    def test_archive_needs_finished_work_and_keeps_everything(self):
        self.make(dispatch=True)
        with self.assertRaises(ValueError):
            self.run_cli("archive", note="提前归档")
        self.reply()
        with self.assertRaises(ValueError):
            self.run_cli("archive", note="还没复核")
        self.run_cli("mark", task="T-01", state="accepted", note="已复核")
        first = self.run_cli("archive", note="已交付")
        kept = self.files()
        second = self.run_cli("archive", note="换个说法")
        self.assertEqual(self.files(), kept)
        self.assertEqual((first["archived"], second["already"]), (second["archived"], True))
        self.assertEqual(recover.listing(self.project, None, False)["batches"], [])
        found = recover.listing(self.project, None, True)
        self.assertEqual(found["batches"][0]["archived"]["note"], "已交付")
        self.assertEqual(found["unfinished"], [])
        with self.assertRaises(ValueError):
            self.run_cli("mark", task="T-01", state="failed", note="归档后改结论")
        self.assertIn("已交付", Path(self.run_cli("report")["report"]).read_text())
        self.assertTrue(set(kept) <= set(self.files()))
        self.assertIn("block:m1", self.rex.rows)
        self.assertFalse(self.rex.commands)

    def test_command_line_exit_codes(self):
        """The real entry point, since hosts branch on exit codes."""
        script = Path(rex_team.__file__)
        env = {**os.environ, "HOME": str(self.project), "PYTHONDONTWRITEBYTECODE": "1"}

        def cli(*args):
            done = subprocess.run(
                [sys.executable, str(script), *args], env=env, capture_output=True, text=True, check=False
            )
            return done.returncode, json.loads(done.stdout or done.stderr)

        code, found = cli("list", "--project", str(self.project))
        self.assertEqual((code, found["next"]), (0, "No unfinished batch"))
        self.assertEqual(cli("resume", str(self.project / "B-none"))[0], 2)


if __name__ == "__main__":
    unittest.main()
