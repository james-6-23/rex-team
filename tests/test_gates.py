"""Larger projects: criteria, milestones, focused reviews and the final audit."""

import json
import unittest
from pathlib import Path

import test_pool as base
import test_worktrees
from test_pool import task

import batch
import gates
import monitor
import recover
import report

STAGES = [{"goal": "核心可用", "check": "跑单元测试"}, {"goal": "可以发布", "check": "跑完整流程"}]
CRITERIA = ["python3 -m app 退出码为 0", "出错时说明原因"]


def staged():
    """Two stages. M01 and M02 build, M03 only judges."""
    return [
        task("T-01", milestone=1, writes=["core"], reads=[], eligible_members=["M01"]),
        task("T-02", review_of="T-01", focus="counterexamples", eligible_members=["M02", "M03"]),
        task("T-03", milestone=2, writes=["app"], reads=["core"], eligible_members=["M02"]),
        task("T-04", audit=True),
    ]


class Gates(base.PoolCase):
    def make(self, tasks=None, members=3, **extra):
        extra = {"language": "zh", "milestones": STAGES, "criteria": CRITERIA, **extra}
        self.make_pool(tasks or staged(), members, **{k: v for k, v in extra.items() if v})

    def ticket(self, ident):
        return (self.folder(ident)[0] / "task.md").read_text()

    def finish(self, ident):
        self.deliver(ident)
        self.mark(ident)

    def first_stage(self):
        self.go()
        self.deliver("T-01")
        self.go()
        self.finish("T-02")
        self.mark("T-01")

    def everything(self):
        self.first_stage()
        self.integrate("passed", milestone=1)
        self.go()
        self.finish("T-03")
        self.go()
        self.finish("T-04")


class Planning(Gates):
    def refuse(self, tasks, text, **extra):
        plan = {"milestones": STAGES, "criteria": CRITERIA, **extra}
        for field in plan:
            self.plan.pop(field, None)
        with self.assertRaisesRegex(ValueError, text):
            self.plan_pool(tasks, 3, **{k: v for k, v in plan.items() if v is not None})

    def test_plans_that_make_no_sense_are_refused(self):
        one, two = task("T-01", milestone=1), task("T-02", milestone=2)
        self.refuse([one, two], "two or more", milestones=STAGES[:1])
        self.refuse([one, two], "before giving one", milestones=None)
        self.refuse([one, task("T-02")], "T-02 needs a milestone from 1 to 2")
        self.refuse([one, task("T-02", milestone=3)], "from 1 to 2")
        self.refuse([one, task("T-02", milestone=True)], "from 1 to 2")
        self.refuse([one, task("T-02", milestone=1)], r"without any work \[2\]")
        self.refuse([one, two, task("T-03", review_of="T-01", milestone=2)], "belongs to milestone 1")
        self.refuse([task("T-01", milestone=1, depends_on=["T-02"]), two], "later milestone")
        self.refuse([one, two], "at least one line", criteria=[])
        self.refuse([one, task("T-02", milestone=2, focus="evidence")], "review_of")
        self.refuse([one, two, task("T-03", review_of="T-01", focus="style")], "focus must be")

    def test_audit_needs_a_member_that_changes_nothing(self):
        work, plain = [task("T-01")], {"milestones": None}
        self.refuse([*work, task("T-02", audit=True)], "changes nothing", **plain)
        mine = [task("T-01", eligible_members=["M01"])]
        self.refuse([*mine, task("T-02", audit=True, eligible_members=["M01"])], "changes nothing", **plain)
        self.refuse([*mine, task("T-02", audit=True)], "needs criteria", criteria=None, **plain)
        self.refuse([*mine, task("T-02", audit=True, writes=["x"])], "read only", **plain)
        self.refuse([*mine, task("T-02", audit=True), task("T-03", audit=True)], "one audit", **plain)
        self.refuse([*mine, task("T-02", audit=True), task("T-03", review_of="T-02")], "the audit", **plain)
        after = task("T-03", depends_on=["T-02"], eligible_members=["M01"])
        self.refuse([*mine, task("T-02", audit=True), after], "loop", **plain)
        self.refuse([task("T-01", audit=True)], "nothing to audit", **plain)
        # Members that only read may still judge.
        reader = task("T-02", writes=[], eligible_members=["M02"])
        data = self.plan_pool([*mine, reader, task("T-03", audit=True)], 3, criteria=CRITERIA)
        self.assertEqual(data["tasks"]["T-03"]["eligible_members"], ["M02", "M03"])

    def test_fields_need_a_pool(self):
        for field, value in (("criteria", CRITERIA), ("milestones", STAGES), ("worktrees", True)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "together with members"):
                base.pool.prepare({**self.plan, field: value}, self.project, "h")

    def test_example_in_the_guide_is_a_valid_plan(self):
        guide = (Path(batch.SKILL) / "references/operations.md").read_text(encoding="utf-8")
        example = json.loads(
            guide.split("### Larger projects", 1)[1].split("```json\n", 1)[1].split("```")[0]
        )
        data = self.plan_pool(example.pop("tasks"), 2, **example)
        self.assertEqual(data["tasks"]["T-04"]["eligible_members"], ["M02"])

    def test_later_stages_are_not_listed_as_serial(self):
        data = self.plan_pool(staged(), 3, milestones=STAGES, criteria=CRITERIA)
        self.assertEqual(base.pool.serial_pairs(data), [])
        self.assertEqual([t["milestone"] for t in data["tasks"].values()], [1, 1, 2, 2])


class Milestones(Gates):
    def test_next_stage_waits_for_the_check(self):
        self.make(excluded="图形界面")
        for early in ("passed", "failed"):
            with self.assertRaisesRegex(ValueError, "not accepted yet"):
                self.integrate(early, *(["T-01"] if early == "failed" else []), milestone=1)
        self.first_stage()
        result = self.go()
        self.assertEqual(result["dispatched"], [])
        self.assertIn("integrate --milestone 1", result["next"])
        self.assertIn("跑单元测试", result["next"])
        self.assertEqual(result["waiting"]["T-03"][0]["code"], "milestone")
        self.assertIn("等待里程碑 1 检查通过", self.report())
        self.assertIn("next milestone", self.integrate("passed", milestone=1)["next"])
        self.assertEqual(self.pairs(self.go()), [("T-03", "M02")])
        text = self.ticket("T-03")
        for piece in ("Milestone 2 of 2: 可以发布", CRITERIA[0], "Not part of this batch: 图形界面"):
            self.assertIn(piece, text)
        # The last stage is checked together with the batch.
        for number in (0, 2, 3):
            with self.assertRaisesRegex(ValueError, "without --milestone"):
                self.integrate("passed", milestone=number)

    def report(self):
        return Path(report.report(self.root)["report"]).read_text()

    def test_failed_check_reopens_what_it_names_and_has_to_pass_again(self):
        self.make()
        self.first_stage()
        with self.assertRaisesRegex(ValueError, "this check covers"):
            self.integrate("failed", "T-03", milestone=1)
        self.integrate("failed", "T-01", milestone=1)
        self.assertIn("Reopen the affected tasks with revise ['T-01']", self.go()["next"])
        self.run_cli("revise", task="T-01", instruction="修复")
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])
        self.deliver("T-01")
        self.run_cli("revise", task="T-02", instruction="复审")
        self.go()
        self.finish("T-02")
        self.mark("T-01")
        self.assertIn("integrate --milestone 1", self.go()["next"])
        self.integrate("passed", milestone=1)
        self.assertEqual(self.pairs(self.go()), [("T-03", "M02")])
        self.assertIn("未通过，涉及 T-01", self.report())

    def test_check_from_before_a_later_change_does_not_open_the_next_stage(self):
        self.make()
        self.first_stage()
        self.integrate("passed", milestone=1)
        self.integrate("failed", "T-01", milestone=1)
        self.assertEqual(self.go()["dispatched"], [])
        self.run_cli("revise", task="T-01", instruction="修复")
        self.assertFalse(gates.passed(self.data(), 1))
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01")])

    def test_rework_of_a_later_stage_is_not_held_back(self):
        self.make()
        self.everything()
        self.integrate("failed", "T-01", "T-03")
        for ident in ("T-01", "T-03"):
            self.run_cli("revise", task=ident, instruction="修复")
        # Passing the first stage again must not hide that the batch check named T-03.
        self.assertFalse(gates.passed(self.data(), 1))
        self.assertIsNone(gates.gate(self.data(), "T-03"))

    def test_batch_check_still_reopens_after_a_milestone_was_checked_again(self):
        self.make()
        self.everything()
        self.integrate("failed", "T-01", "T-03")
        self.integrate("passed", milestone=1)
        with self.assertRaisesRegex(ValueError, "only these"):
            self.run_cli("revise", task="T-01", instruction="x")
        self.run_cli("revise", task="T-03", instruction="修复")
        self.assertEqual(self.task("T-03")["round"], 2)

    def test_resume_tells_a_new_host_what_was_agreed(self):
        self.make()
        found = recover.resume(self.root)
        self.assertEqual((found["criteria"], len(found["milestones"])), (CRITERIA, 2))


class Audit(Gates):
    def look_again(self):
        self.run_cli("revise", task="T-04", instruction="重新验收")
        self.assertEqual(self.pairs(self.go()), [("T-04", "M03")])
        self.finish("T-04")

    def rework(self, ident):
        self.integrate("failed", ident)
        self.run_cli("revise", task=ident, instruction="修复")
        self.go()
        self.deliver(ident)
        if ident == "T-01":
            self.run_cli("revise", task="T-02", instruction="复审")
            self.go()
            self.finish("T-02")
        self.mark(ident)

    def test_audit_comes_last_and_is_repeated_when_the_work_changes(self):
        self.make()
        self.everything()
        self.assertEqual(self.task("T-04")["member"], "M03")
        text = self.ticket("T-04")
        self.assertIn("final audit", text)
        self.assertNotIn("Prerequisite", text)
        self.rework("T-03")
        self.assertIn("have T-04 look again", self.go()["next"])
        with self.assertRaisesRegex(ValueError, "older version"):
            self.integrate("passed")
        self.assertIn("T-04 验收的是旧版本", str(report.report(self.root)["gaps"]))
        self.look_again()
        self.rework("T-03")
        self.look_again()
        # Looking again is no second try, however often the work changes.
        self.rework("T-01")
        self.look_again()
        self.assertEqual(self.task("T-04")["round"], 4)
        self.integrate("passed")
        done = report.report(self.root)
        self.assertTrue(done["complete"], done["gaps"])
        text = Path(done["report"]).read_text()
        for piece in (
            "## 完成标准",
            f"1. {CRITERIA[0]}",
            "## 里程碑",
            "### 1. 核心可用",
            "找反例",
            "整批的最终验收",
        ):
            self.assertIn(piece, text)

    def test_dropped_work_does_not_keep_the_audit_waiting(self):
        tasks = [
            task("T-01", writes=["a"], eligible_members=["M01"]),
            task("T-02", writes=["b"], eligible_members=["M01"]),
            task("T-03", audit=True),
        ]
        self.make(tasks, members=2, milestones=None)
        self.go()
        self.finish("T-01")
        self.assertIn("T-03", self.go(apply=False)["waiting"])
        self.finish("T-02") if self.task("T-02")["state"] == "sent" else self.mark("T-02", "dropped")
        self.assertEqual(self.pairs(self.go()), [("T-03", "M02")])


class Reviewers(Gates):
    def test_ticket_says_what_to_concentrate_on(self):
        self.make()
        self.go()
        self.deliver("T-01")
        self.go()
        self.assertIn("Concentrate on breaking it", self.ticket("T-02"))

    def test_another_cli_than_the_authors_comes_first(self):
        tasks = [task("T-01", writes=["a"], eligible_members=["M01"]), task("T-02", review_of="T-01")]
        team = [{"agent": a, "role": f"成员{n}"} for n, a in enumerate(("codex", "codex", "claude"))]
        self.plan.update(tasks=tasks, members=team)
        data = base.pool.prepare(self.plan, self.project, "h")
        for member in data["members"].values():
            member["state"] = "open"
        data["tasks"]["T-01"].update(state="review", member="M01")
        views = {m: {"terminal": "idle"} for m in data["members"]}
        self.assertEqual(base.pool.assign(data, views)[0], [{"task": "T-02", "member": "M03"}])
        # It is a preference. Nobody waits for it.
        views["M03"] = {"terminal": "working"}
        self.assertEqual(base.pool.assign(data, views)[0], [{"task": "T-02", "member": "M02"}])


class InWorktrees(test_worktrees.Worktrees):
    def test_audit_sees_the_merged_project_and_has_nothing_to_merge(self):
        tasks = [
            task("T-01", writes=["shared.py"], reads=[], eligible_members=["M01"]),
            task("T-02", audit=True),
        ]
        self.start(tasks, criteria=CRITERIA)
        self.go()
        self.edit("M01", "shared.py", "line 2\n", "line 2 changed\n")
        self.deliver("T-01")
        self.mark("T-01")
        self.assertEqual(self.go()["dispatched"], [])
        self.merge("T-01")
        self.go()
        self.assertIn("line 2 changed", (self.copy("M02") / "shared.py").read_text())
        self.deliver("T-02")
        self.mark("T-02")
        with self.assertRaisesRegex(ValueError, "nothing to merge"):
            self.merge("T-02")
        self.integrate("failed", "T-01")
        self.run_cli("revise", task="T-01", instruction="再改")
        self.go()
        self.edit("M01", "shared.py", "line 3\n", "line 3 changed\n")
        self.finish("T-01")
        self.run_cli("revise", task="T-02", instruction="重新验收")
        self.go()
        self.assertIn("line 3 changed", (self.copy("M02") / "shared.py").read_text())
        self.deliver("T-02")
        self.mark("T-02")
        self.integrate("passed")
        self.assertEqual(monitor.scan(self.root)[1]["errors"], {})


def load_tests(loader, _, __):
    """Imported base classes bring tests of their own, which already run in their modules."""
    suite = unittest.TestSuite()
    for case in (Planning, Milestones, Audit, Reviewers):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(InWorktrees("test_audit_sees_the_merged_project_and_has_nothing_to_merge"))
    return suite


if __name__ == "__main__":
    unittest.main()
