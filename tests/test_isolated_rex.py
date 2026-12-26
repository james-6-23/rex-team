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

CLI = Path(__file__).resolve().parents[1] / "skills/rex-team/scripts/rex_team.py"
FIXTURE = r"""
import sys
from pathlib import Path
if len(sys.argv) > 1:
    print("\x1b]7501;app=teamfixture:state=" + sys.argv[1] + "\x1b\\", end="", flush=True)
while True:
    message = input("❯ ")
    _, key, rest = message.split(" ", 2)
    task = Path(rest.split(" ", 1)[1])
    block = task.read_text().split("完整 block 为 " + chr(96))[1].split(chr(96))[0]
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

    def cli(self, *args, plan=None, code=0):
        p = subprocess.run(
            [sys.executable, str(CLI), *args],
            env=self.env,
            cwd=self.root,
            input=json.dumps(plan),
            capture_output=True,
            text=True,
            timeout=15,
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
            "inputs": "共享材料",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {"agent": "teamfixture", "goal": goal, "scope": "只读", "acceptance": "有回执"}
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
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [{"agent": "teamfixture", "goal": "独立工作", "scope": "只读", "acceptance": "有回执"}],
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
            "inputs": "仅模拟",
            "deadline": "测试结束",
            "source": "fixture",
            "tasks": [
                {"agent": "teamfixture", "goal": goal, "scope": "只读", "acceptance": "核对状态"}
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
