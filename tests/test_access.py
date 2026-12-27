"""Which options a member may start with at each access level."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/rex-team/scripts"))
import access
import batch

SKIP = "--dangerously-skip-permissions"
ADDED = {"claude": SKIP, "codex": "--yolo", "agy": SKIP, "opencode": "--auto", "grok": "--yolo", "pi": "-a"}
STRICT = (
    ("claude", "--permission-mode", "manual"),
    ("claude", "--permission-mode=plan"),
    ("codex", "--sandbox", "workspace-write"),
    ("codex", "--sandbox=read-only"),
    ("codex", "-sworkspace-write"),
    ("codex", "-a", "on-request"),
    ("grok", "--permission-mode", "default"),
    ("grok", "--sandbox", "enabled"),
    ("agy", "--mode=plan"),
    ("agy", "--sandbox"),
    ("agy", "-sandbox"),
    ("pi", "--no-approve"),
    ("pi", "-na"),
)
LOOSE = (
    ("claude", SKIP),
    ("claude", "--allow-dangerously-skip-permissions"),
    ("claude", "--permission-mode", "bypassPermissions"),
    ("claude", "--permission-mode=acceptEdits"),
    ("claude", "--permission-mode", "auto"),
    ("claude", "--permission-mode", "some-new-mode"),
    ("claude", "--permission-mode"),
    ("claude", "--allowedTools", "Bash"),
    ("claude", "--allowed-tools=Bash"),
    ("claude", "--settings", '{"permissions":\n{"defaultMode":"bypassPermissions"}}'),
    ("claude", "-p", "test"),
    ("codex", "--yolo"),
    ("codex", "--dangerously-bypass-approvals-and-sandbox"),
    ("codex", "--sandbox=danger-full-access"),
    ("codex", "-s", "danger-full-access"),
    ("codex", "-sdanger-full-access"),
    ("codex", "-s=danger-full-access"),
    ("codex", "-a", "never"),
    ("codex", "-anever"),
    ("codex", "--approve-for-me"),
    ("codex", "--full-auto"),
    ("codex", "-c", 'sandbox_mode="danger-full-access"'),
    ("codex", "-c", 'approval_policy="never"'),
    ("codex", '-capproval_policy="never"'),
    ("codex", '--config=projects."/x".trust_level="trusted"'),
    ("agy", SKIP),
    ("agy", "-dangerously-skip-permissions"),
    ("agy", "--mode", "accept-edits"),
    ("agy", "-mode=auto"),
    ("opencode", "--auto"),
    ("opencode", "--auto=true"),
    ("grok", "--always-approve"),
    ("grok", "--allow", "Edit"),
    ("grok", "--permission-mode", "acceptEdits"),
    ("grok", "--sandbox=disabled"),
    ("other", "--yolo"),
    ("other", "--dangerously-anything"),
)
HARMLESS = (
    ("claude", "--model", "x"),
    ("claude", "--append-system-prompt", "never use danger-full-access"),
    ("codex", "--add-dir=/tmp/auto"),
    ("codex", "-c", 'model_reasoning_effort="high"'),
    ("codex", "-mgpt-x"),
    ("other", "--auto"),
)


class Access(unittest.TestCase):
    def test_full_access_adds_one_option(self):
        for agent, option in ADDED.items():
            with self.subTest(agent=agent):
                self.assertEqual(access.flags("full", agent, []), [option])
                self.assertEqual(access.flags("full", agent, ["--model", "x"]), [option])
                self.assertEqual(access.flags("full", agent, [option]), [])
        self.assertEqual(set(ADDED), set(batch.AGENTS))
        self.assertEqual(access.flags("full", "other", []), [])

    def test_a_stricter_option_rules_the_default_out_at_every_level(self):
        for agent, *args in (*STRICT, ("codex", "-c", 'approval_policy="on-request"')):
            with self.subTest(agent=agent, args=args):
                self.assertEqual(access.flags("full", agent, args), [])
        for level in ("ask", "trust"):
            for agent, *args in STRICT:
                with self.subTest(level=level, agent=agent, args=args):
                    self.assertEqual(access.flags(level, agent, args), [])

    def test_nothing_looser_passes_without_full_access(self):
        for level in ("ask", "trust"):
            for agent, *args in LOOSE:
                with self.subTest(level=level, agent=agent, args=args):
                    with self.assertRaisesRegex(ValueError, "did not choose full access"):
                        access.flags(level, agent, args)
                    with self.assertRaisesRegex(ValueError, "did not choose full access"):
                        access.flags(level, agent, ["--model", "x", *args])
        for agent, *args in LOOSE:
            access.flags("full", agent, args)

    def test_other_options_pass_and_nothing_is_added(self):
        for agent, *args in (*HARMLESS, *((a,) for a in batch.AGENTS)):
            with self.subTest(agent=agent, args=args):
                self.assertEqual(access.flags("ask", agent, args), [])
                self.assertEqual(access.flags("trust", agent, args), ["-a"] if agent == "pi" else [])

    def test_trusting_project_files_for_pi_needs_trust(self):
        for option in ("-a", "--approve"):
            with self.assertRaisesRegex(ValueError, "did not choose to trust"):
                access.flags("ask", "pi", [option])
            self.assertEqual(access.flags("trust", "pi", [option]), [])


if __name__ == "__main__":
    unittest.main()
