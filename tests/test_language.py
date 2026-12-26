"""The skill is written in English. What the user reads follows the language of the batch."""

import ast
import re
import unittest
from pathlib import Path
from string import Formatter

import test_phase3 as base

import batch
import monitor
import report
import words

SKILL = Path(batch.SKILL)
HAN = re.compile(r"[\u3400-\u9fff]")


def fields(text):
    return sorted({name for _, name, _, _ in Formatter().parse(text) if name})


class Wording(unittest.TestCase):
    def test_every_phrase_has_a_translation_with_the_same_blanks(self):
        used = set(words.LABELS.values())
        for path in (SKILL / "scripts").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                    continue
                at = {"say": 1, "t": 0}.get(node.func.id)
                if at is not None and len(node.args) > at and isinstance(node.args[at], ast.Constant):
                    used.add(node.args[at].value)
        self.assertGreater(len(used), 50)
        self.assertEqual(used - set(words.ZH), set())
        # The names of file changes are looked up from a variable.
        self.assertEqual(set(words.ZH) - used, {"added", "modified", "deleted"})
        for text, translated in words.ZH.items():
            self.assertEqual(fields(text), fields(translated), text)

    def test_chinese_stays_where_it_belongs(self):
        allowed = {
            "words.py": None,
            "SKILL.md": 1,  # Chinese requests have to trigger the skill as well.
            "monitor.py": 2,  # Headings of older tickets.
            "terminal.py": 1,  # Login dialogs of CLIs that run in Chinese.
        }
        for path in SKILL.rglob("*"):
            if path.suffix not in (".py", ".md", ".yaml"):
                continue
            found = [line for line in path.read_text(encoding="utf-8").splitlines() if HAN.search(line)]
            limit = allowed.get(path.name, 0)
            self.assertTrue(limit is None or len(found) <= limit, (path.name, found))


class Language(base.Phase3):
    def test_language_is_required_and_checked(self):
        for bad in (None, "", "English please", "中文", 5):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "language"):
                self.make(language=bad)
        for good in ("en", "zh", "zh-CN", "pt-BR", "ja"):
            self.plan["language"] = good
            data = batch.prepare(self.plan, self.project, "block:host")
            self.assertEqual(data["language"], good)

    def test_ticket_names_the_language_and_keeps_it_in_later_rounds(self):
        self.make(dispatch=True, language="ja")
        self.assertIn("Language of the user is `ja`", (self.folder()[0] / "task.md").read_text())
        self.reply()
        monitor.wait(self.root, 0)
        self.run_cli("revise", task="T-01", instruction="根拠を追加")
        self.assertIn("Language of the user is `ja`", (self.folder()[0] / "task.md").read_text())

    def text(self):
        self.reply()
        return Path(report.report(self.root)["report"]).read_text()

    def test_report_follows_the_batch(self):
        for language, expected, absent in (
            ("en", ("## Open items", "0/1 accepted, 1 in review", "Mode  dispatch"), "未决项"),
            ("zh-CN", ("## 未决项", "已验收 0/1，待审 1", "协作方式  派活", "待主持人复核"), "Open items"),
            ("fr", ("## Open items",), "未决项"),
        ):
            with self.subTest(language=language):
                self.rex.__init__(self.project)
                self.make(dispatch=True, language=language)
                text = self.text()
                for piece in expected:
                    self.assertIn(piece, text)
                self.assertNotIn(absent, text)

    def test_batches_from_before_the_setting(self):
        """They have no language, were reported in Chinese and asked for a Chinese heading."""
        self.make(dispatch=True)
        with batch.locked(self.root) as (root, data):
            del data["language"]
            task = data["tasks"]["T-01"]
            path = batch.round_dir(root, "T-01", task) / "task.md"
            path.write_text(path.read_text().replace("## Conclusion", "## 结论"))
            task["ticket"] = batch.read_file(path)[1]
            task["limit"] = 3
            batch.save(root, data)
        path = self.reply()
        path.write_text(path.read_text() + "\n\n## 结论\n四个汉字\n")
        result = monitor.wait(self.root, 0)
        self.assertIn("over the limit of 3", result["over_limit"]["T-01"])
        text = Path(report.report(self.root)["report"]).read_text()
        self.assertIn("结论 4 字，超过上限 3 字", text)

    def test_unchanged_template_is_not_a_reply(self):
        for hint in monitor.PLACEHOLDER:
            self.rex.__init__(self.project)
            self.make(dispatch=True)
            path = self.reply()
            lines = path.read_text().splitlines()
            path.write_text("\n".join([f"done {hint}", *lines[1:]]))
            self.assertIn("first line", monitor.wait(self.root, 0)["errors"]["T-01"])
        template = (SKILL / "assets/reply-template.md").read_text(encoding="utf-8")
        self.assertTrue(template.splitlines()[0].endswith(monitor.PLACEHOLDER))

    def test_words_are_counted_in_other_scripts(self):
        for text, count in (("Use option B, about 300ms.", 5), ("案Bを推奨", 5), ("推荐 B，约 300ms。", 5)):
            found = monitor.measure(f"done ok\n## Conclusion\n{text}\n## Evidence\nlots more", 10)
            self.assertEqual(found["count"], count, text)


if __name__ == "__main__":
    unittest.main()
