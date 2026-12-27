"""Optional CLI integration test. No real model, personal sessions or shared state."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1] / "skills/rex-team/scripts/rex_team.py"
FIXTURE = r"""
import subprocess
import sys
import time
from pathlib import Path

def report(state):
    print("\x1b]7501;app=teamfixture:state=" + state + "\x1b\\", end="", flush=True)

mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode and mode not in ("ask", "exit", "slow", "stall"):
    report(mode)
while True:
    message = input("❯ ")
    print("处理中", flush=True)
    _, key, rest = message.split(" ", 2)
    task = Path(rest[rest.index("/"):])
    block = task.read_text().split("full block is " + chr(96))[1].split(chr(96))[0]
    if mode:
        for part in task.read_text().split("```sh\n")[1:]:
            subprocess.run(["/bin/sh", "-c", part.split("\n```")[0]], check=True)
    if mode == "ask":
        report("blocked:kind=permission")
        time.sleep(60)
    if mode == "exit":
        Path("half.txt").write_text("unfinished")
        time.sleep(3)
        sys.exit(3)
    if mode == "stall":
        report("working")
        time.sleep(2)
        print("Error: Insufficient Balance", flush=True)
        report("idle")
        input("❯ ")
    if mode == "slow":
        report("working")
        time.sleep(4)
        report("done")
    if Path("edit.txt").exists():
        Path(task.parent.parent.name + ".txt").write_text("made here")
    tmp = task.with_name("reply.tmp")
    tmp.write_text("done 已收到\nKEY " + key + "\nBLOCK " + block + "\n\n仅用于隔离测试")
    tmp.rename(task.with_name("reply.md"))
"""


@unittest.skipUnless(
    os.environ.get("REX_TEAM_TEST_LIVE") == "1" and shutil.which("rex"),
    "set REX_TEAM_TEST_LIVE=1 to run against a private Rex server",
)
class IsolatedRex(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.addr = "unix://" + tmp.name + "/rex.sock"
        self.env = {
            "PATH": str(self.root) + ":" + os.environ["PATH"],
            "HOME": str(self.root),
            "XDG_CONFIG_HOME": str(self.root),
            "XDG_STATE_HOME": str(self.root),
            "SHELL": "/bin/sh",
            "LANG": "en_US.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        config = self.root / "init.lua"
        config.touch()
        fixture = self.root / "teamfixture"
        fixture.write_text("#!" + sys.executable + "\n" + FIXTURE)
        fixture.chmod(0o700)
        proc = subprocess.Popen(
            [
                "rex",
                "server",
                "run",
                "--listen",
                self.addr,
                "--restore=false",
                "--config",
                str(config),
                "--state-dir",
                tmp.name + "/state",
                "--log-level",
                "error",
            ],
            env=self.env,
        )
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.terminate)
        for _ in range(100):
            if (self.root / "rex.sock").is_socket():
                break
            self.assertIsNone(proc.poll())
            time.sleep(0.05)
        self.assertTrue((self.root / "rex.sock").is_socket())
        session = self.rex("new", "test", "--json", "--shell=none", "--", "/bin/cat")
        self.session = session["session_id"]
        self.host = session["initial_windows"][0]["block_ids"][0]

    def rex(self, *args):
        return json.loads(
            subprocess.check_output(
                ["rex", "-S", self.addr, "--autostart=false", *args], env=self.env, timeout=10
            )
        )

    def cli(self, *args, plan=None, code=0, limit=15):
        p = subprocess.run(
            [sys.executable, str(CLI), *args],
            env=self.env,
            cwd=self.root,
            input=json.dumps(plan),
            capture_output=True,
            text=True,
            timeout=limit,
            check=False,
        )
        self.assertEqual(p.returncode, code, f"{args} {p.stdout} {p.stderr}")
        return json.loads(p.stdout or p.stderr)

    def test_round_trip(self):
        flags = ("-S", self.addr, "-s", self.session, "-b", self.host)
        info = self.cli("doctor", *flags)
        self.assertEqual(info["anchor"], self.host)
        plan = {
            "mode": "discussion",
            "layout": "shared",
            "goal": "测试",
            "language": "en",
            "inputs": "共享材料",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {
                    "agent": "teamfixture",
                    "role": "测试",
                    "goal": goal,
                    "scope": "只读",
                    "acceptance": "有回执",
                }
                for goal in ("审查一", "审查二")
            ],
        }
        root = self.cli("create", *flags, plan=plan)["batch"]
        ids = ["D-01/M01", "D-01/M02"]
        panes = [self.cli("launch", root, key) for key in ids]
        self.assertEqual(panes[0]["window"], panes[1]["window"])
        self.assertNotEqual(panes[0]["block"], panes[1]["block"])
        self.cli("wait", root, "--timeout", "0", code=1)
        for key in ids:
            self.cli("probe", root, key, "--timeout", "3")
            self.cli("dispatch", root, key)
            self.cli("dispatch", root, key, code=2)
        result = self.cli("wait", root, "--timeout", "3")
        for key in ids:
            self.assertEqual(result["tasks"][key]["state"], "review")
            self.cli("mark", root, key, "accepted", "--note", "已核实")
            self.cli("close", root, key, "--released")
        remaining = self.rex("block", "ls", "-s", self.session, "--json")["blocks"]
        self.assertEqual([x["block_id"] for x in remaining], [self.host])

    def test_competing_dispatches_cannot_submit_twice(self):
        plan = {
            "mode": "dispatch",
            "layout": "here",
            "goal": "并发投递",
            "language": "en",
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {
                    "agent": "teamfixture",
                    "role": "测试",
                    "goal": "独立工作",
                    "scope": "只读",
                    "acceptance": "有回执",
                }
            ],
        }
        root = self.cli("create", "-S", self.addr, "-s", self.session, "-b", self.host, plan=plan)["batch"]
        self.cli("launch", root, "T-01")
        self.cli("probe", root, "T-01", "--timeout", "3")
        cmd = [sys.executable, str(CLI), "dispatch", root, "T-01"]
        workers = [
            subprocess.Popen(cmd, env=self.env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for _ in range(2)
        ]
        results = [p.communicate(timeout=10) for p in workers]
        self.assertEqual(sorted(p.returncode for p in workers), [0, 2], results)
        self.cli("wait", root, "T-01", "--timeout", "3")
        self.cli("mark", root, "T-01", "failed", "--note", "需要补充")
        self.cli("revise", root, "T-01", "--instruction", "请复核")
        self.cli("dispatch", root, "T-01")
        result = self.cli("wait", root, "T-01", "--timeout", "3")
        self.assertEqual(result["tasks"]["T-01"]["round"], 2)
        self.assertTrue((Path(root) / "T-01/r1/reply.md").is_file())

    def test_real_program_status_is_checked_even_when_prompt_is_empty(self):
        plan = {
            "mode": "dispatch",
            "layout": "tabs",
            "goal": "复核 OSC 7501",
            "language": "en",
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {
                    "agent": "teamfixture",
                    "role": "测试",
                    "goal": goal,
                    "scope": "只读",
                    "acceptance": "核对状态",
                }
                for goal in ("权限阻塞", "空闲")
            ],
        }
        root = self.cli("create", "-S", self.addr, "-s", self.session, plan=plan)["batch"]
        self.cli("launch", root, "T-01", "--arg=blocked:kind=permission")
        self.cli("launch", root, "T-02", "--arg=done")
        result = self.cli("probe", root, "T-01", "--timeout", "3", code=1)
        self.assertEqual(result["state"], "blocked")
        self.cli("dispatch", root, "T-01", code=2)
        result = self.cli("probe", root, "T-02", "--timeout", "3")
        self.assertEqual(result["reported"], ["done"])
        self.assertEqual(result["state"], "ready")

    def start(self, *modes, mode="dispatch", layout="tabs"):
        plan = {
            "mode": mode,
            "layout": layout,
            "goal": "恢复与等待",
            "language": "en",
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {
                    "agent": "teamfixture",
                    "role": "测试",
                    "goal": f"任务 {i}",
                    "scope": "只读",
                    "acceptance": "有回执",
                }
                for i in range(len(modes))
            ],
        }
        root = self.cli("create", "-S", self.addr, "-s", self.session, "-b", self.host, plan=plan)["batch"]
        self.modes = dict(zip(json.loads((Path(root) / "batch.json").read_text())["tasks"], modes))
        return root

    def go(self, root, *ids):
        for key in ids:
            self.cli("launch", root, key, *([f"--arg={self.modes[key]}"] if self.modes[key] else []))
            self.cli("probe", root, key, "--timeout", "3")
            self.cli("dispatch", root, key)

    def panes(self):
        return {b["block_id"] for b in self.rex("block", "ls", "-s", self.session, "--json")["blocks"]}

    def listeners(self):
        """Event listeners of this private server only."""
        out = subprocess.check_output(["ps", "-axo", "command"], text=True)
        return [s for s in out.splitlines() if self.addr in s and " events " in s]

    def edit(self, root, key, drop=(), **fields):
        path = Path(root) / "batch.json"
        data = json.loads(path.read_text())
        data["tasks"][key].update(fields)
        for name in drop:
            data["tasks"][key].pop(name, None)
        path.write_text(json.dumps(data))

    def test_six_members_share_a_tab_evenly(self):
        """The server's own idea of each pane, as a share of the tab."""
        for layout, count in (("here", 6), ("shared", 6), ("shared", 5)):
            with self.subTest(layout=layout, count=count):
                before = self.panes()
                plan = {
                    "mode": "dispatch",
                    "layout": layout,
                    "goal": "布局",
                    "language": "en",
                    "inputs": "仅模拟",
                    "deadline": "测试结束",
                    "source": "fixture",
                    "tasks": [
                        {
                            "agent": "teamfixture",
                            "role": "测试",
                            "goal": "x",
                            "scope": "只读",
                            "acceptance": "x",
                        }
                    ]
                    * count,
                }
                flags = ("-S", self.addr, "-s", self.session, "-b", self.host)
                self.assertGreaterEqual(self.cli("doctor", *flags)["room"]["shared"], 0)
                made = self.cli("create", *flags, plan=plan)
                columns = made["grid"]["columns"]
                blocks = [self.cli("launch", made["batch"], f"T-0{i + 1}")["block"] for i in range(count)]
                rects = {}

                def walk(node):
                    if "block_id" in node:
                        rects[node["block_id"]] = node["rect"]
                    else:
                        walk(node["split"]["before"])
                        walk(node["split"]["after"])

                for window in self.rex("session", "inspect", self.session, "--json")["windows"]:
                    for layer in window["layers"]:
                        walk(layer["layout"])
                width = 1 / (columns + (layout == "here"))
                for i, block in enumerate(blocks):
                    x, y, w, h = rects[block]
                    rows = len(range(i % columns, count, columns))
                    self.assertAlmostEqual(w, width, delta=0.02)
                    self.assertAlmostEqual(h, 1 / rows, delta=0.02)
                    self.assertAlmostEqual(x, (i % columns + (layout == "here")) * width, delta=0.02)
                    self.assertAlmostEqual(y, i // columns / rows, delta=0.02)
                self.rex_quiet("block", "close", "-s", self.session, *blocks)
                self.assertEqual(self.panes(), before)

    def rex_quiet(self, *args):
        subprocess.run(
            ["rex", "-S", self.addr, "--autostart=false", *args], env=self.env, timeout=10, check=True
        )

    def test_resume_after_interrupted_launch(self):
        """Both modes. The pane exists but the host died before recording it."""
        for mode, first, second in (("dispatch", "T-01", "T-02"), ("discussion", "D-01/M01", "D-01/M02")):
            with self.subTest(mode=mode):
                root = self.start("", "", mode=mode, layout="shared")
                block = self.cli("launch", root, first)["block"]
                shutil.rmtree(Path(root) / first / "r1")
                self.edit(root, first, ("block", "window", "ticket", "created"), state="launching")
                # The readable title only comes after the ID is recorded.
                name = f"{Path(root).name}-{first.replace('/', '-')}"
                self.rex_quiet("block", "rename", "-s", self.session, block, name)
                before, saved = self.panes(), (Path(root) / "batch.json").read_bytes()
                plans = [self.cli("resume", root) for _ in range(2)]
                self.assertEqual(plans[0], plans[1])
                self.assertEqual((self.panes(), (Path(root) / "batch.json").read_bytes()), (before, saved))
                self.assertEqual(plans[0]["tasks"][first]["action"], "adopt")
                self.assertEqual(plans[0]["tasks"][second]["action"], "wait")
                self.cli("launch", root, first, code=2)
                self.assertEqual(self.cli("adopt", root, first)["block"], block)
                self.assertEqual(self.cli("resume", root)["tasks"][first]["action"], "dispatch")
                self.cli("dispatch", root, first)
                self.go(root, second)
                result = self.cli("watch", root, "--all", "--timeout", "10")
                self.assertEqual(result["reason"], "complete")
                if mode == "discussion":
                    for mine, other in ((first, second), (second, first)):
                        ticket = (Path(root) / mine / "r1/task.md").read_text()
                        self.assertNotIn(other, ticket)
                for key in (first, second):
                    self.cli("mark", root, key, "accepted", "--note", "已核实")
                self.cli("archive", root, "--note", "已交付")
                self.assertTrue(self.cli("report", root)["complete"])
                for key in (first, second):
                    self.cli("close", root, key, "--released")
        self.assertEqual(self.panes(), {self.host})

    def test_worktrees_from_launch_to_cleaning_up(self):
        project = self.root / "project"
        project.mkdir()
        (project / "edit.txt").write_text("x")
        who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
            subprocess.run(["git", *who, "-C", str(project), *args], check=True, env=self.env)
        plan = {
            "mode": "dispatch",
            "layout": "shared",
            "worktrees": True,
            "goal": "x",
            "language": "en",
            "inputs": "x",
            "deadline": "x",
            "source": "fixture",
            "members": [{"agent": "teamfixture", "role": "测试"}] * 2,
            "tasks": [
                {"id": f"T-0{n}", "goal": "x", "scope": "x", "acceptance": "x", "writes": ["."], "reads": []}
                for n in (1, 2)
            ],
        }
        flags = ("-S", self.addr, "-s", self.session, "-b", self.host, "--project", str(project))
        self.assertIn("this machine", self.cli("create", *flags, plan=plan, code=2)["error"])
        with patch.dict(self.env, REX_SERVER=self.addr):
            made = self.cli("create", *flags[2:], plan=plan)
            root = made["batch"]
            self.assertEqual(made["overlaps"][0]["tasks"], ["T-01", "T-02"])
            for name in ("M01", "M02"):
                self.cli("launch", root, name)
                self.cli("probe", root, name, "--timeout", "3")
            # Both write the whole project and still run side by side.
            self.assertEqual(len(self.cli("schedule", root, "--apply")["dispatched"]), 2)
            self.cli("wait", root, "--timeout", "10")
            self.assertEqual(sorted(p.name for p in project.glob("T-*")), [])
            for ident in ("T-01", "T-02"):
                self.cli("mark", root, ident, "accepted", "--note", "x")
                self.assertEqual(self.cli("merge", root, ident)["merged"], [f"{ident}.txt"])
            self.assertEqual((project / "T-01.txt").stat().st_mode & 0o777, 0o644)
            self.cli("integrate", root, "--result", "passed", "--note", "x")
            self.assertIn("close the panes", self.cli("clean", root, code=2)["error"])
            for name in ("M01", "M02"):
                self.cli("probe", root, name, "--timeout", "3")
                self.cli("close", root, name, "--released")
            self.assertEqual(
                self.cli("clean", root), {"batch": root, "removed": ["M01", "M02"], "patches": []}
            )
        self.assertEqual(sorted(p.name for p in project.glob("T-*")), ["T-01.txt", "T-02.txt"])

    def test_pool_finishes_dependent_tasks_across_interruptions(self):
        """Two real panes, six tasks. Kill one scheduler and race two others along the way."""

        def item(ident, **fields):
            return {"id": ident, "goal": ident, "scope": "仅模拟", "acceptance": "有回执", **fields}

        plan = {
            "mode": "dispatch",
            "layout": "shared",
            "goal": "成员池",
            "language": "en",
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "members": [{"agent": "teamfixture", "role": "测试"}] * 2,
            "tasks": [
                item("T-01", writes=["api"], reads=[], eligible_members=["M01"]),
                item("T-02", depends_on=["T-01"], writes=["back"], reads=["api"], eligible_members=["M01"]),
                item("T-03", depends_on=["T-01"], writes=["front"], reads=["api"], eligible_members=["M02"]),
                item("T-04", review_of="T-02"),
                item("T-05", review_of="T-03"),
                item("T-06", depends_on=["T-02", "T-03"], writes=["tests"], reads=["back", "front"]),
            ],
        }
        flags = ("-S", self.addr, "-s", self.session, "-b", self.host)
        root = self.cli("create", *flags, plan=plan)["batch"]
        for name in ("M01", "M02"):
            self.cli("launch", root, name)
            self.cli("probe", root, name, "--timeout", "3")
        cmd = [sys.executable, str(CLI), "schedule", root, "--apply"]
        first = subprocess.Popen(cmd, env=self.env, cwd=self.root, stdout=subprocess.DEVNULL)
        path = Path(root) / "batch.json"
        while json.loads(path.read_text())["tasks"]["T-01"]["state"] == "planned" and first.poll() is None:
            time.sleep(0.002)
        first.kill()
        first.wait()
        delivered = []
        for _ in range(12):
            workers = [
                subprocess.Popen(cmd, env=self.env, cwd=self.root, stdout=subprocess.PIPE) for _ in range(2)
            ]
            for proc in workers:
                out = json.loads(proc.communicate(timeout=30)[0])
                self.assertEqual(out["errors"], {})
                delivered += [d["task"] for d in out["dispatched"]]
            if out["active"]:
                self.cli("wait", root, *out["active"], "--timeout", "5")
            # Reviews settle before the work they judge.
            for ident in ("T-01", "T-04", "T-05", "T-02", "T-03", "T-06"):
                state = json.loads(path.read_text())["tasks"][ident]["state"]
                if state == "review" and (ident not in ("T-02", "T-03") or self.reviewed(path, ident)):
                    self.cli("mark", root, ident, "accepted", "--note", "已核实")
            if all(t["state"] == "accepted" for t in json.loads(path.read_text())["tasks"].values()):
                break
        data = json.loads(path.read_text())
        self.assertEqual({t["state"] for t in data["tasks"].values()}, {"accepted"})
        self.assertEqual(len(delivered), len(set(delivered)))
        self.assertTrue({"T-02", "T-03", "T-04", "T-05", "T-06"} <= set(delivered))
        self.assertEqual(data["tasks"]["T-04"]["member"], "M02")
        self.assertEqual(data["tasks"]["T-05"]["member"], "M01")
        self.assertEqual({t["round"] for t in data["tasks"].values()}, {1})
        self.assertEqual(len(self.panes()), 3)
        for name in ("M01", "M02"):
            self.cli("close", root, name, "--released")
        self.assertEqual(self.panes(), {self.host})

    def test_replacement_finishes_the_work_of_a_member_that_exited(self):
        project = self.root / "project"
        project.mkdir()
        plan = {
            "mode": "dispatch",
            "layout": "tabs",
            "goal": "替补",
            "language": "en",
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "members": [{"agent": "teamfixture", "role": "测试"}] * 2,
            "tasks": [
                {"goal": "接手", "scope": "仅模拟", "acceptance": "有回执", "writes": ["."], "reads": []}
            ],
        }
        flags = ("-S", self.addr, "-s", self.session, "-b", self.host, "--project", str(project))
        root = self.cli("create", *flags, plan=plan)["batch"]
        self.cli("launch", root, "M01", "--arg=exit")
        self.cli("probe", root, "M01", "--timeout", "3")
        self.assertEqual(self.cli("schedule", root, "--apply")["dispatched"][0]["member"], "M01")
        self.cli("handover", root, "T-01", "--note", "过早交接", code=2)
        result = self.cli("watch", root, "--timeout", "12", code=1)
        self.assertEqual(result["alerts"]["T-01"][0]["code"], "gone")
        self.assertEqual(self.cli("resume", root)["tasks"]["T-01"]["action"], "handover")
        # Nobody has measured this CLI, so its pane closing proves nothing by itself.
        self.assertIn("--stopped", self.cli("handover", root, "T-01", "--note", "x", code=2)["error"])
        moved = self.cli("handover", root, "T-01", "--note", "进程已退出", "--stopped")
        self.assertEqual((moved["from"], moved["candidates"]), ("M01", ["M02"]))
        self.cli("launch", root, "M02")
        self.cli("probe", root, "M02", "--timeout", "3")
        self.assertEqual(self.cli("schedule", root, "--apply")["dispatched"][0]["round"], 2)
        self.assertIn("half.txt", (Path(root) / "members/M02/T-01/r2/task.md").read_text())
        self.assertEqual(self.cli("watch", root, "--timeout", "12")["reason"], "complete")
        self.cli("mark", root, "T-01", "accepted", "--note", "已核实")
        self.cli("integrate", root, "--result", "passed", "--note", "仅模拟")
        self.assertTrue(self.cli("report", root)["complete"])
        self.cli("close", root, "M02", "--released")
        self.assertEqual(self.panes(), {self.host})

    def reviewed(self, path, ident):
        tasks = json.loads(path.read_text())["tasks"].values()
        return all(t["state"] == "accepted" for t in tasks if t.get("review_of") == ident)

    def test_watch_wakes_for_receipt_permission_and_exit(self):
        root = self.start("slow", "ask", "exit")
        self.go(root, "T-01")
        result = self.cli("watch", root, "T-01", "--timeout", "12")
        self.assertEqual((result["reason"], result["events"]), ("complete", "active"))
        self.assertNotIn("ignored", result)
        task = json.loads((Path(root) / "batch.json").read_text())["tasks"]["T-01"]
        self.assertEqual({"ack", "progress"} & set(task), {"ack", "progress"})
        self.go(root, "T-02")
        result = self.cli("watch", root, "T-02", "--timeout", "12", code=1)
        self.assertEqual(result["alerts"]["T-02"][0]["code"], "waiting")
        self.go(root, "T-03")
        result = self.cli("watch", root, "T-03", "--timeout", "12", code=1)
        self.assertEqual(result["alerts"]["T-03"][0]["code"], "gone")
        self.assertIn("exit code 3", result["alerts"]["T-03"][0]["message"])
        before = self.panes()
        live = self.cli("status", root, "--live")["tasks"]
        self.assertEqual([live[k]["terminal"] for k in live], ["idle", "waiting", "gone"])
        self.assertEqual(self.panes(), before)
        steps = self.cli("resume", root)["tasks"]
        self.assertEqual([steps[k]["action"] for k in steps], ["review", "dialog", "inspect"])
        self.assertEqual(self.listeners(), [])

    def test_member_is_closed_before_it_got_a_ticket(self):
        root = self.start("")
        block = self.cli("launch", root, "T-01")["block"]
        self.assertIn(block, self.panes())
        self.cli("probe", root, "T-01", "--timeout", "3")
        self.cli("close", root, "T-01", "--released")
        self.assertNotIn(block, self.panes())
        self.assertEqual(self.cli("status", root)["tasks"]["T-01"]["state"], "dropped")
        self.cli("dispatch", root, "T-01", code=2)
        self.cli("archive", root, "--note", "取消")

    def test_member_out_of_quota_is_noticed_and_goes_on_in_the_same_round(self):
        root = self.start("stall")
        self.go(root, "T-01")
        result = self.cli("watch", root, "--timeout", "60", code=1, limit=70)
        self.assertEqual((result["reason"], result["triggered"]), ("attention", ["T-01"]))
        self.assertIn("idle", [a["code"] for a in result["alerts"]["T-01"]])
        self.assertLess(result["waited_seconds"], 50)
        # The user tops up and types in that pane.
        block = result["tasks"]["T-01"]["block"]
        for args in (
            ("send", "-s", self.session, "-b", block, "continue"),
            ("send-key", "-s", self.session, "-b", block, "enter"),
        ):
            subprocess.run(
                ["rex", "-S", self.addr, "--autostart=false", *args], env=self.env, timeout=10, check=True
            )
        result = self.cli("watch", root, "--timeout", "12")
        self.assertEqual((result["reason"], result["tasks"]["T-01"]["round"]), ("complete", 1))

    def test_watch_survives_a_lost_event_stream_and_termination(self):
        root = self.start("slow", "ask")
        cmd = [sys.executable, str(CLI), "watch", root, "--timeout", "12"]

        def watching():
            proc = subprocess.Popen(cmd, env=self.env, cwd=self.root, stdout=subprocess.PIPE, text=True)
            for _ in range(100):
                if self.listeners():
                    return proc
                time.sleep(0.05)
            self.fail("没有订阅事件")

        self.go(root, "T-01")
        proc = watching()
        subprocess.run(["pkill", "-f", f"{self.addr} events"], check=True)
        result = json.loads(proc.communicate(timeout=15)[0])
        self.assertEqual((result["reason"], result["events"]), ("receipt", "lost"))
        self.cli("mark", root, "T-01", "accepted", "--note", "已核实")
        cmd.append("--receipts")
        self.go(root, "T-02")
        proc = watching()
        proc.terminate()
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 128 + 15)
        self.assertEqual(self.listeners(), [])


if __name__ == "__main__":
    unittest.main()
