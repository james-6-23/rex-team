"""Tell a hint drawn inside an input box from text somebody typed, by how faint it looks.

The wording of a hint changes between versions, and a draft may even repeat it. Its look does not:
every CLI draws hints dim or grey and typed text in the normal colour.
"""

import re

# Stand-ins for faint, greyish and cursor characters, so the box can be found as usual afterwards.
FAINT, GREY, CURSOR = "\ue000", "\ue001", "\ue002"
CONTROL = re.compile(r"\x1b(?:\[([0-9;:?<=>]*)[ -/]*([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|[=>78])")
# Borders, blocks, animated dots and prompt signs keep their place.
KEEP = re.compile("[\\s\u2500-\u259f\u2800-\u28ff❯›>]")


def rgb(index):
    if index >= 232:
        return (8 + 10 * (index - 232),) * 3
    if index >= 16:
        index -= 16
        return tuple(0 if n == 0 else 55 + 40 * n for n in (index // 36, index // 6 % 6, index % 6))
    return None


def paint(state, codes):
    """Apply one SGR sequence."""
    codes = [int(c or 0) for c in codes.replace(":", ";").split(";")]
    while codes:
        code = codes.pop(0)
        if code == 0:
            state.clear()
        elif code in (2, 7):
            state[code] = True
        elif code in (22, 27):
            state.pop(code - 20, None)
        elif code in (38, 48) and codes:
            kind = codes.pop(0)
            size = 3 if kind == 2 else 1
            value, codes = codes[:size], codes[size:]
            state[code] = tuple(value) if kind == 2 else (rgb(value[0]) or value[0]) if value else None
        elif code in (39, 49):
            state.pop(code - 1, None)
        elif 30 <= code <= 37 or 90 <= code <= 97:
            state[38] = code - 30 if code < 90 else code - 82
        elif 40 <= code <= 47 or 100 <= code <= 107:
            state[48] = code - 40 if code < 100 else code - 92


def look(state):
    """The stand-in for a character drawn this way, or None for normal text."""
    if state.get(7):
        return CURSOR
    front, back = state.get(38), state.get(48)
    if state.get(2) or front == 8:
        return FAINT
    if isinstance(front, tuple) and len(front) == 3 and max(front) - min(front) < 40:
        level = sum(front) / 3
        if isinstance(back, tuple) and len(back) == 3:
            return GREY if abs(level - sum(back) / 3) < 130 else None
        return GREY if 80 <= level <= 170 else None
    return None


def mark(text):
    """Return the plain screen, and a copy with stand-ins. None when it moves the cursor about."""
    plain, marked, state, start = [], [], {}, 0

    def add(piece):
        sign = look(state)
        plain.append(piece)
        marked.append("".join(c if not sign or KEEP.match(c) else sign for c in piece))

    text = text.replace("\r", "")
    for found in CONTROL.finditer(text):
        add(text[start : found.start()])
        start = found.end()
        codes, kind = found.groups()
        if kind == "m":
            paint(state, codes)
        elif kind == "C":
            plain.append(" " * int(codes or 1))
            marked.append(plain[-1])
        elif kind not in (None, "h", "l"):
            return None
    add(text[start:])
    plain, marked = "".join(plain), "".join(marked)
    return None if "\x1b" in plain else (plain, marked)
