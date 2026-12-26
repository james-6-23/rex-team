"""Worktree mode against real git repositories. Only the panes are simulated."""

import subprocess
import unittest
from pathlib import Path

import test_pool as base
from test_pool import task

import batch
import monitor
import recover
import trees

LINES = "".join(f"line {n}\n" for n in range(1, 21))


class Worktrees(base.PoolCase):
    def setUp(self):
        super().setUp()
        # A project below the top of its repository, with work the user has not committed.
        self.top = self.project
        self.project = self.top / "app"
        self.project.mkdir()
        (self.top / ".gitignore").write_text("state\nignored\n")
        self.write("shared.py", LINES)
        self.write("gone.py", "old\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "x")
        self.write("draft.py", "not committed\n")
        self.write("shared.py", LINES.replace("line 10\n", "line 10 by the user\n"))
        self.git("add", "app/draft.py")
        self.before = self.state()

    def git(self, *args):
        who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        done = subprocess.run(["git", *who, "-C", str(self.top), *args], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def state(self):
        """What must never change: branches, commits, the index and stashes."""
        return [
            self.git("for-each-ref", "refs/heads", "refs/tags", "refs/stash"),
            self.git("rev-parse", "HEAD"),
            self.git("ls-files", "-s"),
        ]

    def start(self, tasks, members=2, **extra):
        self.make_pool(tasks, members, launch=False, worktrees=True, **extra)
        with batch.locked(self.root) as (root, data):
            trees.setup(root, data)
        for name in self.data()["members"]:
            self.run_cli("launch", task=name, arg=[], interactive=False)

    def copy(self, name):
        return Path(self.data()["members"][name]["tree"])

    def edit(self, name, file, old, new):
        path = self.copy(name) / file
        path.write_text(path.read_text().replace(old, new))

    def merge(self, ident):
        return self.run_cli("merge", task=ident)

    def finish(self, ident):
        self.deliver(ident)
        self.mark(ident)
        return self.merge(ident)

    def ticket(self, ident):
        return (self.folder(ident)[0] / "task.md").read_text()

    def both(self, **extra):
        self.start([task("T-01", writes=["shared.py"]), task("T-02", writes=["shared.py"])], **extra)
        self.assertEqual(self.pairs(self.go()), [("T-01", "M01"), ("T-02", "M02")])

    def test_two_members_change_the_same_file_at_once(self):
        self.both()
        for name in ("M01", "M02"):
            self.assertEqual((self.copy(name) / "draft.py").read_text(), "not committed\n")
            self.assertIn("line 10 by the user", (self.copy(name) / "shared.py").read_text())
        self.assertIn(str(self.copy("M01")), self.ticket("T-01"))
        self.edit("M01", "shared.py", "line 2\n", "line 2 by M01\n")
        (self.copy("M01") / "new file.py").write_text("new\n")
        (self.copy("M01") / "gone.py").unlink()
        self.edit("M02", "shared.py", "line 19\n", "line 19 by M02\n")
        self.deliver("T-01")
        self.assertNotIn("by M01", (self.project / "shared.py").read_text())
        self.assertEqual(monitor.wait(self.root, 0)["outside_scope"], {"T-01": ["gone.py", "new file.py"]})
        self.mark("T-01")
        found = self.merge("T-01")
        self.assertEqual(found["merged"], ["app/gone.py", "app/new file.py", "app/shared.py"])
        # The user keeps working in the meantime.
        self.write(
            "shared.py", (self.project / "shared.py").read_text().replace("line 14\n", "line 14 too\n")
        )
        self.finish("T-02")
        text = (self.project / "shared.py").read_text()
        for piece in ("line 2 by M01", "line 10 by the user", "line 14 too", "line 19 by M02"):
            self.assertIn(piece, text)
        self.assertFalse((self.project / "gone.py").exists())
        self.assertEqual(self.state(), self.before)

    def test_conflict_changes_nothing_and_is_redone_on_the_current_project(self):
        self.both()
        self.edit("M01", "shared.py", "line 2\n", "line 2 by M01\n")
        self.edit("M02", "shared.py", "line 2\n", "line 2 by M02\n")
        (self.copy("M02") / "extra.py").write_text("extra\n")
        self.finish("T-01")
        before = (self.project / "shared.py").read_text()
        found = self.finish("T-02")
        self.assertEqual(found["conflicts"], ["app/shared.py"])
        self.assertEqual((self.project / "shared.py").read_text(), before)
        self.assertFalse((self.project / "extra.py").exists())
        self.assertIn("revise", self.go()["next"])
        self.assertEqual(self.step("T-02")["action"], "decide")
        self.run_cli("revise", task="T-02", instruction="keep both")
        self.assertEqual(self.pairs(self.go()), [("T-02", "M02")])
        self.assertIn("line 2 by M01", (self.copy("M02") / "shared.py").read_text())
        self.assertIn("Files in conflict: app/shared.py", self.ticket("T-02"))
        self.edit("M02", "shared.py", "line 2 by M01\n", "line 2 by M01 and M02\n")
        self.assertEqual(self.finish("T-02")["merged"], ["app/shared.py"])
        self.assertIn("by M01 and M02", (self.project / "shared.py").read_text())
        self.assertIn("Could not be merged  app/shared.py", self.report())

    def step(self, ident):
        return recover.resume(self.root)["tasks"][ident]

    def report(self):
        return Path(self.run_cli("report")["report"]).read_text()

    def test_cross_review_shows_the_delivered_version(self):
        self.start(
            [
                task("T-01", writes=["a.py"], eligible_members=["M01"]),
                task("T-02", writes=["b.py"], eligible_members=["M02"]),
                task("T-03", review_of="T-01"),
                task("T-04", review_of="T-02"),
                task("T-05", depends_on=["T-01", "T-02"], writes=["c.py"], eligible_members=["M01"]),
            ]
        )
        self.go()
        (self.copy("M01") / "a.py").write_text("a1\n")
        (self.copy("M02") / "b.py").write_text("b1\n")
        self.deliver("T-01")
        self.deliver("T-02")
        self.assertEqual(self.pairs(self.go()), [("T-03", "M02"), ("T-04", "M01")])
        self.assertEqual((self.copy("M02") / "a.py").read_text(), "a1\n")
        self.assertFalse((self.copy("M02") / "b.py").exists())
        seen = subprocess.run(
            ["git", "-C", str(self.copy("M02")), "status", "--porcelain"], capture_output=True, text=True
        )
        self.assertIn("a.py", seen.stdout)
        self.assertNotIn("shared.py", seen.stdout)
        # Left behind by the reviewer. Not part of any delivery, but not lost either.
        (self.copy("M02") / "scratch.txt").write_text("notes\n")
        self.deliver("T-03")
        self.assertEqual(monitor.wait(self.root, 0)["outside_scope"], {"T-03": ["scratch.txt"]})
        self.mark("T-03")
        self.deliver("T-04")
        self.mark("T-04")
        self.mark("T-01", "failed")
        self.run_cli("revise", task="T-01", instruction="fix")
        self.go()
        # The author continues from its own version, not from the one it just reviewed.
        self.assertEqual((self.copy("M01") / "a.py").read_text(), "a1\n")
        self.assertFalse((self.copy("M01") / "b.py").exists())
        (self.copy("M01") / "a.py").write_text("a2\n")
        self.deliver("T-01")
        self.run_cli("revise", task="T-03", instruction="again")
        self.go()
        self.assertEqual((self.copy("M02") / "a.py").read_text(), "a2\n")
        self.deliver("T-03")
        for ident in ("T-03", "T-01", "T-02"):
            self.mark(ident)
        result = self.go()
        self.assertIn("waiting for T-01 to be merged", str(result["waiting"]["T-05"]))
        self.assertIn("Run merge", result["next"])
        self.assertEqual(self.step("T-01")["action"], "merge")
        self.assertIn("accepted, but not merged", self.report())
        with self.assertRaisesRegex(ValueError, "nothing to merge"):
            self.merge("T-03")
        self.merge("T-01")
        self.merge("T-02")
        self.assertEqual(self.pairs(self.go()), [("T-05", "M01")])
        self.assertEqual((self.copy("M01") / "a.py").read_text(), "a2\n")
        self.assertEqual((self.copy("M01") / "b.py").read_text(), "b1\n")
        self.assertIn("+notes", next((self.root / "records").glob("M02-stray-*.patch")).read_text())
        self.assertEqual(self.state(), self.before)

    def test_edits_after_delivery_do_not_reach_the_project(self):
        self.start([task("T-01", writes=["a.py"])], members=1)
        self.go()
        (self.copy("M01") / "a.py").write_text("delivered\n")
        self.deliver("T-01")
        (self.copy("M01") / "a.py").write_text("sneaked in\n")
        self.mark("T-01")
        self.merge("T-01")
        self.assertEqual((self.project / "a.py").read_text(), "delivered\n")
        with self.assertRaisesRegex(ValueError, "already merged"):
            self.merge("T-01")

    def test_replacement_continues_from_what_was_left(self):
        self.start([task("T-01", writes=["a.py"])])
        self.go()
        (self.copy("M01") / "a.py").write_text("half\n")
        self.lose("M01")
        self.hand_over("T-01")
        self.assertEqual(self.pairs(self.go()), [("T-01", "M02")])
        self.assertEqual((self.copy("M02") / "a.py").read_text(), "half\n")
        (self.copy("M02") / "a.py").write_text("whole\n")
        self.finish("T-01")
        self.assertEqual((self.project / "a.py").read_text(), "whole\n")

    def test_failed_integration_starts_from_the_merged_project(self):
        self.start([task("T-01", writes=["a.py"])], members=1)
        self.go()
        (self.copy("M01") / "a.py").write_text("one\n")
        self.deliver("T-01")
        self.mark("T-01")
        with self.assertRaisesRegex(ValueError, "not merged yet"):
            self.integrate("passed")
        self.merge("T-01")
        self.integrate("failed", "T-01")
        self.write("b.py", "by the user\n")
        self.run_cli("revise", task="T-01", instruction="fix")
        self.go()
        self.assertEqual((self.copy("M01") / "b.py").read_text(), "by the user\n")
        (self.copy("M01") / "a.py").write_text("two\n")
        self.finish("T-01")
        self.assertEqual((self.project / "a.py").read_text(), "two\n")
        self.integrate("passed")

    def test_clean_keeps_what_was_not_merged(self):
        self.both()
        self.edit("M01", "shared.py", "line 2\n", "line 2 by M01\n")
        self.edit("M02", "shared.py", "line 2\n", "line 2 by M02\n")
        with self.assertRaisesRegex(ValueError, "not settled"):
            self.run_cli("clean")
        self.finish("T-01")
        self.deliver("T-02")
        self.mark("T-02", "dropped")
        with self.assertRaisesRegex(ValueError, "close the panes"):
            self.run_cli("clean")
        self.lose("M01")
        self.lose("M02")
        copies = [self.copy(n) for n in ("M01", "M02")]
        self.assertIn("refs/rex-team/", self.git("for-each-ref"))
        found = self.run_cli("clean")
        self.assertEqual(found["removed"], ["M01", "M02"])
        self.assertEqual([Path(p).name for p in found["patches"]], ["T-02-r1.patch"])
        self.assertIn("line 2 by M02", Path(found["patches"][0]).read_text())
        self.assertFalse(any(c.exists() for c in copies))
        self.assertNotIn("refs/rex-team/", self.git("for-each-ref"))
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertEqual(self.run_cli("clean")["removed"], [])
        self.assertEqual(self.state(), self.before)

    def test_file_the_user_has_but_git_ignores_is_not_overwritten(self):
        self.start([task("T-01", writes=["."])], members=1)
        self.go()
        (self.top / ".git/info/exclude").write_text("local.txt\n")
        self.write("local.txt", "the user's\n")
        tree = self.copy("M01")
        (tree / "local.txt").write_text("the member's\n")
        subprocess.run(["git", "-C", str(tree), "add", "-f", "local.txt"], check=True)
        self.deliver("T-01")
        self.mark("T-01")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.merge("T-01")
        self.assertEqual((self.project / "local.txt").read_text(), "the user's\n")

    def test_member_that_commits_on_a_branch_does_no_harm(self):
        self.start([task("T-01", writes=["a.py"]), task("T-02", writes=["b.py"])], members=1)
        self.go()
        tree = self.copy("M01")
        (tree / "a.py").write_text("a\n")
        who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        for args in (["switch", "-qc", "mine"], ["add", "."], ["commit", "-qm", "m"]):
            subprocess.run(["git", *who, "-C", str(tree), *args], check=True)
        tip = self.git("rev-parse", "mine")
        self.assertEqual(self.finish("T-01")["merged"], ["app/a.py"])
        self.go()
        self.assertEqual(self.git("rev-parse", "mine"), tip)

    def test_plans_that_cannot_work_are_refused(self):
        self.refuse([task("T-01")], "true or left out", worktrees="yes")
        self.plan["members"] = [{"agent": "codex", "role": "x", "reuse": "block:other"}]
        self.plan.update(tasks=[task("T-01")], worktrees=True)
        with self.assertRaisesRegex(ValueError, "reused pane"):
            base.pool.prepare(self.plan, self.project, "block:host")
        plain = self.top.parent / (self.top.name + "-plain")
        plain.mkdir()
        self.addCleanup(plain.rmdir)
        self.plan["members"] = [{"agent": "codex", "role": "x"}]
        with self.assertRaisesRegex(ValueError, "at least one commit"):
            base.pool.prepare(self.plan, plain, "block:host")

    def refuse(self, tasks, message, **extra):
        with self.assertRaisesRegex(ValueError, message):
            self.plan_pool(tasks, **extra)

    def test_overlaps_are_reported_instead_of_queued(self):
        self.both()
        found = base.pool.serial_pairs(self.data())
        self.assertEqual([f["tasks"] for f in found], [["T-01", "T-02"]])
        self.assertIn("both write", found[0]["reason"])


if __name__ == "__main__":
    unittest.main()
