"""Fixed team, many tasks: planning, scheduling, reuse and cross review against a fake Rex."""

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "skills/rex-team/scripts")]
import access
import batch
import changes
import live
import monitor
import pool
import recover
import rex_team
import schedule
import terminal
import test_phase3 as base


def task(ident, **fields):
    return {"id": ident, "goal": f"完成 {ident}", "scope": "按声明范围", "acceptance": "有证据", **fields}


def six():
    """The worked example of the plan: contract, two halves, two cross reviews, integration."""
    return [
        task("T-01", writes=["api"], reads=[], eligible_members=["M01"]),
        task("T-02", depends_on=["T-01"], writes=["back"], reads=["api"], eligible_members=["M01"]),
        task("T-03", depends_on=["T-01"], writes=["front"], reads=["api"], eligible_members=["M02"]),
        task("T-04", review_of="T-02"),
        task("T-05", review_of="T-03"),
        task("T-06", depends_on=["T-02", "T-03"], writes=["tests"], reads=["back", "front"]),
    ]


class PoolCase(base.Phase3):
    def setUp(self):
        super().setUp()
        # Real CLIs are never started here, not even for their help text.
        self.private = patch.object(terminal, "private_flag", return_value="--no-daemon")
        self.private.start()
        self.addCleanup(self.private.stop)

    def plan_pool(self, tasks, members=2, **extra):
        self.plan.update(tasks=tasks, members=[{"agent": "codex", "role": "开发"}] * members, **extra)
        return pool.prepare(self.plan, self.project, "block:host")

    def make_pool(self, tasks, members=2, launch=True, **extra):
        data = self.plan_pool(tasks, members, **extra)
        data.update(host="block:host", session=self.rex.session, server=None, original_label="project")
        self.root = batch.create(data)
        for name in data["members"] if launch else []:
            self.run_cli("launch", task=name, arg=[], interactive=False)
        self.rex.commands.clear()

    def pane(self, name):
        return self.rex.members[self.data()["members"][name]["block"]]

    def go(self, apply=True, timeout=0, checked=()):
        """Schedule once. Members then look busy, as a real CLI does."""
        result = self.run_cli("schedule", apply=apply, timeout=timeout, checked=checked)
        for item in result["dispatched"]:
            self.work(item["member"])
        return result

    def work(self, name, busy=True):
        self.pane(name).update(screen="❯", records=[{"state": "working" if busy else "done"}])

    def pairs(self, result):
        return [(d["task"], d["member"]) for d in result["dispatched"]]

    def deliver(self, ident, state="done"):
        path = self.reply(ident, state)
        self.work(self.task(ident)["member"], busy=False)
        monitor.wait(self.root, 0)
        return path

    def mark(self, ident, state="accepted"):
        self.run_cli("mark", task=ident, state=state, note="已复核")

    def integrate(self, result, *affected, milestone=None):
        fields = {"result": result, "milestone": milestone, "note": "运行全部测试"}
        return self.run_cli("integrate", task=list(affected), **fields)

    def write(self, name, text):
        path = self.project / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)

    def lose(self, name):
        del self.rex.rows[self.data()["members"][name]["block"]]

    def hand_over(self, ident, to=None, alive=False, stopped=False):
        with patch.object(terminal.os, "kill", side_effect=None if alive else ProcessLookupError):
            return self.run_cli("handover", task=ident, note="终端崩溃", to=to, stopped=stopped)

    def sends(self):
        return [c for c in self.rex.commands if c[0] == "send"]


class Planning(PoolCase):
    def refuse(self, tasks, text, **extra):
        with self.assertRaisesRegex(ValueError, text):
            self.plan_pool(tasks, **extra)

    def test_bad_graphs_are_refused_before_launch(self):
        self.refuse([task("T-01"), task("T-01")], "duplicate")
        self.refuse([task("T-01", depends_on=["T-09"])], "do not exist")
        self.refuse([task("T-01", depends_on=["T-01"])], "itself")
        self.refuse([task("T-01", depends_on=["T-02"]), task("T-02", depends_on=["T-01"])], "loop")
        # Reviewing needs the delivery, accepting needs the review, so neither may wait for acceptance.
        self.refuse([task("T-01"), task("T-02", review_of="T-01", depends_on=["T-01"])], "loop")
        loop = [task("T-01"), task("T-02", depends_on=["T-01"])]
        self.refuse([*loop, task("T-03", review_of="T-01", depends_on=["T-02"])], "loop")
        self.refuse([task("T-01", eligible_members=["M09"])], "unknown members")
        self.refuse([task("T-01"), task("T-02", review_of="T-01")], "nobody but the author", members=1)
        alone = {"eligible_members": ["M01"]}
        self.refuse([task("T-01", **alone), task("T-02", review_of="T-01", **alone)], "nobody but the author")
        self.refuse([task("T-01"), task("T-02", review_of="T-01", writes=["x"])], "read only")
        self.refuse([task("T-01")], "positive integer", max_parallel=0)
        self.refuse([task("T-01", agent="claude")], "members")
        for path in ("../other", "/etc", "src/*.py"):
            self.refuse([task("T-01", writes=[path])], "reads and writes", max_parallel=1)
        self.refuse([task("T-01")], "round table", mode="discussion")

    def test_pool_fields_need_members_and_plain_plans_are_unchanged(self):
        with self.assertRaisesRegex(ValueError, "members"):
            pool.prepare(
                {**self.plan, "tasks": [{**self.plan["tasks"][0], "depends_on": []}]}, self.project, "h"
            )
        self.assertEqual(
            pool.prepare(self.plan, self.project, "h"), batch.prepare(self.plan, self.project, "h")
        )

    def test_example_plan_has_no_accidental_serial_pairs(self):
        data = self.plan_pool(six())
        self.assertEqual(pool.serial_pairs(data), [])
        self.assertEqual(data["tasks"]["T-04"]["reads"], data["tasks"]["T-02"]["writes"])

    def test_overlap_rules(self):
        def clash(a, b, **extra):
            return bool(pool.serial_pairs(self.plan_pool([task("T-01", **a), task("T-02", **b)], **extra)))

        only = {"reads": []}
        self.assertTrue(clash({"writes": ["src"], **only}, {"writes": ["src/a.py"], **only}))
        self.assertFalse(clash({"writes": ["src"], **only}, {"writes": ["src2"], **only}))
        self.assertTrue(clash({"writes": ["Src"], **only}, {"writes": ["src"], **only}))
        self.assertTrue(clash({"writes": ["src"], **only}, {"writes": ["docs"], "reads": ["src/a"]}))
        self.assertFalse(clash({"writes": [], "reads": ["src"]}, {"writes": [], "reads": ["src"]}))
        self.assertTrue(clash({}, {"writes": ["docs"], **only}))
        (self.project / "real").mkdir()
        (self.project / "alias").symlink_to(self.project / "real")
        self.assertTrue(clash({"writes": ["alias"], **only}, {"writes": ["real"], **only}))
        # Separate worktrees never touch each other's files.
        for name in ("one", "two"):
            (self.project / name).mkdir()
        self.plan["members"] = members = [{"agent": "codex", "role": n, "project": n} for n in ("one", "two")]
        tasks = [
            task(f"T-0{i}", project=n, writes=["src"], reads=[]) for i, n in enumerate(("one", "two"), 1)
        ]
        data = pool.prepare({**self.plan, "members": members, "tasks": tasks}, self.project, "h")
        self.assertEqual(pool.serial_pairs(data), [])
        self.assertEqual(data["tasks"]["T-02"]["eligible_members"], ["M02"])


class Scheduling(PoolCase):
    def test_two_members_finish_six_tasks(self):
        self.make_pool(six())
        preview = self.go(apply=False)
        self.assertEqual(preview["ready"], [{"task": "T-01", "member": "M01"}])
        self.assertIn("--apply", preview["next"])
        self.assertFalse(self.rex.commands)
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        self.assertEqual(self.pairs(self.go()), [])
        self.deliver("T-01")
        waiting = self.go()["waiting"]
        self.assertIn("waiting for T-01 to be accepted", waiting["T-02"][0]["message"])
        self.mark("T-01")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M01"), ("T-03", "M02")])
        # The back end is ready first, but its only possible reviewer is still writing.
        self.deliver("T-02")
        result = self.go()
        self.assertEqual(self.pairs(result), [])
        self.assertIn("M02 working on T-03", result["waiting"]["T-04"][0]["message"])
        self.deliver("T-03")
        self.assertEqual(self.pairs(self.go()), [("T-04", "M02"), ("T-05", "M01")])
        with self.assertRaisesRegex(ValueError, "T-04"):
            self.mark("T-02")
        for ident in ("T-04", "T-05"):
            self.deliver(ident)
            self.mark(ident)
        self.assertEqual(self.pairs(self.go()), [])
        self.mark("T-02")
        self.assertIn("T-03", self.go()["waiting"]["T-06"][0]["message"])
        self.mark("T-03")
        self.assertEqual(self.go()["dispatched"][0]["task"], "T-06")
        self.deliver("T-06")
        self.mark("T-06")
        result = self.go()
        self.assertIn("integration check", result["next"])
        self.assertFalse(self.run_cli("report")["complete"])
        self.integrate("passed")
        self.assertIn("archive", self.go()["next"])
        self.assertEqual((result["progress"]["accepted"], len(self.sends())), (6, 6))
        report = self.run_cli("report")
        self.assertTrue(report["complete"])
        self.assertIn("Version reviewed  T-02/r1", Path(report["report"]).read_text())
        for name in ("M01", "M02"):
            self.work(name, busy=False)
            self.run_cli("close", task=name, checked=None)
        self.assertEqual(set(self.rex.rows), {"block:host"})
        self.run_cli("archive", note="完成")

    def test_rejected_work_goes_back_to_its_author_and_is_reviewed_again(self):
        self.make_pool(six())
        self.go()
        self.deliver("T-01")
        self.mark("T-01")
        self.go()
        self.deliver("T-02")
        self.deliver("T-03")
        self.go()
        self.deliver("T-04")
        self.mark("T-04")
        self.mark("T-02", "failed")
        self.run_cli("revise", task="T-02", instruction="修复 T-04 列出的问题")
        # Its author is still reviewing the front end.
        result = self.go()
        self.assertEqual(self.pairs(result), [])
        self.assertIn("M01 working on T-05", str(result["waiting"]["T-02"]))
        self.deliver("T-05")
        self.mark("T-05")
        self.mark("T-03")  # The rejected half doesn't hold up the other one.
        self.assertEqual(self.pairs(self.go()), [("T-02", "M01")])
        self.assertEqual(self.task("T-02")["round"], 2)
        with self.assertRaises(ValueError):
            self.run_cli("revise", task="T-05", instruction="没有新版本可审")
        self.deliver("T-02")
        with self.assertRaisesRegex(ValueError, "finish the review"):
            self.mark("T-02")
        self.assertIn("T-04", self.go()["next"])
        self.run_cli("revise", task="T-04", instruction="复验 T-02/r2")
        self.assertEqual(self.pairs(self.go()), [("T-04", "M02")])
        self.assertEqual(self.task("T-04")["reviewed"]["round"], 2)
        self.assertEqual(self.task("T-04")["history"][0]["reviewed"]["round"], 1)
        self.deliver("T-04")
        self.mark("T-04")
        self.mark("T-02")
        self.assertEqual(self.go()["dispatched"][0]["task"], "T-06")
        report = Path(self.run_cli("report")["report"]).read_text()
        for piece in ("T-02/r1", "T-02/r2", "Round 2  M01"):
            self.assertIn(piece, report)

    def test_failure_only_holds_up_its_own_dependants(self):
        apart = [task(f"T-0{i}", writes=[f"p{i}"], reads=[]) for i in (1, 2, 3)]
        self.make_pool([*apart, task("T-04", depends_on=["T-01"], writes=["p4"], reads=[])])
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01"), ("T-02", "M02")])
        self.deliver("T-01", "failed")
        self.assertEqual(self.pairs(self.go()), [("T-03", "M01")])
        self.deliver("T-02")
        self.assertEqual(list(self.go()["waiting"]), ["T-04"])
        self.mark("T-01", "dropped")
        self.assertIn("dropped", str(self.go()["waiting"]["T-04"]))

    def test_unsettled_writes_stay_reserved(self):
        same = {"writes": ["src"], "reads": []}
        self.make_pool([task("T-01", **same), task("T-02", **same)])
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        self.deliver("T-01")
        self.assertIn("both write", str(self.go()["waiting"]["T-02"]))
        self.mark("T-01")
        self.assertEqual(self.go()["dispatched"][0]["task"], "T-02")

    def test_parallel_limit(self):
        apart = [task(f"T-0{i}", writes=[f"p{i}"], reads=[]) for i in (1, 2, 3)]
        self.make_pool(apart, members=3, max_parallel=2)
        result = self.go()
        self.assertEqual(len(result["dispatched"]), 2)
        self.assertEqual(result["waiting"]["T-03"][0]["code"], "parallel")

    def test_members_that_cannot_take_work(self):
        apart = [task(f"T-0{i}", writes=[f"p{i}"], reads=[]) for i in (1, 2)]
        self.make_pool(apart, launch=False)
        self.assertIn("not started yet", str(self.go()["waiting"]["T-01"]))
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        self.pane("M01")["screen"] = "❯ 用户正在输入"
        self.assertEqual(self.pairs(self.go()), [])
        self.pane("M01")["screen"] = "❯"
        self.rex.down = True
        self.assertIn("unreachable", str(self.go()["waiting"]["T-01"]))
        self.rex.down = False
        self.assertFalse(self.sends())
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])

    def test_dialog_after_a_false_start_is_seen_by_probe(self):
        self.make_pool([task("T-01")], members=1)
        screens = iter(["❯", "❯"])
        original = self.rex.screen

        def screen(block):
            text = next(screens, None)
            if text is None:
                self.pane("M01").update(
                    screen=base.base.SCREENS["codex"]["trust"], records=[{"state": "blocked"}]
                )
            return original(block)

        with patch.object(self.rex, "screen", side_effect=screen), patch.object(rex_team.time, "sleep"):
            result = self.run_cli("probe", task="M01", timeout=0, no_trust=True, show=False)
        self.assertEqual(result["state"], "blocked")
        self.assertIn("probe", self.go()["next"])
        self.assertFalse(self.rex.commands)
        self.work("M01", busy=False)
        self.assertEqual(
            self.run_cli("probe", task="M01", timeout=0, no_trust=True, show=False)["state"], "ready"
        )

    def test_waits_briefly_for_a_member_to_settle(self):
        self.make_pool([task("T-01")], members=1)
        self.work("M01")
        self.assertIn("finishing up", self.go()["next"])
        with patch.object(schedule.time, "sleep", side_effect=lambda _: self.work("M01", busy=False)):
            self.assertEqual(self.pairs(self.go(timeout=5)), [("T-01", "M01")])


class Delivery(PoolCase):
    def apart(self, count=2, **kw):
        self.make_pool([task(f"T-0{i}", writes=[f"p{i}"], reads=[]) for i in range(1, count + 1)], **kw)

    def test_racing_schedulers_send_each_round_once(self):
        self.apart(4)
        failures = []

        def run():
            try:
                schedule.schedule(self.root, True)
            except Exception as exc:
                failures.append(exc)

        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(failures, [])
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual({c[4] for c in self.sends()}, {"block:m1", "block:m2"})

    def test_interrupted_between_assignment_and_delivery(self):
        self.apart(1)
        with (
            patch.object(schedule, "dispatch", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.go()
        self.assertEqual((self.task()["state"], self.task()["member"]), ("prepared", "M01"))
        self.assertFalse(self.rex.commands)
        self.assertEqual(self.plan_for()["action"], "schedule")
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        self.assertEqual(self.pairs(self.go()), [])
        self.assertEqual(len(self.sends()), 1)

    def test_interrupted_while_sending_is_never_sent_again(self):
        self.apart(1)
        with patch.object(self.rex, "run", side_effect=RuntimeError("断开")):
            self.assertIn("T-01", self.go()["errors"])
        self.assertEqual(self.task()["state"], "sending")
        for _ in range(2):
            self.assertEqual(self.pairs(self.go()), [])
        self.assertFalse(self.sends())
        self.assertEqual(recover.resume(self.root)["tasks"]["T-01"]["action"], "inspect")

    def test_unsent_ticket_moves_when_its_member_is_gone(self):
        self.apart(1)
        with patch.object(schedule, "dispatch", side_effect=RuntimeError("稍后")):
            self.go()
        del self.rex.rows["block:m1"]
        plan = recover.resume(self.root)["members"]
        self.assertEqual((plan["M01"]["action"], plan["M02"]["action"]), ("schedule", "keep"))
        result = self.go()
        self.assertEqual((result["released"], self.pairs(result)), (["T-01"], [("T-01", "M02")]))
        self.assertIn("block:m2", (self.folder()[0] / "task.md").read_text())
        self.assertEqual(recover.resume(self.root)["members"]["M01"]["action"], "reset")
        old = (batch.now() - timedelta(minutes=2)).isoformat()
        with batch.locked(self.root) as (root, data):
            data["members"]["M01"]["times"]["launching"] = old
            batch.save(root, data)
        self.run_cli("adopt", task="M01", missing=True, host=None)
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        self.assertEqual(self.data()["members"]["M01"]["block"], "block:m3")

    def test_lost_member_with_a_sent_ticket_is_frozen(self):
        same = {"writes": ["src"], "reads": []}
        self.make_pool([task("T-01", **same), task("T-02", **same)])
        self.go()
        del self.rex.rows["block:m1"]
        self.assertEqual(self.pairs(self.go()), [])
        plan = recover.resume(self.root)
        self.assertEqual(plan["members"]["M01"]["action"], "inspect")
        with self.assertRaisesRegex(ValueError, "undelivered"):
            self.run_cli("adopt", task="M01", missing=True, host=None)
        self.reply("T-01")
        monitor.wait(self.root, 0)
        self.assertEqual(self.task()["state"], "review")

    def test_upstream_is_checked_again_before_typing(self):
        self.make_pool(six())
        self.go()
        path = self.deliver("T-01")
        self.mark("T-01")
        with patch.object(schedule, "dispatch", side_effect=RuntimeError("稍后")):
            self.go()
        self.assertEqual(self.task("T-02")["state"], "prepared")
        path.write_text(path.read_text() + "改动")
        self.rex.commands.clear()
        result = self.go()
        self.assertIn("T-01", result["errors"])
        self.assertFalse(self.sends())
        self.assertEqual(self.task("T-02")["state"], "planned")

    def test_tickets_live_in_the_member_folder_and_name_their_inputs(self):
        self.make_pool(six(), launch=False)
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        args = self.rex.commands[-1]
        self.assertEqual(args[args.index("--add-dir") + 1], str(self.root / "members/M01"))
        self.run_cli("launch", task="M02", arg=[], interactive=False)
        self.go()
        self.deliver("T-01")
        self.mark("T-01")
        self.go()
        self.assertEqual(self.folder("T-02")[0], self.root / "members/M01/T-02/r1")
        text = (self.folder("T-02")[0] / "task.md").read_text()
        for piece in ("Declared writes: back", "members/M01/T-01/r1/reply.md", "T-02/r1"):
            self.assertIn(piece, text)
        self.deliver("T-02")
        self.deliver("T-03")
        self.go()
        text = (self.folder("T-04")[0] / "task.md").read_text()
        for piece in ("Review T-02/r1, done by M01", "Declared writes: none", "Declared inputs: back"):
            self.assertIn(piece, text)

    def test_commands_that_would_bypass_the_pool(self):
        self.apart(2)
        for command, kw in (
            ("launch", {"task": "T-01", "arg": [], "interactive": False}),
            ("dispatch", {"task": "T-01", "checked": None}),
            ("adopt", {"task": "T-01", "missing": True, "host": None}),
            ("mark", {"task": "M01", "state": "accepted", "note": "x"}),
        ):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.run_cli(command, **kw)
        self.go()
        self.deliver("T-01")
        with self.assertRaisesRegex(ValueError, "to accept|not accepted"):
            self.run_cli("close", task="M01", checked=None)
        self.plan["tasks"] = [{"agent": "codex", "role": "开发", **task("T-01")}]
        self.make()
        with self.assertRaisesRegex(ValueError, "fixed task"):
            self.run_cli("schedule", apply=False, timeout=0, checked=None)

    def test_unreadable_box_needs_the_host_to_vouch_for_that_screen(self):
        self.apart(2)
        for name in ("M01", "M02"):
            self.pane(name).update(screen="▸ 新版提示", records=[{"state": "idle"}])
        result = self.go()
        self.assertEqual(result["dispatched"], [])
        self.assertIn("--checked", result["next"])
        with self.assertRaisesRegex(ValueError, "--apply"):
            self.go(apply=False, checked=["M01=x"])
        for wrong in ("M01", "M01=", "M09=x"):
            with self.assertRaisesRegex(ValueError, "member=fingerprint"):
                self.go(checked=[wrong])
        self.assertEqual(self.go(checked=["M01=stale"])["dispatched"], [])
        with batch.locked(self.root) as (root, data):
            seen = terminal.probe(self.rex, root, data, "M01", True, True)["fingerprint"]
        self.assertEqual([d["member"] for d in self.go(checked=[f"M01={seen}"])["dispatched"]], ["M01"])
        self.assertEqual(len(self.sends()), 1)
        # Never for a member that says it is working, whatever the host claims to have seen.
        self.pane("M02")["records"] = [{"state": "working"}]
        with batch.locked(self.root) as (root, data):
            seen = terminal.probe(self.rex, root, data, "M02", True, True)["fingerprint"]
        self.assertEqual(self.go(checked=[f"M02={seen}"])["dispatched"], [])

    def test_trust_dialog_is_accepted_only_before_the_first_ticket(self):
        self.apart(1, members=1)
        self.pane("M01").update(screen=base.base.SCREENS["codex"]["trust"], records=[{"state": "blocked"}])
        probe = {"rex": self.rex, "root": self.root, "trust": True, "show": False}
        terminal.probe(data=self.data(), ident="M01", **probe)
        self.assertEqual([c[-1] for c in self.rex.commands], ["enter"])
        self.work("M01", busy=False)
        self.go()
        self.rex.commands.clear()
        self.pane("M01").update(screen=base.base.SCREENS["codex"]["trust"], records=[{"state": "blocked"}])
        for ident in ("M01", "T-01"):
            terminal.probe(data=self.data(), ident=ident, **probe)
        self.assertFalse(self.rex.commands)


class Following(PoolCase):
    def test_live_status_and_watch_understand_the_pool(self):
        self.make_pool(six())
        self.go()
        self.deliver("T-01")
        self.mark("T-01")
        self.go()
        self.deliver("T-02")
        result = live.status(self.root)
        self.assertEqual(result["tasks"]["T-02"]["terminal"], "released")
        self.assertEqual(result["members"]["M02"]["task"], "T-03")
        self.assertEqual(result["members"]["M01"]["delivered"], ["T-01", "T-02"])
        self.assertIn("T-06", result["waiting"])
        # T-02 can't be settled until its review, so it must not wake the host over and over.
        with patch.object(live, "Events", base.FakeEvents), patch.object(live.time, "sleep"):
            self.assertEqual(live.watch(self.root, 0.2)["reason"], "timeout")
            self.reply("T-03")
            result = live.watch(self.root, 0.2)
            self.assertEqual((result["reason"], result["triggered"]), ("receipt", ["T-03"]))
            self.assertIn("schedule", result["next"])

    def test_panes_are_named_after_what_members_do(self):
        def titles(*members):
            self.plan.update(tasks=[task("T-01")], members=list(members))
            data = pool.prepare(self.plan, self.project, "block:host")
            return [terminal.pane_title(data, m) for m in data["members"]]

        back, review = {"agent": "codex", "role": "账单实现"}, {"agent": "claude", "role": "安全审查"}
        self.assertEqual(titles(back, review), ["账单实现", "安全审查"])
        self.assertEqual(titles(back, back), ["账单实现 1", "账单实现 2"])
        other = {**back, "agent": "claude"}
        self.assertEqual(titles(back, other), ["账单实现 1", "账单实现 2"])
        for bad in ({"agent": "codex"}, {**back, "role": "长" * 25}, {**back, "role": "两\n行"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                titles(bad)
        with self.assertRaisesRegex(ValueError, "members"):
            self.plan_pool([{**task("T-01"), "role": "开发"}])

    def test_resume_covers_members_and_changes_nothing(self):
        self.make_pool(six(), launch=False)
        with patch.object(terminal, "bind", side_effect=OSError("中断")), self.assertRaises(OSError):
            self.run_cli("launch", task="M01", arg=[], interactive=False)
        self.rex.commands.clear()
        self.assertEqual(self.plan_for()["action"], "schedule")
        plan = recover.resume(self.root)["members"]
        self.assertEqual((plan["M01"]["action"], plan["M02"]["action"]), ("adopt", "launch"))
        self.run_cli("adopt", task="M01", missing=False, host=None)
        self.assertEqual(recover.resume(self.root)["members"]["M01"]["action"], "keep")
        self.assertEqual(recover.listing(self.project, None, False)["unfinished"], [self.root.name])


class Handover(PoolCase):
    def start(self, **extra):
        self.make_pool(
            [
                task("T-01", writes=["src"], reads=[], **extra),
                task("T-02", writes=["src/sub"], reads=[]),
                task("T-03", review_of="T-01"),
            ],
            members=3,
        )
        self.go()

    def test_replacement_gets_a_new_round_and_the_old_one_stays(self):
        self.start()
        self.write("src/half.py", "写了一半")
        self.note("ack.json")
        old = self.folder()[0]
        with self.assertRaisesRegex(ValueError, "still exists"):
            self.hand_over("T-01")
        self.lose("M01")
        with self.assertRaisesRegex(ValueError, "still running"):
            self.hand_over("T-01", alive=True)
        self.rex.commands.clear()
        self.assertEqual(self.plan_for()["action"], "handover")
        self.assertEqual(self.pairs(self.go()), [])
        result = self.hand_over("T-01", to="M02")
        self.assertEqual((result["from"], result["round"]), ("M01", 2))
        # The half-written files stay reserved for the replacement.
        self.assertIn("T-01", str(self.go(apply=False)["waiting"]["T-02"]))
        self.assertEqual(self.pairs(self.go()), [("T-01", "M02")])
        text = (self.folder()[0] / "task.md").read_text()
        for piece in ("done by M01, who left midway", "added src/half.py", str(old), "T-01/r2"):
            self.assertIn(piece, text)
        # A receipt from the dead member's round is reported but delivers nothing.
        (old / "reply.md").write_text("done 迟到\nKEY x\nBLOCK y\n\n证据")
        result = monitor.wait(self.root, 0)
        self.assertIn("stays with its own round", str(result["ignored"]["T-01"]))
        self.assertEqual(result["tasks"]["T-01"]["state"], "sent")
        self.write("src/half.py", "写完")
        self.deliver("T-01")
        # Both of them wrote this version, so only the third member may review it.
        self.assertIn(("T-03", "M03"), self.pairs(self.go()))
        report = self.run_cli("report")
        self.assertTrue(any("handed over midway" in p for p in report["problems"]))
        self.assertIn("Round 1  M01  handed over", Path(report["report"]).read_text())

    def test_member_that_may_live_on_in_the_background_needs_the_user(self):
        with patch.object(terminal, "private_flag", return_value=None):
            self.start()
        with self.assertRaisesRegex(ValueError, "still exists"):
            self.hand_over("T-01", stopped=True)
        self.lose("M01")
        with self.assertRaisesRegex(ValueError, "background"):
            self.hand_over("T-01")
        self.assertEqual(self.task()["state"], "sent")
        self.assertEqual(self.hand_over("T-01", stopped=True)["round"], 2)

    def test_private_flag_is_used_only_when_supported(self):
        self.private.stop()
        self.addCleanup(self.private.start)

        def flag(agent, args=(), text="  --no-daemon  x\n  --standalone  y", remote=None):
            done = subprocess.CompletedProcess([], 0, text, "")
            with patch.object(terminal.subprocess, "run", return_value=done):
                return terminal.private_flag(agent, list(args), remote)

        self.assertEqual(flag("codex"), "--no-daemon")
        self.assertEqual(flag("opencode"), "--standalone")
        self.assertIsNone(flag("codex", text="  --no-daemonize"))
        self.assertIsNone(flag("codex", args=["--remote=ws://x"]))
        self.assertIsNone(flag("opencode", remote="other"))
        self.assertIsNone(flag("claude"))
        self.assertEqual(flag("codex", args=["--no-daemon"], text=""), "--no-daemon")

    def test_access_ends_at_the_project_folder(self):
        (self.project / "inside").mkdir()
        with tempfile.TemporaryDirectory() as other:
            places = {"M01": ".", "M02": "inside", "M03": other}
            self.plan.update(access="full", max_parallel=3)
            self.plan["members"] = [{"agent": "codex", "role": m, "project": p} for m, p in places.items()]
            self.plan["tasks"] = [task("T-01")]
            data = pool.prepare(self.plan, self.project, "block:host")
            levels = [access.granted(data, m) for m in data["members"].values()]
        self.assertEqual(levels, ["full", "full", "ask"])

    def test_pool_member_without_any_task_can_be_closed_unprobed(self):
        self.make_pool([task("T-01", eligible_members=["M01"])])
        self.assertNotIn("pid", self.data()["members"]["M02"])
        self.run_cli("close", task="M02", checked=None)
        self.assertTrue(self.data()["members"]["M02"]["closed"])
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        with self.assertRaisesRegex(ValueError, "still has tasks"):
            self.run_cli("close", task="M01", checked=None)

    def test_launch_follows_the_access_of_the_batch(self):
        self.make_pool([task("T-01")], launch=False, access="full")
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        args = self.rex.commands[0]
        self.assertEqual(args[args.index("--") + 1 :][:2], ("codex", "--yolo"))
        self.rex.commands.clear()
        self.run_cli("launch", task="M02", arg=["--sandbox", "workspace-write"], interactive=False)
        self.assertNotIn("--yolo", self.rex.commands[0])
        self.assertEqual(self.rex.commands[0][-2:], ("--sandbox", "workspace-write"))

    def test_launch_refuses_to_go_beyond_the_choice_and_can_be_repeated(self):
        self.make_pool([task("T-01")], launch=False, access="ask")
        self.assertIn("- access  ask", (self.root / "index.md").read_text())
        with self.assertRaisesRegex(ValueError, "did not choose full access"):
            self.run_cli("launch", task="M01", arg=["--yolo"], interactive=False)
        self.assertEqual((self.rex.commands, self.data()["members"]["M01"]["state"]), ([], "planned"))
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        self.assertNotIn("--yolo", self.rex.commands[0])

    def test_ticket_allows_sub_agents_but_no_other_cli(self):
        self.make_pool([task("T-01")])
        self.go()
        ticket = (self.root / "members/M01/T-01/r1/task.md").read_text()
        self.assertIn("You may start sub-agents with the built-in feature of your own CLI", ticket)
        self.assertIn("All of them must have finished before you publish the reply", ticket)
        self.assertIn("Do not start other CLIs", ticket)

    def test_only_agreed_candidates_and_only_unfinished_work(self):
        self.start(eligible_members=["M01"])
        self.lose("M01")
        with self.assertRaisesRegex(ValueError, "eligible"):
            self.hand_over("T-01", to="M02")
        result = self.hand_over("T-01")
        self.assertEqual(result["candidates"], [])
        self.assertIn("ask the user to decide", result["next"])
        self.assertEqual(self.pairs(self.go()), [])
        # The lost member can come back as a new pane, because nothing is in flight any more.
        with batch.locked(self.root) as (root, data):
            data["members"]["M01"]["times"]["launching"] = "2026-01-01T00:00:00+00:00"
            batch.save(root, data)
        self.run_cli("adopt", task="M01", missing=True, host=None)
        self.run_cli("launch", task="M01", arg=[], interactive=False)
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        self.deliver("T-01")
        with self.assertRaisesRegex(ValueError, "not delivered|still exists"):
            self.hand_over("T-01")

    def test_shared_tab_outlives_its_first_member(self):
        self.make_pool([task("T-01")], members=3, layout="shared", launch=False)

        def launch(name):
            self.rex.commands.clear()
            self.run_cli("launch", task=name, arg=[], interactive=False)
            return self.rex.commands[0]

        with self.assertRaisesRegex(ValueError, "first member"):
            launch("M02")
        self.assertEqual(launch("M01")[0], "run")
        self.assertIn("block:m1", launch("M02"))
        self.lose("M01")
        self.assertIn("block:m2", launch("M03"))
        self.lose("M02")
        self.lose("M03")
        with batch.locked(self.root) as (root, data):
            data["members"]["M02"]["times"]["launching"] = "2026-01-01T00:00:00+00:00"
            batch.save(root, data)
        self.run_cli("adopt", task="M02", missing=True, host=None)
        self.assertEqual(launch("M02")[0], "run")

    def test_receipt_found_at_the_last_moment_wins(self):
        self.start()
        self.reply("T-01")
        self.lose("M01")
        with self.assertRaises(ValueError):
            self.hand_over("T-01")
        self.assertEqual((self.task()["state"], self.task()["round"]), ("review", 1))

    def test_rework_can_move_when_its_author_is_gone(self):
        self.start()
        self.deliver("T-01")
        self.mark("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="修复边界")
        self.lose("M01")
        self.assertIn("M01", str(self.go()["waiting"]["T-01"]))
        self.assertEqual(self.hand_over("T-01")["round"], 2)
        self.assertEqual(self.go()["dispatched"][0], {"task": "T-01", "member": "M02", "round": 2})
        self.assertIn("修复边界", (self.folder()[0] / "task.md").read_text())

    def reviewer_takes_over(self, **review):
        """M02 reviews T-01, then finishes the rework after its author is gone."""
        self.make_pool(
            [task("T-01", writes=["src"], reads=[]), task("T-02", review_of="T-01", **review)], members=3
        )
        self.go()
        self.deliver("T-01")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M02")])
        self.deliver("T-02")
        self.mark("T-02")
        self.mark("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="修复边界")
        self.lose("M01")

    def test_reviewer_who_took_over_the_rework_never_reviews_it(self):
        self.reviewer_takes_over()
        self.hand_over("T-01", to="M02")
        self.assertEqual(self.pairs(self.go()), [("T-01", "M02")])
        self.deliver("T-01")
        self.run_cli("revise", task="T-02", instruction="复验")
        # The usual reviewer is free, but wrote this version.
        self.work("M03")
        result = self.go()
        self.assertEqual(self.pairs(result), [])
        self.assertIn("M03", str(result["waiting"]["T-02"]))
        self.assertNotIn("M02", str(result["waiting"]["T-02"]))
        self.work("M03", busy=False)
        self.assertEqual(self.pairs(self.go()), [("T-02", "M03")])
        self.deliver("T-02")
        self.mark("T-02")
        self.mark("T-01")

    def test_only_reviewer_cannot_take_over_the_rework(self):
        self.reviewer_takes_over(eligible_members=["M02"])
        with self.assertRaisesRegex(ValueError, "eligible"):
            self.hand_over("T-01", to="M02")
        self.hand_over("T-01")
        self.assertEqual(self.pairs(self.go()), [("T-01", "M03")])
        self.deliver("T-01")
        self.run_cli("revise", task="T-02", instruction="复验")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M02")])


class Changes(PoolCase):
    def repo(self):
        (self.project / ".gitignore").write_text("state\nignored\n")
        for name in ("src/kept.py", "src/gone.py", "docs/a.md", "src/dirty.py"):
            self.write(name, "旧")
        run = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(self.project)]
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
            subprocess.run([*run, *args], check=True, capture_output=True)
        self.write("src/dirty.py", "投递前就有的改动")
        return run

    def record(self, ident="T-01"):
        return changes.load(self.root, ident, self.task(ident))

    def names(self, group):
        return {os.path.relpath(p, self.project): k for p, k in group.items()}

    def check(self, run=None):
        self.make_pool([task("T-01", writes=["src"], reads=[]), task("T-02", writes=["web"], reads=[])])
        self.go()
        self.write("src/new\nname.py", "新")
        self.write("src/kept.py", "改")
        (self.project / "src/gone.py").unlink()
        self.write("src/__pycache__/x.pyc", "噪音")
        self.write("docs/a.md", "越界")
        self.write("web/other.js", "另一名成员")
        if run:
            subprocess.run([*run, "add", "src/kept.py"], check=True)
            subprocess.run([*run, "commit", "-qm", "y"], check=True, capture_output=True)
        self.deliver("T-01")
        found = self.record()
        expected = {"src/new\nname.py": "added", "src/kept.py": "modified", "src/gone.py": "deleted"}
        self.assertEqual(self.names(found["changed"]), expected)
        self.assertEqual(self.names(found["outside"]), {"docs/a.md": "modified"})
        self.assertEqual(self.names(found["other_members"]), {"web/other.js": "added"})
        result = monitor.wait(self.root, 0)
        self.assertEqual(result["outside_scope"], {"T-01": ["docs/a.md"]})
        self.assertEqual(result["other_scope"], {"T-01": {"T-02": ["web/other.js"]}})
        text = Path(self.run_cli("report")["report"]).read_text()
        self.assertIn("added src/new?name.py", text)
        self.assertIn("In the scope of T-02, author unknown  web/other.js", text)
        # Usually the other member's own work, so it is not listed as a problem.
        self.assertNotIn("web/other.js", text.split("## Problems")[1].split("\n## ")[0])

    def test_git_project_including_a_commit_by_the_member(self):
        self.check(self.repo())

    def moves(self, project, run, act):
        before = changes.fingerprint(str(project))
        act()
        if run:
            subprocess.run([*run, "add", "-A"], check=True, capture_output=True)
            subprocess.run([*run, "commit", "-qm", "y"], check=True, capture_output=True)
        found = changes.compare(before, changes.fingerprint(str(project)), str(project))
        return {os.path.relpath(p, project): k for p, k in found.items()}

    def test_committed_files_keep_their_kind(self):
        run = self.repo()

        def act():
            (self.project / "src/gone.py").rename(self.project / "src/新 名.py")
            self.write("src/new file.py", "新")
            self.write("src/kept.py", "改")

        self.assertEqual(
            self.moves(self.project, run, act),
            {
                "src/gone.py": "deleted",
                "src/新 名.py": "added",
                "src/new file.py": "added",
                "src/kept.py": "modified",
            },
        )

    def test_first_commit_of_a_repository_is_seen(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        run = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(self.project)]
        self.write("sub/draft.txt", "投递前就有")
        self.write("other/a.txt", "子目录之外")
        # Also from a project below the top of the repository.
        found = self.moves(self.project / "sub", run, lambda: self.write("sub/first.txt", "新"))
        self.assertEqual(found, {"first.txt": "added"})

    def test_added_then_deleted_is_not_a_change(self):
        run = self.repo()
        before = changes.fingerprint(str(self.project))
        self.write("src/brief.py", "临时")
        subprocess.run([*run, "add", "src/brief.py"], check=True)
        (self.project / "src/brief.py").unlink()
        after = changes.fingerprint(str(self.project))
        self.assertEqual(changes.compare(before, after, str(self.project)), {})

    def test_links_to_folders_count_in_a_plain_folder(self):
        folder = self.outside().parent
        (folder / "real").mkdir()
        (folder / "real/x").write_text("x")
        link = folder / "目录 链接"
        self.assertEqual(self.moves(folder, None, lambda: link.symlink_to("real")), {link.name: "added"})

        def retarget():
            link.unlink()
            link.symlink_to("elsewhere")

        self.assertEqual(self.moves(folder, None, retarget), {link.name: "modified"})
        self.assertEqual(self.moves(folder, None, link.unlink), {link.name: "deleted"})

    def test_plain_folder(self):
        for name in ("src/kept.py", "src/gone.py", "docs/a.md", "src/dirty.py"):
            self.write(name, "旧")
        with patch.object(batch, "BASE", self.outside()):
            self.check()

    def outside(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name).resolve() / "state"

    def test_unreadable_project_never_blocks_delivery(self):
        self.make_pool([task("T-01")])
        with patch.object(changes, "fingerprint", side_effect=ValueError("太大")):
            self.assertEqual(len(self.go()["dispatched"]), 1)
        self.deliver("T-01")
        self.assertIn("太大", self.task()["changes"]["unknown"])
        self.mark("T-01")

    def test_host_is_told_when_later_edits_would_go_unnoticed(self):
        self.make_pool([task("T-01", writes=["src"], reads=[]), task("T-02", writes=["web"], reads=[])])
        real = changes.fingerprint
        with patch.object(changes, "fingerprint", side_effect=[ValueError("太大"), real(str(self.project))]):
            self.go()
        self.deliver("T-01")
        self.deliver("T-02")
        views = [monitor.wait(self.root, 0), live.status(self.root), self.go(), live.watch(self.root, 0)]
        for result in views:
            self.assertEqual(list(result["unverified"]), ["T-01"])
            self.assertIn("太大", result["unverified"]["T-01"])
        marked = self.run_cli("mark", task="T-01", state="accepted", note="已人工核对")
        self.assertIn("太大", marked["unverified"]["T-01"])
        self.assertNotIn("unverified", self.run_cli("mark", task="T-02", state="accepted", note="已复核"))
        self.assertNotIn("unverified", live.status(self.root))
        self.assertIn("太大", str(self.run_cli("report")["problems"]))

    def test_gap_in_an_earlier_round_is_still_reported(self):
        self.make_pool([task("T-01", writes=["src"], reads=[])])
        with patch.object(changes, "fingerprint", side_effect=ValueError("太大")):
            self.go()
        self.deliver("T-01")
        self.mark("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="修复")
        self.go()
        self.deliver("T-01")
        self.assertNotIn("unknown", self.task()["changes"])
        self.assertIn("Round 1", monitor.wait(self.root, 0)["unverified"]["T-01"])

    def test_edits_after_delivery_stop_review_and_acceptance(self):
        self.repo()
        self.make_pool([task("T-01", writes=["src"], reads=[]), task("T-02", review_of="T-01")])
        self.go()
        self.write("src/kept.py", "交付")
        self.deliver("T-01")
        self.write("src/kept.py", "又改了")
        result = self.go()
        self.assertIn("changed after delivery", result["errors"]["T-02"])
        self.assertFalse(result["dispatched"])
        self.write("src/kept.py", "交付")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M02")])
        self.assertIn("modified src/kept.py", (self.folder("T-02")[0] / "task.md").read_text())
        self.write("src/kept.py", "审查期间改动")
        self.deliver("T-02")
        with self.assertRaisesRegex(ValueError, "src/kept.py"):
            self.mark("T-02")
        self.write("src/kept.py", "交付")
        self.mark("T-02")
        self.write("src/kept.py", "验收前改动")
        with self.assertRaisesRegex(ValueError, "src/kept.py"):
            self.mark("T-01")

    def test_second_round_still_covers_files_of_the_first(self):
        self.repo()
        self.make_pool([task("T-01", writes=["src"], reads=[])], members=1)
        self.go()
        self.write("src/kept.py", "一")
        self.deliver("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="补一个文件")
        self.go()
        self.write("src/more.py", "二")
        self.deliver("T-01")
        self.assertEqual(self.names(self.record()["changed"]), {"src/more.py": "added"})
        self.write("src/kept.py", "偷偷改")
        with self.assertRaisesRegex(ValueError, "src/kept.py"):
            self.mark("T-01")


class Integration(PoolCase):
    def finish(self, *idents):
        for ident in idents:
            self.go()
            self.deliver(ident)
            self.mark(ident)

    def test_failed_integration_reopens_only_what_it_names(self):
        self.make_pool(
            [
                task("T-01", writes=["src"], reads=[]),
                task("T-02", review_of="T-01"),
                task("T-03", depends_on=["T-01"], writes=["tests"], reads=["src"]),
            ]
        )
        with self.assertRaisesRegex(ValueError, "to accept|not accepted"):
            self.integrate("passed")
        self.go()
        self.deliver("T-01")
        self.finish("T-02")
        self.mark("T-01")
        self.finish("T-03")
        for args in (("failed",), ("passed", "T-01"), ("failed", "T-09")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.integrate(*args)
        with self.assertRaises(ValueError):
            self.run_cli("revise", task="T-01", instruction="没有理由")
        self.integrate("failed", "T-01")
        self.assertIn("T-01", self.go()["next"])
        with self.assertRaises(ValueError):
            self.run_cli("revise", task="T-03", instruction="没被点名")
        self.run_cli("revise", task="T-01", instruction="修复集成问题")
        self.go()
        self.deliver("T-01")
        with self.assertRaisesRegex(ValueError, "finish the review"):
            self.mark("T-01")
        self.run_cli("revise", task="T-02", instruction="复验")
        self.finish("T-02")
        self.mark("T-01")
        report = self.run_cli("report")
        self.assertIn("no integration result", str(report["gaps"]))
        self.integrate("passed")
        report = self.run_cli("report")
        self.assertTrue(report["complete"], report["gaps"])
        text = Path(report["report"]).read_text()
        self.assertIn("failed, affecting T-01", text)
        self.assertTrue(self.run_cli("archive", note="完成")["integration"]["current"])

    def test_reopened_tasks_on_the_same_files_do_not_wait_for_each_other(self):
        same = {"writes": ["src"], "reads": []}
        self.make_pool([task("T-01", **same), task("T-02", **same)])
        self.finish("T-01", "T-02")
        self.integrate("failed", "T-01", "T-02")
        for ident in ("T-01", "T-02"):
            self.run_cli("revise", task=ident, instruction="修复")
        self.finish("T-01", "T-02")
        self.assertEqual(self.go()["progress"]["accepted"], 2)

    def test_queued_rework_keeps_its_files_reserved(self):
        same = {"writes": ["src"], "reads": []}
        self.make_pool([task("T-01", **same), task("T-02", **same)])
        self.go()
        self.deliver("T-01")
        self.mark("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="修复")
        self.work("M01")
        result = self.go()
        self.assertEqual(self.pairs(result), [])
        self.assertIn("both write", str(result["waiting"]["T-02"]))


if __name__ == "__main__":
    unittest.main()
