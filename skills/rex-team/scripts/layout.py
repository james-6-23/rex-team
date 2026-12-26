"""Where new panes go, so every member keeps a readable size."""

import subprocess
from math import ceil

# What counts as comfortable, and the least that still shows prompts and short lines whole.
COMFORT = 80, 24
# Rows a CLI spends on its title, input box and status lines before showing any work.
FIXED = 8
SMALL = 50, 14
# Borders and the title bar.
CHROME = 4, 2
# Used only when the server cannot tell the real size.
ASSUMED = 160, 48
UNKNOWN = RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError


def score(width, height):
    """From 0 to 1. Beyond comfortable, more space adds nothing."""
    return min(1, width / COMFORT[0], (height - FIXED) / (COMFORT[1] - FIXED))


def grid(count, area, host):
    """Split an area among the members, plus the host's own column when it shares the tab."""

    def pane(columns):
        return area[0] / (columns + host), area[1] / ceil(count / columns)

    columns = max(range(1, count + 1), key=lambda c: (score(*pane(c)), c))
    size = [max(int(n) - edge, 0) for n, edge in zip(pane(columns), CHROME)]
    small = any(n < least for n, least in zip(size, SMALL))
    return {"columns": columns, "rows": ceil(count / columns), "pane": size, "small": small}


def room(area, host):
    """How many members fit before their panes become too small."""
    count = 0
    while count < 12 and not grid(count + 1, area, host)["small"]:
        count += 1
    return count


def step(slot, count, columns):
    """The split that opens a slot. Slots run row by row, and the top row is opened first.

    Returns the slot to split, or None for the host, the direction and the new pane's share.
    """
    row, column = divmod(slot, columns)
    if row:
        left = len(range(column, count, columns)) - row
        return slot - columns, "below", 100 * left / (left + 1)
    left = columns - column
    return (slot - 1 if slot else None), "right", 100 * left / (left + 1)


def area(rex, data):
    """The space to share out. A tab that does not exist yet will be as large as the current one."""
    try:
        found = rex.pane_size(data["host"]) if data["layout"] == "here" else rex.tab_size(data["host"])
    except UNKNOWN:
        found = None
    return found if found and all(found) else ASSUMED


def preview(rex, data, count):
    if data["layout"] == "tabs" or not count:
        return None
    return grid(count, area(rex, data), data["layout"] == "here")


def split(rex, data, task, mates, existing, anchor):
    """Options for opening the next pane. Follows the plan while nobody left or moved."""
    others = [t for t in mates if t is not task and ("slot" in t or "block" in t)]
    slot = len(others)
    if not others:
        data["grid"] = preview(rex, data, len(mates))
    task["slot"] = slot
    if not anchor:
        return []
    home = existing[anchor]["window_id"]
    here = {
        t["slot"]: t["block"]
        for t in others
        if "slot" in t and existing.get(t.get("block"), {}).get("window_id") == home
    }
    if data.get("grid") and sorted(here) == list(range(slot)):
        source, direction, share = step(slot, len(mates), data["grid"]["columns"])
        anchor = anchor if source is None else here[source]
    else:
        # Someone left or was moved to another tab. Halve whichever pane has most to spare.
        share = 50
        found = []
        for block in here.values() or [anchor]:
            try:
                width, height = rex.pane_size(block)
            except UNKNOWN:
                width, height = ASSUMED
            found.append((score(width / 2, height), "right", block))
            found.append((score(width, height / 2), "below", block))
        _, direction, anchor = max(found, key=lambda f: f[0])
    return ["-b", anchor, f"--split={direction}", f"--ratio={round(share)}"]
