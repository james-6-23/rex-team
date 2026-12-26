"""Fixed team, many tasks: planning, scheduling, reuse and cross review against a fake Rex."""

import sys
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "skills/rex-team/scripts")]
import batch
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
    def plan_pool(self, tasks, members=2, **extra):
        self.plan.update(tasks=tasks, members=[{"agent": "codex"}] * members, **extra)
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

    def go(self, apply=True, timeout=0):
        """Schedule once. Members then look busy, as a real CLI does."""
        result = self.run_cli("schedule", apply=apply, timeout=timeout)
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

    def sends(self):
        return [c for c in self.rex.commands if c[0] == "send"]


class Planning(PoolCase):
    def refuse(self, tasks, text, **extra):
        with self.assertRaisesRegex(ValueError, text):
            self.plan_pool(tasks, **extra)

    def test_bad_graphs_are_refused_before_launch(self):
        self.refuse([task("T-01"), task("T-01")], "重复")
        self.refuse([task("T-01", depends_on=["T-09"])], "不存在")
        self.refuse([task("T-01", depends_on=["T-01"])], "自己")
        self.refuse([task("T-01", depends_on=["T-02"]), task("T-02", depends_on=["T-01"])], "循环")
        # Reviewing needs the delivery, accepting needs the review, so neither may wait for acceptance.
        self.refuse([task("T-01"), task("T-02", review_of="T-01", depends_on=["T-01"])], "循环")
        loop = [task("T-01"), task("T-02", depends_on=["T-01"])]
        self.refuse([*loop, task("T-03", review_of="T-01", depends_on=["T-02"])], "循环")
        self.refuse([task("T-01", eligible_members=["M09"])], "未知成员")
        self.refuse([task("T-01"), task("T-02", review_of="T-01")], "作者以外", members=1)
        alone = {"eligible_members": ["M01"]}
        self.refuse([task("T-01", **alone), task("T-02", review_of="T-01", **alone)], "作者以外")
        self.refuse([task("T-01"), task("T-02", review_of="T-01", writes=["x"])], "只读")
        self.refuse([task("T-01")], "正整数", max_parallel=0)
        self.refuse([task("T-01", agent="claude")], "members")
        for path in ("../other", "/etc", "src/*.py"):
            self.refuse([task("T-01", writes=[path])], "范围", max_parallel=1)
        self.refuse([task("T-01")], "圆桌", mode="discussion")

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
        self.plan["members"] = members = [{"agent": "codex", "project": n} for n in ("one", "two")]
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
        self.assertIn("等待 T-01 验收", waiting["T-02"][0]["message"])
        self.mark("T-01")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M01"), ("T-03", "M02")])
        # The back end is ready first, but its only possible reviewer is still writing.
        self.deliver("T-02")
        result = self.go()
        self.assertEqual(self.pairs(result), [])
        self.assertIn("M02 正在处理 T-03", result["waiting"]["T-04"][0]["message"])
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
        self.assertIn("集成检查", result["next"])
        self.assertEqual((result["progress"]["accepted"], len(self.sends())), (6, 6))
        report = self.run_cli("report")
        self.assertTrue(report["complete"])
        self.assertIn("审查版本  T-02/r1", Path(report["report"]).read_text())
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
        self.assertIn("M01 正在处理 T-05", str(result["waiting"]["T-02"]))
        self.deliver("T-05")
        self.mark("T-05")
        self.mark("T-03")  # The rejected half doesn't hold up the other one.
        self.assertEqual(self.pairs(self.go()), [("T-02", "M01")])
        self.assertEqual(self.task("T-02")["round"], 2)
        with self.assertRaises(ValueError):
            self.run_cli("revise", task="T-05", instruction="没有新版本可审")
        self.deliver("T-02")
        with self.assertRaisesRegex(ValueError, "交叉审查"):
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
        for piece in ("T-02/r1", "T-02/r2", "第 2 轮  M01"):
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
        self.assertIn("写入范围重叠", str(self.go()["waiting"]["T-02"]))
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
        self.assertIn("尚未启动", str(self.go()["waiting"]["T-01"]))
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
        self.assertIn("收尾", self.go()["next"])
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
        with self.assertRaisesRegex(ValueError, "未交回"):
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
        for piece in ("声明的写入范围为 back", "members/M01/T-01/r1/reply.md", "T-02/r1"):
            self.assertIn(piece, text)
        self.deliver("T-02")
        self.deliver("T-03")
        self.go()
        text = (self.folder("T-04")[0] / "task.md").read_text()
        for piece in ("审查对象为 T-02/r1，由 M01 完成", "声明的写入范围为 无", "声明的输入为 back"):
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
        with self.assertRaisesRegex(ValueError, "未验收"):
            self.run_cli("close", task="M01", checked=None)
        self.plan["tasks"] = [{"agent": "codex", **task("T-01")}]
        self.make()
        with self.assertRaisesRegex(ValueError, "固定分工"):
            self.run_cli("schedule", apply=False, timeout=0)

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


if __name__ == "__main__":
    unittest.main()
