import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/rex-team/scripts"))
import batch
import monitor
import rex_team
import style
import terminal

STYLES = json.loads((Path(__file__).parent / "fixtures/styles.json").read_text(encoding="utf-8"))
SCREENS = json.loads((Path(__file__).parent / "fixtures/screens.json").read_text(encoding="utf-8"))


HINTS = {
    "codex": "Ask Codex to do anything",
    "opencode": 'Ask anything… "Fix a TODO in the codebase"',
    "agy": "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)",
}


class FakeRex:
    session = "session:fixture"
    submit = True

    def __init__(self, root):
        self.fg = {"pid": 12, "name": "codex", "cwd": str(root)}
        self.rows = {
            "block:host": {
                "block_id": "block:host",
                "window_id": "window:host",
                "creator_name": "com.superlogical.terminal",
            }
        }
        self.commands = []
        self.screen_text = "❯"
        self.records = []
        self.active = True
        self.exited = None
        self.paste = self.enter = True
        self.colours = None

    def blocks(self):
        return self.rows.copy()

    target = terminal.Rex.target

    def size(self, block):
        return 167, 53

    def tab_size(self, block=None):
        return 167, 53

    def pane_size(self, block):
        return self.size(block)

    def styled(self, block):
        return self.colours

    def json(self, *args):
        self.commands.append(args)
        self.rows["block:new"] = {
            "block_id": "block:new",
            "window_id": "window:host",
            "label": args[args.index("--label") + 1],
            "creator_name": "com.superlogical.terminal",
        }
        return {"block_ids": ["block:new"], "anchor_id": "block:host"}

    def call(self, block, method):
        if method == "process":
            return {"foreground": self.fg, "last_exit": self.exited}
        if method == "program_status":
            return {"records": self.records}
        raise AssertionError(method)

    def screen(self, block):
        return self.screen_text, self.active

    def run(self, *args):
        if args[:2] == ("block", "rename"):
            self.rows[args[-2]]["label"] = args[-1]
            return ""  # Cosmetic, so not among the commands that reach a member.
        self.commands.append(args)
        if args[:2] == ("block", "close"):
            del self.rows[args[-1]]
        if args[0] == "send" and self.paste:
            self.screen_text += " " + args[-1]
        if args[0] == "send-key" and args[-1] == "enter" and self.enter:
            self.screen_text = "❯"


class HostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        base = patch.object(batch, "BASE", self.project / "state")
        base.start()
        self.addCleanup(base.stop)
        still = patch.object(terminal, "STILL", 0)
        still.start()
        self.addCleanup(still.stop)
        self.rex = FakeRex(self.project)
        self.ident = "T-01"
        self.plan = {
            "mode": "dispatch",
            "layout": "here",
            "language": "en",
            "access": "trust",
            "source": "用户指定",
            "goal": "验证",
            "inputs": "仅查看指定文件",
            "deadline": "15 分钟",
            "tasks": [
                {"agent": "codex", "role": "复现", "goal": "复现", "scope": "只读", "acceptance": "有证据"}
            ],
        }

    def create(self, launch=True):
        self.data = batch.prepare(self.plan, self.project, "block:host")
        self.data.update(host="block:host", session=self.rex.session, server=None, original_label="project")
        self.root = batch.create(self.data)
        self.args = self.rex, self.root, self.data, self.ident
        self.task = self.data["tasks"][self.ident]
        if launch:
            terminal.launch(*self.args, [], False)

    def probe(self, trust=True):
        return terminal.probe(*self.args, trust, False)["state"]

    def send(self):
        return terminal.dispatch(*self.args, None)

    def reply(self, state="done"):
        folder, key = batch.paths(self.root, self.ident, self.task)
        path = folder / "reply.md"
        path.write_text(f"{state} 已核实\nKEY {key}\nBLOCK block:new\n\n关键证据")
        return path

    def collect(self):
        monitor.collect(self.root, self.ident, self.task)

    def dialog(self, cursor=True):
        self.rex.records = [{"state": "blocked"}]
        self.rex.screen_text = f"Do you trust the contents of this directory?\n{self.project}\n" + (
            "❯ 1. Yes, I trust this folder\n2. No, exit"
            if cursor
            else "1. Yes, I trust this folder\n❯ 2. No, exit"
        )

    def test_minimum_and_layout(self):
        with self.assertRaises(ValueError):
            batch.prepare(self.plan, self.project, None)
        self.plan["mode"] = "discussion"
        with self.assertRaises(ValueError):
            self.create()
        self.plan["tasks"] *= 2
        self.ident = "D-01/M01"
        self.create()
        self.assertIn("D-01/M02", self.data["tasks"])
        self.assertIn(str(self.root / self.ident), self.rex.commands[0])
        self.assertNotIn(str(self.root / "D-01"), self.rex.commands[0])
        self.send()
        self.reply()
        self.collect()
        batch.revise(self.root, self.data, self.ident, "反例")
        self.assertEqual(self.task["limit"], 200)
        self.rex.screen_text = "❯"
        self.send()
        self.reply()
        self.collect()
        with self.assertRaises(ValueError):
            batch.revise(self.root, self.data, self.ident, "三轮")

    def test_private_files_target_and_ticket(self):
        self.create()
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.task["block"], "block:new")
        self.assertEqual(self.rex.commands[0][:5], ("split", "-s", "session:fixture", "-b", "block:host"))
        path, key = batch.verify_ticket(self.root, self.ident, self.task)
        text = path.read_text()
        for piece in [
            key,
            "BLOCK block:new",
            "reply.tmp",
            "reply.md",
            "Never approve anything on behalf of the user",
            "login credentials",
            "复现",
            "有证据",
        ]:
            self.assertIn(piece, text)
        path.write_text("changed")
        with self.assertRaises(ValueError):
            self.send()

    def test_no_blind_retries(self):
        self.create(launch=False)
        with (
            patch.object(self.rex, "json", side_effect=subprocess.TimeoutExpired("rex", 10)),
            self.assertRaises(subprocess.TimeoutExpired),
        ):
            terminal.launch(*self.args, [], False)
        with self.assertRaises(ValueError):
            terminal.launch(*self.args, [], False)
        with batch.locked(self.root) as (_, data):
            self.assertEqual(data["tasks"][self.ident]["state"], "launching")

    def test_empty_records_done_and_owner(self):
        self.create()
        for records in [
            [],
            [{"state": "done"}],
            [{"state": "idle"}],
            [{"state": "error", "owner": {"name": "old", "pid": 12}}],
        ]:
            self.rex.records = records
            self.assertEqual(self.probe(), "ready")
        self.rex.records = [{"state": "idle"}, {"state": "blocked"}]
        self.assertEqual(self.probe(), "blocked")
        self.rex.records = [{"state": "working"}]
        self.assertEqual(self.probe(), "starting")
        self.rex.exited = {"status": 1}
        self.assertEqual(self.probe(), "failed")

    def test_other_prompts_do_not_send_keys(self):
        self.create()
        self.dialog()
        old = self.rex.screen_text
        # Without a live report, a dialog on the primary screen may be history.
        self.rex.active, self.rex.records = False, []
        self.assertEqual(self.probe(), "blocked")
        self.rex.active = True
        for records in ([], [{"state": "blocked", "kind": "permission"}]):
            self.rex.records = records
            for screen in (
                old + "\nAllow this command?\n❯ No",
                old + "\n\nAllow this command?\n❯ No",
                "❯ Trust settings overview\naccept suggestion",
                old + "\n❯",
                "Trusted directories",
                "Allow this command to run?\n❯ 1. Yes, trust it\n2. No",
            ):
                self.rex.screen_text = screen
                self.probe()
        self.dialog()
        self.assertEqual(self.probe(False), "blocked")
        for kind in ("auth", "question"):
            self.rex.records = [{"state": "blocked", "kind": kind}]
            self.assertEqual(self.probe(), "blocked")
        self.assertEqual(len(self.rex.commands), 1)

    @patch("terminal.time.sleep")
    def test_trust_presses_once_per_screen(self, _):
        self.create()
        self.rex.enter = False
        self.dialog(False)
        for _ in range(3):
            self.assertEqual(self.probe(), "starting")
        self.dialog()
        for _ in range(3):
            self.assertEqual(self.probe(), "starting")
        self.assertEqual([c[-1] for c in self.rex.commands[1:]], ["up", "enter"])
        # A second, different trust dialog is accepted too.
        self.rex.screen_text = "Trust this workspace?\n❯ Trust and continue\nQuit"
        self.probe()
        self.assertEqual(len(self.rex.commands), 4)
        self.rex.records = [{"state": "idle"}]
        self.rex.screen_text += "\n❯"
        self.assertEqual(self.probe(), "ready")

    def test_trust_dialog_is_left_to_the_user_unless_allowed(self):
        for access in ("ask", None):
            with self.subTest(access=access):
                self.plan["access"] = access
                if access is None:
                    del self.plan["access"]
                self.rex = FakeRex(self.project)
                self.create()
                self.assertEqual(self.data["access"], "ask")
                self.dialog()
                result = terminal.probe(*self.args, True, False)
                self.assertEqual(result["state"], "blocked")
                self.assertIn("the user has to answer", result["reason"])
                self.assertEqual((len(self.rex.commands), self.task["trust_actions"]), (1, []))
        # A batch from before the choice existed is treated the same.
        del self.data["access"]
        self.assertEqual(self.probe(), "blocked")
        self.assertEqual(len(self.rex.commands), 1)
        # Once the user has answered, the member goes on as usual.
        self.rex.screen_text, self.rex.records = "❯", [{"state": "idle"}]
        self.assertEqual(self.probe(), "ready")

    def test_trust_dialog_of_another_folder_is_left_to_the_user(self):
        with tempfile.TemporaryDirectory() as other:
            self.plan["tasks"][0]["project"] = other
            self.create()
            self.rex.fg["cwd"] = other
            self.dialog()
            self.assertEqual(self.probe(), "blocked")
        self.assertEqual(len(self.rex.commands), 1)

    def test_known_clis_are_written_in_lower_case(self):
        for agent in ("OpenCode", "PI", "Codex"):
            self.plan["tasks"][0]["agent"] = agent
            with self.assertRaisesRegex(ValueError, "in lower case"):
                self.create()

    def test_unknown_access_is_refused(self):
        for access in ("all", "", None, True, ["full"]):
            with self.subTest(access=access), self.assertRaisesRegex(ValueError, "access must be"):
                batch.prepare({**self.plan, "access": access}, self.project, "block:host")

    def test_trust_requires_stable_screen_and_matching_status(self):
        self.create()
        self.dialog()
        self.rex.records = [{"state": "idle"}]
        self.assertEqual(self.probe(), "blocked")
        self.dialog()
        with patch.object(self.rex, "screen", side_effect=[(self.rex.screen_text, True), ("Login", True)]):
            self.assertEqual(self.probe(), "starting")
        self.assertEqual(len(self.rex.commands), 1)

    def settle(self, screens, timeout=5):
        """Probe until ready while the CLI walks through these screens. The last one stays."""
        self.rex = FakeRex(self.project)
        self.create()
        seen = []

        def screen(block):
            seen.append(block)
            text, records = screens[min(len(seen), len(screens)) - 1]
            self.rex.records = records
            return text, True

        args = SimpleNamespace(batch=self.root, task=self.ident, timeout=timeout, no_trust=False, show=False)
        with (
            patch.object(terminal, "Rex", return_value=self.rex),
            patch.object(self.rex, "screen", side_effect=screen),
            patch.object(rex_team.time, "sleep"),
        ):
            return rex_team.probe_until_ready(args), len(seen)

    def test_startup_login_that_passes_by_itself(self):
        # Captured from Antigravity 1.6.4, which reports a login while it signs in on its own.
        signing_in = (
            "      ▄▀▀▄\n ▄▀▀      ▀▀▄\n\n"
            " Welcome to the Antigravity CLI. You are currently not signed in.\n\n"
            " ⣽  Signing in...\n ◌ AUTH  G4 Neon (High)  ~/project \n v1.6.4 "
        )
        idle = [{"state": "idle"}]
        for record in ({"state": "blocked"}, {"state": "blocked", "kind": "auth"}):
            with self.subTest(record=record):
                login = signing_in, [record]
                result, looks = self.settle([login, login, login, ("❯", idle)])
                self.assertEqual(result["state"], "ready")
                self.assertEqual(looks, 4)
                # One that never finishes is still handed to the user when time is up.
                result, looks = self.settle([login], timeout=0.05)
                self.assertEqual((result["state"], result["reason"]), ("blocked", "waiting for the user"))
                self.assertGreater(looks, 1)
                self.assertNotIn("settling", result)
                # A login page that stands still needs the user, so there is nothing to wait for.
                still = signing_in.replace("⣽  Signing in...", "Press Enter to sign in"), [record]
                result, looks = self.settle([still, ("❯", idle)])
                self.assertEqual((result["state"], looks), ("blocked", 1))
        self.assertEqual([c for c in self.rex.commands if c[0].startswith("send")], [])

    def test_spinner_does_not_excuse_a_dialog_after_startup(self):
        self.create()
        self.data["tasks"][self.ident]["round"] = 2
        self.assertFalse(terminal.starting_up(self.data, self.task))
        self.rex.screen_text = "⣽  Signing in..."
        self.rex.records = [{"state": "blocked"}]
        with patch.object(terminal, "verify_ticket"):
            result = terminal.probe(*self.args, True, False)
        self.assertEqual(result["state"], "blocked")
        self.assertNotIn("settling", result)

    def test_captured_screens(self):
        message = "[rex-task] B-s7drj50x/T-0{}/r1 请读取并执行工单，按约定写回执 " + (
            "/home/user/.local/state/rex-team/B-s7drj50x/T-0{}/r1/task.md"
        )
        keys = {"claude": "down", "codex": "enter", "agy": "enter", "grok": "y"}
        for i, (agent, screens) in enumerate(SCREENS.items(), 1):
            for name, text in screens.items():
                with self.subTest(agent=agent, screen=name):
                    if name.startswith("trust"):
                        blocked = [{"state": "blocked", "kind": "permission"}]
                        result = terminal.classify(text, blocked, agent, False)
                        self.assertEqual(result, ("blocked", keys[agent]))
                    elif name in ("idle", "narrow", "half", "finished"):
                        for records in ([{"state": "idle"}], [{"state": "done"}], []):
                            result = terminal.classify(text, records, agent, False)
                            self.assertEqual(result[0], "ready")
                    elif name.startswith("busy"):
                        # No status report here, so the empty box alone would look ready.
                        self.assertEqual(terminal.composer(text, agent), "")
                        self.assertEqual(
                            terminal.classify(text, [], agent, True), ("starting", terminal.BUSY)
                        )
                    elif name.startswith("leftover"):
                        self.assertEqual(
                            terminal.classify(text, [], agent, True), ("starting", terminal.LEFTOVER)
                        )
                    else:
                        self.assertEqual(
                            terminal.classify(text, [{"state": "idle"}], agent, True)[0], "starting"
                        )
                        box = terminal.composer(text, agent)
                        self.assertEqual(terminal.squash(box), terminal.squash(message.format(i, i)))
        moved = SCREENS["claude"]["trust"].replace("❯ No", "  No").replace("  Yes", "❯ Yes")
        self.assertEqual(terminal.trust_dialog(moved)[0], "enter")

    def test_message_forbids_renaming_the_session_before_the_ticket_is_read(self):
        message = terminal.ticket_message(Path("/tmp/B-1/T-01/r1/task.md"), "B-1/T-01/r1")
        self.assertTrue(message.startswith("[rex-task] B-1/T-01/r1 Do not rename the session"))
        self.assertTrue(message.endswith(" /tmp/B-1/T-01/r1/task.md"))
        self.assertNotIn("\n", message)

    def test_unsent_text_is_never_ready(self):
        edits = {
            "claude": ("\n❯\n", "\n❯ 用户草稿\n"),
            "codex": ("Ask Codex to do anything", "用户草稿"),
            "opencode": ("Ask anything…", "用户草稿"),
            "agy": ("> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)", "> 用户草稿"),
            "pi": ("\n >\n", "\n > 用户草稿\n"),
            "grok": ("│ ❯     ", "│ ❯ 草稿"),
        }
        for agent, (old, new) in edits.items():
            with self.subTest(agent=agent):
                text = SCREENS[agent]["idle"]
                self.assertEqual(text.count(old), 1)
                result = terminal.classify(text.replace(old, new), [{"state": "idle"}], agent, True)
                self.assertEqual(result, ("starting", terminal.UNREADABLE))

    def look(self, agent, colours):
        """What a member with this coloured screen is taken for."""
        self.rex.colours, self.rex.fg["name"] = colours, agent
        self.rex.screen_text = style.mark(colours)[0]
        self.rex.records = [{"state": "idle"}]
        task = {**self.task, "agent": agent}
        task.pop("pid", None)
        return terminal.observe(self.rex, task)["state"]

    def test_colour_separates_hints_from_drafts(self):
        """Screens of the real CLIs, each empty and with Try "pytest" typed into it."""
        self.create()
        for agent, screens in STYLES.items():
            with self.subTest(agent=agent):
                self.assertEqual(self.look(agent, screens["idle"]), "ready")
                self.assertEqual(terminal.composer(self.rex.screen_text, agent), HINTS.get(agent, ""))
                self.assertEqual(self.look(agent, screens["draft"]), "starting")
                self.assertEqual(terminal.composer(self.rex.screen_text, agent), 'Try "pytest"')

    def test_faint_hint_needs_no_known_wording(self):
        self.create()
        for agent, state in (("codex", "ready"), ("agy", "ready"), ("opencode", "starting")):
            with self.subTest(agent=agent):
                text = STYLES[agent]["idle"].replace(HINTS[agent], "Describe a task")
                self.assertIn("Describe a task", text)
                # OpenCode draws plain grey, which could be a theme's normal colour.
                self.assertEqual(self.look(agent, text), state)

    def test_known_wording_in_normal_colour_is_a_draft(self):
        self.create()
        for agent in ("codex", "agy", "opencode"):
            with self.subTest(agent=agent):
                text = STYLES[agent]["draft"].replace('Try "pytest"', HINTS[agent])
                self.assertEqual(self.look(agent, text), "starting")

    def test_cursor_on_the_first_letter_of_a_hint(self):
        self.create()
        rule = "─" * 20
        box = f"{rule}\n❯\xa0{{}}\n{rule}"
        hint = box.format('\x1b[7mT\x1b[0m\x1b[2mry "fix lint errors"\x1b[0m')
        self.assertEqual(self.look("claude", hint), "ready")
        self.assertEqual(self.look("claude", box.format("\x1b[7mx\x1b[0m")), "starting")
        self.assertEqual(self.look("claude", box.format('\x1b[7mT\x1b[0mry "pytest"')), "starting")

    def test_example_prompt_without_colours_needs_a_person(self):
        self.create()
        text = SCREENS["claude"]["idle"].replace("\n❯\n", '\n❯ Try "pytest"\n')
        result = terminal.classify(text, [{"state": "idle"}], "claude", True)
        self.assertEqual(result, ("starting", terminal.UNREADABLE))

    def test_unreadable_colours_are_ignored(self):
        self.assertIsNone(style.mark("a\x1b[5;5Hb"))
        self.assertIsNone(style.mark("a\x1bXb"))
        self.assertEqual(style.mark("a\x1b[2Cb\r\n\x1b[90mc>\x1b[39md")[1], f"a  b\n{style.FAINT}>d")
        self.assertEqual(style.mark("\x1b[38;5;244mx\x1b[0my")[1], f"{style.GREY}y")
        self.assertEqual(style.mark("\x1b[2;48;5;236mx\x1b[22my")[1], f"{style.FAINT}y")

    def test_screen_must_stand_still_without_a_status(self):
        self.create()
        for second, state in (("✽ 处理中 2s\n❯", "starting"), ("✻ 处理中 1s\n❯", "ready")):
            with (
                self.subTest(second=second),
                patch.object(self.rex, "screen", side_effect=[("✻ 处理中 1s\n❯", True), (second, True)]),
            ):
                self.assertEqual(self.probe(), state)
        self.assertFalse(terminal.moving("⠁ a ⠈", "  a ⠂"))

    def unreadable(self):
        self.create()
        self.rex.submit = False
        self.rex.records = [{"state": "idle"}]
        self.rex.screen_text = "▸"
        return terminal.probe(*self.args, False, True)["fingerprint"]

    def press(self, act):
        real = self.rex.run

        def run(*args):
            if args[0] == "send-key":
                self.rex.commands.append(args)
                act()
            else:
                real(*args)

        return patch.object(self.rex, "run", side_effect=run)

    @patch("terminal.time.sleep")
    @patch("terminal.time.monotonic", side_effect=itertools.count())
    def test_vouched_box_is_submitted_without_reading_it(self, *_):
        seen = self.unreadable()

        def work():
            # The ticket stays visible in the conversation.
            self.rex.screen_text += "\n▸"
            self.rex.records = [{"state": "working"}]

        with self.press(work):
            terminal.dispatch(*self.args, seen)
        self.assertEqual(self.task["state"], "sent")
        self.assertEqual([c[0] for c in self.rex.commands[1:]], ["send", "send-key"])

    @patch("terminal.time.sleep")
    @patch("terminal.time.monotonic", side_effect=itertools.count())
    def test_vouched_box_without_signs_of_work_stays_open(self, *_):
        seen = self.unreadable()
        with self.press(lambda: None), self.assertRaisesRegex(ValueError, "cannot tell"):
            terminal.dispatch(*self.args, seen)
        self.assertEqual(self.task["state"], "sending")
        with self.assertRaisesRegex(ValueError, "check it again"):
            terminal.dispatch(*self.args, seen)
        folder = batch.paths(self.root, self.ident, self.task)[0]
        seen = terminal.probe(*self.args, False, True)["fingerprint"]
        with self.press(lambda: (folder / "ack.json").write_text("{}")):
            terminal.dispatch(*self.args, seen)
        self.assertEqual(self.task["state"], "sent")
        self.assertEqual(sum(c[0] == "send" for c in self.rex.commands), 1)

    def test_draft_that_resembles_a_hint_or_answer_is_kept(self):
        for draft in (
            "Ask Codex",
            "Ask Codex to do anything else",
            "Auto mode: explain",
            "7501",
            "rex 1.0.1",
        ):
            with self.subTest(draft=draft):
                text = SCREENS["codex"]["idle"].replace("Ask Codex to do anything", draft)
                self.assertEqual(
                    terminal.classify(text, [], "codex", True), ("starting", terminal.UNREADABLE)
                )

    @patch("terminal.time.sleep")
    def test_leftover_answer_is_cleared_only_while_starting(self, _):
        self.plan["tasks"][0]["agent"] = "grok"
        self.rex.fg["name"] = "grok"
        self.create()
        self.rex.screen_text = SCREENS["grok"]["leftover"]
        with self.assertRaisesRegex(ValueError, terminal.LEFTOVER):
            self.send()
        for _ in range(5):
            self.assertEqual(self.probe(), "starting")
        keys = [c for c in self.rex.commands if c[0] == "send-key"]
        self.assertEqual(
            [c[:6] for c in keys], [("send-key", "-s", self.rex.session, "-b", "block:new", "backspace")] * 3
        )
        self.assertEqual({k for c in keys for k in c[5:]}, {"backspace"})
        self.rex.screen_text = SCREENS["grok"]["narrow"]
        self.assertEqual(self.probe(), "ready")
        self.send()
        # Work has begun, so the box now belongs to the member or the user.
        self.task["cleared"] = 0
        self.rex.screen_text = SCREENS["grok"]["leftover"]
        self.probe()
        self.assertEqual(sum(c[-1] == "backspace" for c in self.rex.commands), 3)

    @patch("terminal.time.sleep")
    def test_first_empty_grok_box_is_cleared_once(self, _):
        """Its welcome page can hide text that would end up in front of the ticket."""
        self.plan["tasks"][0]["agent"] = "grok"
        self.rex.fg["name"] = "grok"
        self.create()
        self.rex.screen_text = SCREENS["grok"]["half"]
        self.assertEqual([self.probe() for _ in range(3)], ["starting", "ready", "ready"])
        self.assertEqual(sum(c[-1] == "backspace" for c in self.rex.commands), 1)

    def test_other_boxes_are_never_cleared(self):
        self.create()
        self.assertEqual([self.probe() for _ in range(2)], ["ready", "ready"])
        self.assertFalse([c for c in self.rex.commands if c[0] == "send-key"])

    def test_reply_blocks_a_retry_of_the_same_ticket(self):
        """The first attempt stopped before Enter, yet the member answered in the meantime."""
        self.create()
        self.rex.submit = False
        folder, key = batch.paths(self.root, self.ident, self.task)
        self.rex.screen_text = "❯ " + terminal.ticket_message(folder / "task.md", key)
        self.task["state"] = "sending"
        self.reply()
        before = list(self.rex.commands)
        with self.assertRaisesRegex(ValueError, "do not send again"):
            self.send()
        self.assertEqual(self.rex.commands, before)
        self.collect()
        self.assertEqual(self.task["state"], "review")

    def test_foreground_exec_during_capture_is_not_ready(self):
        self.create()
        wrapper = {**self.rex.fg, "name": "node", "script": "/bin/codex.js"}
        self.rex.records = [{"state": "blocked", "kind": "permission", "owner": self.rex.fg}]
        with patch.object(terminal, "identity", side_effect=[wrapper, self.rex.fg]):
            self.assertEqual(self.probe(), "starting")
        self.assertEqual(self.probe(), "blocked")
        self.assertEqual(len(self.rex.commands), 1)

    def test_status_reported_while_reading_screen_wins_over_empty_prompt(self):
        self.create()

        def report_permission(block):
            self.rex.records = [{"state": "blocked", "kind": "permission"}]
            return "❯", True

        with patch.object(self.rex, "screen", side_effect=report_permission), self.assertRaises(ValueError):
            self.send()
        self.assertEqual(len(self.rex.commands), 1)

    def test_special_prompt_confirmation_is_bound_to_screen(self):
        self.create()
        self.rex.screen_text = "❯ suggestion\naccept suggestion"
        snapshot = terminal.probe(*self.args, False, True)
        self.rex.screen_text = "❯ other text"
        with self.assertRaises(ValueError):
            terminal.dispatch(*self.args, snapshot["fingerprint"])
        self.assertEqual(len(self.rex.commands), 1)

    def test_capability_detection_and_active_screen(self):
        with patch("terminal.shutil.which", return_value="rex"):
            rex = terminal.Rex(session=self.rex.session)

        def describe(*args):
            return {"name": args[2].split(".")[-1], "args_schema": {"properties": {"area": {}}}}

        with (
            patch.object(rex, "run", return_value="--submit"),
            patch.object(rex, "json", side_effect=describe),
            patch.object(rex, "call", return_value={"content": "❯"}) as call,
        ):
            self.assertTrue(rex.submit)
            self.assertEqual(rex.screen("block:fixture"), ("❯", True))
            self.assertIn('"tag": "active"', call.call_args.args[-1])

    def test_reuse_never_trusts_or_closes(self):
        self.plan["tasks"][0]["reuse"] = "block:existing"
        self.rex.rows["block:existing"] = dict(self.rex.rows["block:host"], block_id="block:existing")
        self.create()
        self.dialog()
        self.assertEqual(self.probe(True), "blocked")
        self.task["state"] = "accepted"
        with self.assertRaises(ValueError):
            terminal.close(*self.args, None)
        self.assertFalse(self.rex.commands)

    def test_dispatch_refuses_changed_foreground_or_input(self):
        self.create()
        self.probe()
        for k, v in [("pid", 25), ("name", "bash"), ("cwd", "/")]:
            with patch.dict(self.rex.fg, {k: v}), self.assertRaises(ValueError):
                self.send()
        self.rex.screen_text = "❯ unsaved"
        with self.assertRaises(ValueError):
            self.send()
        self.rex.rows["block:new"]["window_id"] = "window:other"
        self.assertEqual(self.probe(), "failed")
        self.assertEqual(len(self.rex.commands), 1)

    def test_atomic_submit_and_no_replay(self):
        self.create()
        self.send()
        self.assertEqual(
            self.rex.commands[1][:6], ("send", "-s", self.rex.session, "-b", "block:new", "--submit")
        )
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(len(self.rex.commands), 2)

    @patch("terminal.time.sleep")
    @patch("terminal.time.monotonic", side_effect=itertools.count())
    def test_legacy_paste_unconfirmed(self, *_):
        self.create()
        self.rex.submit = self.rex.paste = False
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.task["state"], "sending")
        self.assertEqual(len(self.rex.commands), 2)
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(len(self.rex.commands), 2)

    @patch("terminal.time.sleep")
    @patch("terminal.time.monotonic", side_effect=itertools.count())
    def test_swallowed_enter_resumes_without_retyping(self, *_):
        self.create()
        self.rex.submit = self.rex.enter = False
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.task["state"], "sending")
        self.rex.enter = True
        self.send()
        self.assertEqual(self.task["state"], "sent")
        self.assertEqual(sum(c[0] == "send" for c in self.rex.commands), 1)

    @patch("terminal.time.sleep")
    def test_legacy_paste_confirmed(self, _):
        self.create()
        self.rex.submit = False
        self.send()
        self.assertEqual(
            self.rex.commands[-1], ("send-key", "-s", self.rex.session, "-b", "block:new", "enter")
        )

    def test_pending_wrong_identity_and_changed_receipt(self):
        self.create()
        self.send()
        self.assertEqual(monitor.wait(self.root, 0)["pending"], [self.ident])
        path = self.reply()
        path.write_text(path.read_text().replace("r1", "r2"))
        with self.assertRaises(ValueError):
            self.collect()
        self.reply()
        self.collect()
        self.assertEqual(self.task["state"], "review")
        path.write_text(path.read_text() + "changed")
        with self.assertRaises(ValueError):
            self.collect()

    def test_bad_receipt_does_not_hide_other_members(self):
        self.plan["tasks"] *= 2
        self.create()
        self.send()
        self.reply().write_text("wrong format")
        other = self.data["tasks"]["T-02"]
        other.update(block="block:other")
        batch.render(self.root, self.data, "T-02")
        other["state"] = "sent"
        batch.save(self.root, self.data)
        folder, key = batch.paths(self.root, "T-02", other)
        (folder / "reply.md").write_text(f"done ok\nKEY {key}\nBLOCK block:other\n\nevidence")
        result = monitor.wait(self.root, 0)
        self.assertIn("T-01", result["errors"])
        self.assertEqual(result["tasks"]["T-02"]["state"], "review")

    def test_link_rejection(self):
        self.create()
        self.send()
        folder, _ = batch.paths(self.root, self.ident, self.task)
        (folder / "reply.md").symlink_to(self.root / "index.md")
        with self.assertRaises(OSError):
            self.collect()
        folder.rename(folder.with_name("previous"))
        folder.symlink_to(folder.with_name("previous"))
        with self.assertRaises(ValueError):
            self.collect()

    def test_revision_budgets_and_history(self):
        self.create()
        for index, state in enumerate(("blocked", "failed", "done", "done")):
            self.rex.screen_text = "❯"
            self.send()
            original = self.reply(state)
            self.collect()
            if index < 3:
                batch.revise(self.root, self.data, self.ident, "核对新证据")
                self.assertEqual(self.task["state"], "prepared")
                self.assertTrue(original.is_file())
        with self.assertRaises(ValueError):
            batch.revise(self.root, self.data, self.ident, "超出预算")

    def test_member_that_never_got_a_ticket_can_be_closed(self):
        self.create()
        for text, records in (("❯ a draft", []), ("❯", [{"state": "working"}])):
            self.rex.screen_text, self.rex.records = text, records
            with self.assertRaisesRegex(ValueError, "not ready"):
                terminal.close(*self.args, None)
        self.dialog()
        with self.assertRaisesRegex(ValueError, "not ready"):
            terminal.close(*self.args, None)
        self.assertEqual((self.task["state"], "block:new" in self.rex.rows), ("prepared", True))
        self.rex.screen_text, self.rex.records = "❯", []
        self.assertEqual(terminal.close(*self.args, None), {"closed": "block:new"})
        self.assertEqual((self.task["state"], self.task["closed"]), ("dropped", True))
        for again in (terminal.close, terminal.dispatch):
            with self.assertRaises(ValueError):
                again(*self.args, None)
        self.assertEqual(monitor.wait(self.root, 0)["pending"], [])

    def test_member_with_a_ticket_out_cannot_be_closed(self):
        for state in ("sending", "sent", "received", "pending", "review", "failed", "blocked"):
            with self.subTest(state=state):
                self.rex = FakeRex(self.project)
                self.create()
                self.probe()
                self.task["state"] = state
                with self.assertRaisesRegex(ValueError, "can be closed"):
                    terminal.close(*self.args, None)
        # The next round of a task that was sent before is not a fresh start either.
        self.task.update(state="prepared", round=2)
        with self.assertRaisesRegex(ValueError, "can be closed"):
            terminal.close(*self.args, None)
        self.assertIn("block:new", self.rex.rows)

    def test_close_requires_acceptance_and_idle(self):
        self.create()
        self.send()
        with self.assertRaises(ValueError):
            terminal.close(*self.args, None)
        self.task["state"] = "accepted"
        self.rex.records = [{"state": "working"}]
        with self.assertRaises(ValueError):
            terminal.close(*self.args, None)
        self.rex.records = [{"state": "done"}]
        self.rex.screen_text = "❯"
        terminal.close(*self.args, None)
        self.assertEqual(set(self.rex.rows), {"block:host"})

    def test_doctor_does_not_assume_inherited_identity(self):
        with (
            patch("terminal.shutil.which", return_value="rex"),
            patch.dict(os.environ, {"REX_BLOCK": "other"}),
        ):
            rex = terminal.Rex()
        with (
            patch.object(rex, "run", return_value="rex 1.0.1"),
            patch.object(rex, "json", return_value={"sessions": []}),
        ):
            self.assertNotIn("anchor", rex.doctor(None))
            with self.assertRaises(ValueError):
                rex.doctor("block:host")


if __name__ == "__main__":
    unittest.main()
