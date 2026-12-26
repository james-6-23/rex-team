"""Pane layout, checked by replaying the split commands on a tab of known size."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "skills/rex-team/scripts")]
import layout
import terminal
import test_phase3 as base

TAB = 167, 53


class SplitRex(base.TeamRex):
    """Applies each split, so the tests see the panes a user would see."""

    def __init__(self, root):
        super().__init__(root)
        self.rects = {"block:host": (0, 0, *TAB)}

    def size(self, block):
        return self.rects[block][2:]

    def json(self, *args):
        result = super().json(*args)
        (block,) = result["block_ids"]
        if args[0] == "run":
            self.rects[block] = (0, 0, *TAB)
            self.rows[block]["window_id"] = "window:team"
            return result
        anchor = args[args.index("-b") + 1]
        options = dict(a[2:].split("=") for a in args if a.startswith(("--split=", "--ratio=")))
        share = int(options["ratio"]) / 100
        x, y, w, h = self.rects[anchor]
        if options["split"] == "right":
            self.rects[anchor], self.rects[block] = (
                (x, y, w * (1 - share), h),
                (x + w * (1 - share), y, w * share, h),
            )
        else:
            self.rects[anchor], self.rects[block] = (
                (x, y, w, h * (1 - share)),
                (x, y + h * (1 - share), w, h * share),
            )
        self.rows[block]["window_id"] = self.rows[anchor]["window_id"]
        return result


class Layout(base.Phase3):
    def setUp(self):
        super().setUp()
        self.rex = SplitRex(self.project)
        stub = patch.object(terminal, "Rex", return_value=self.rex)
        stub.start()
        self.addCleanup(stub.stop)

    def panes(self):
        return [self.rex.rects[self.task(i)["block"]] for i in self.ids]

    def launch(self, *ids):
        for ident in ids:
            self.run_cli("launch", task=ident, arg=[], interactive=False)

    def test_every_team_size_gets_an_even_grid(self):
        shapes = {
            "here": {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2},
            "shared": {1: 1, 2: 2, 3: 2, 4: 2, 5: 3, 6: 3, 9: 3},
        }
        for kind, sizes in shapes.items():
            for count, columns in sizes.items():
                with self.subTest(layout=kind, members=count):
                    self.setUp()
                    self.make(count, layout=kind)
                    panes = self.panes()
                    host = kind == "here"
                    width = TAB[0] / (columns + host)
                    for i, (x, y, w, h) in enumerate(panes):
                        row, column = divmod(i, columns)
                        rows = len(range(column, count, columns))
                        # Percentages are whole numbers, so allow a cell or two.
                        for found, want in ((x, (column + host) * width), (w, width), (h, TAB[1] / rows)):
                            self.assertAlmostEqual(found, want, delta=2)
                        self.assertAlmostEqual(y, row * TAB[1] / rows, delta=2)
                    if host:
                        self.assertAlmostEqual(self.rex.rects["block:host"][2], width, delta=2)
                        self.assertEqual(self.rex.rects["block:host"][3], TAB[1])

    def test_tabs_are_not_split(self):
        self.make(3, layout="tabs")
        self.assertEqual(self.panes(), [(0, 0, *TAB)] * 3)
        self.assertNotIn("grid", self.data())

    def test_plan_reports_pane_size_and_room(self):
        grid = layout.grid(6, TAB, True)
        self.assertEqual(grid, {"columns": 2, "rows": 3, "pane": [51, 15], "small": False})
        self.assertTrue(layout.grid(7, TAB, True)["small"])
        self.assertEqual((layout.room(TAB, True), layout.room(TAB, False)), (6, 9))
        self.assertEqual(layout.room((60, 20), True), 0)

    def test_gap_or_moved_pane_falls_back_to_the_roomiest(self):
        self.make(4, launch=False, layout="here")
        self.launch("T-01", "T-02")
        gone = self.task("T-01")["block"]
        del self.rex.rows[gone]
        self.launch("T-03")
        # T-02 is 56 columns by 53 rows, so it is halved downwards.
        self.assertEqual(
            self.rex.rects[self.task("T-03")["block"]][2:], (self.rex.rects[self.task("T-02")["block"]][2:])
        )
        self.rex.rows[self.task("T-02")["block"]]["window_id"] = "window:elsewhere"
        self.rex.rows[self.task("T-03")["block"]]["window_id"] = "window:elsewhere"
        self.launch("T-04")
        self.assertEqual(self.rex.rows[self.task("T-04")["block"]]["window_id"], "window:host")

    def test_launch_order_does_not_matter(self):
        self.make(4, launch=False, layout="shared")
        self.launch("T-01", "T-04", "T-03", "T-02")
        for pane in self.panes():
            self.assertAlmostEqual(pane[2], TAB[0] / 2, delta=2)
            self.assertAlmostEqual(pane[3], TAB[1] / 2, delta=2)

    def test_unknown_size_still_launches(self):
        with (
            patch.object(self.rex, "size", side_effect=RuntimeError("no method")),
            patch.object(self.rex, "tab_size", side_effect=RuntimeError("no method")),
        ):
            self.make(3, layout="here")
        self.assertEqual(self.data()["grid"]["columns"], layout.grid(3, layout.ASSUMED, True)["columns"])

    def test_tab_size_from_one_pane(self):
        rex = terminal_rex()
        leaf = {"block_id": "b", "rect": [0.5, 0, 0.5, 0.25]}
        other = {"block_id": "a", "rect": [0, 0, 0.5, 1]}
        tree = {"rect": [0, 0, 1, 1], "split": {"before": other, "after": leaf}}
        session = {
            "active_window_id": "w",
            "windows": [{"window_id": "w", "layers": [{"kind": "tiled", "layout": tree}]}],
        }
        with (
            patch.object(rex, "json", return_value=session),
            patch.object(rex, "call", return_value={"columns": 80, "rows": 12}),
        ):
            self.assertEqual(rex.tab_size("b"), (160, 48))


REAL = terminal.Rex


def terminal_rex():
    with patch("terminal.shutil.which", return_value="rex"):
        return REAL(session="s")


if __name__ == "__main__":
    unittest.main()
