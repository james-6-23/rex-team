"""What a round really changed on disk. Kept by the host, outside every member's folder."""

import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

import batch
from batch import require, when, workplace
from words import say

LIMIT = 20000
# Side effects of running code, not somebody's work.
NOISE = {"__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules", ".git"}


def within(path, parent):
    # Default macOS volumes ignore case. Treating names as equal can only cost some parallelism.
    path, parent = Path(path.casefold()), Path(parent.casefold())
    return path == parent or parent in path.parents


def digest(path):
    """Hash a file, or describe what is there instead. None means nothing is."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return "link " + os.readlink(path)
        if not stat.S_ISREG(info.st_mode):
            return "special"
        found = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                found.update(chunk)
        return found.hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return None


def show(path, project):
    """A file name safe to print in tickets and reports. Names can hold line breaks or broken bytes."""
    text = os.path.relpath(path, project).encode("utf-8", "replace").decode()
    return "".join(c if c.isprintable() else "?" for c in text)


def git(project, *args):
    # Read only. Never take the index lock or run a configured monitor in the user's repository.
    done = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", project, *args],
        capture_output=True,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        timeout=30,
        check=False,
    )
    return done.stdout.decode(errors="surrogateescape") if done.returncode == 0 else None


def noisy(path, project):
    return bool(NOISE & set(Path(os.path.relpath(path, project)).parts))


def fingerprint(project):
    """Every file for a plain folder. For git, only what differs from HEAD, untracked files included."""
    top = git(project, "rev-parse", "--show-toplevel")
    if top is None:
        files = {}
        for folder, names, found in os.walk(project):
            names[:] = [n for n in names if n not in NOISE]
            # A link to a folder is listed as a folder, but nothing behind it is visited.
            links = [n for n in names if os.path.islink(os.path.join(folder, n))]
            for name in found + links:
                path = os.path.join(folder, name)
                if not noisy(path, project):
                    files[path] = [digest(path), ""]
            require(len(files) <= LIMIT, f"more than {LIMIT} files")
        return {"kind": "walk", "head": None, "files": files}
    listing = git(
        project, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--", "."
    )
    require(listing is not None, "git status failed")
    files = {}
    for entry in filter(None, listing.split("\0")):
        path = os.path.join(top.rstrip("\n"), entry[3:])
        if not noisy(path, project):
            files[path] = [digest(path), entry[:2]]
    require(len(files) <= LIMIT, f"more than {LIMIT} uncommitted files")
    head = git(project, "rev-parse", "-q", "--verify", "HEAD")
    return {"kind": "git", "head": head and head.strip(), "files": files}


def compare(before, after, project):
    """Map each path that differs to added, modified or deleted."""
    require(
        before["kind"] == after["kind"],
        "the project started or stopped being a git repository after the ticket went out",
    )
    # A commit makes files look clean again, so ask git for those too.
    moved = committed(before["head"], after["head"], project)
    paths = {*before["files"], *after["files"], *moved}
    found = {}
    for path in sorted(p for p in paths if not noisy(p, project)):
        new = after["files"][path][0] if path in after["files"] else digest(path)
        if path in before["files"]:
            old = before["files"][path][0]
            if old == new:
                continue
            found[path] = "added" if old is None else "deleted" if new is None else "modified"
        else:
            # Clean before, so it existed exactly when git tracked it.
            code = moved.get(path) or after["files"].get(path, ["", ""])[1]
            created = before["kind"] == "walk" or "?" in code or "A" in code
            if created and new is None:
                continue
            found[path] = "added" if created else "deleted" if new is None else "modified"
    return found


def committed(old, new, project):
    """Paths that differ between two commits, with git's status letter. Either may not exist yet."""
    if old == new:
        return {}
    if old and new:
        listing = git(project, "diff", "--name-status", "-z", "--no-renames", old, new, "--", ".")
        require(listing is not None, "cannot compare the commits")
        parts = listing.split("\0")
        pairs = zip(parts[1::2], parts[::2])
    else:
        listing = git(project, "ls-tree", "-r", "-z", "--name-only", "--full-name", new or old)
        require(listing is not None, "cannot read the commit")
        pairs = ((name, "A" if new else "D") for name in listing.split("\0") if name)
    top = git(project, "rev-parse", "--show-toplevel").rstrip("\n")
    return {os.path.join(top, name): letter for name, letter in pairs}


def record_path(root, ident, item, kind):
    return root / "records" / f"{ident}-r{item['round']}-{kind}.json"


def begin(root, ident, task):
    """Remember the project just before a ticket goes out. Failing here never blocks the work."""
    task.pop("changes", None)
    path = record_path(root, ident, task, "before")
    try:
        batch.private_mkdir(root, path.parent)
        batch.atomic_write(path, json.dumps(fingerprint(workplace(task)), ensure_ascii=True))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        path.unlink(missing_ok=True)
        task["changes"] = {"unknown": f"no baseline from before the ticket went out, {exc}"}


def overlapped(other, since):
    """Whether another task had a ticket out at any time after this one was sent."""
    for item in [other, *other["history"]]:
        times = item.get("times") or {}
        if times.get("sending") and (not times.get("reply") or when(times["reply"]) >= since):
            return True
    return False


def finish(root, data, ident):
    """Compare with the baseline and sort the differences by who declared them."""
    task = data["tasks"][ident]
    if "changes" in task:
        return
    try:
        before = json.loads(batch.read_file(record_path(root, ident, task, "before"))[0])
        place = workplace(task)
        found = compare(before, fingerprint(place), place)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        task["changes"] = {"unknown": f"could not check what changed, {exc}"}
        return
    # Records name files by their place in the project, wherever the member really worked.
    found = {os.path.join(task["project"], os.path.relpath(p, place)): k for p, k in found.items()}
    since = when(task["times"]["sending"])
    others = {i: t for i, t in data["tasks"].items() if i != ident and overlapped(t, since)}
    if task.get("tree"):
        others = {}  # Nobody else writes in this member's copy.
    mine, shared, outside, owners = {}, {}, {}, {}
    for path, kind in found.items():
        theirs = [i for i, t in others.items() if any(within(path, w) for w in t["writes"] or [])]
        if any(within(path, w) for w in ([task["project"]] if task["writes"] is None else task["writes"])):
            mine[path] = kind
        elif theirs:
            shared[path] = kind
            for other in theirs:
                owners.setdefault(other, []).append(show(path, task["project"]))
        else:
            outside[path] = kind
    delivered = dict.fromkeys(mine)
    for item in task["history"]:
        delivered.update(dict.fromkeys(load(root, ident, item).get("delivered", {})))
    record = {
        "task": f"{ident}/r{task['round']}",
        "head": before["head"],
        "changed": mine,
        "outside": outside,
        "other_members": shared,
        "delivered": {} if task.get("tree") else {p: digest(p) for p in delivered},
    }
    path = record_path(root, ident, task, "changes")
    batch.atomic_write(path, json.dumps(record, ensure_ascii=True, indent=2) + "\n")
    task["changes"] = {
        "record": str(path),
        "changed": len(mine),
        "outside": [show(p, task["project"]) for p in outside][:20],
        # Most likely the other member's own work, but nothing on disk proves who wrote it.
        "others": {i: files[:20] for i, files in owners.items()},
    }


def load(root, ident, item):
    if "record" not in item.get("changes", {}):
        return {}
    return json.loads(batch.read_file(record_path(root, ident, item, "changes"))[0])


def drift(root, ident, task):
    """Delivered files that no longer match what was handed in. In worktree mode a saved version is used."""
    found = load(root, ident, task).get("delivered", {})
    return [show(p, task["project"]) for p, seen in found.items() if digest(p) != seen]


def unverified(task, lang="en"):
    """Why edits after delivery could go unnoticed, or None. A new round still covers earlier files."""
    for item in [task, *task["history"]]:
        if "unknown" in item.get("changes", {}):
            reason = item["changes"]["unknown"]
            return say(
                lang,
                "Round {round}: {reason}. Edits out of scope or after delivery cannot be detected, "
                "check by hand",
                round=item["round"],
                reason=reason,
            )
    return None


def outline(root, ident, item, project, lang="en", longest=20):
    """A short list for tickets and reports."""
    if "changes" not in item:
        return say(lang, "no record of changes")
    if "unknown" in item["changes"]:
        return item["changes"]["unknown"]
    changed = load(root, ident, item)["changed"]
    lines = [f"{say(lang, k)} {show(p, project)}" for p, k in list(changed.items())[:longest]]
    if len(changed) > longest:
        lines.append(say(lang, "{count} files in all", count=len(changed)))
    return say(lang, ", ").join(lines) or say(lang, "no files changed")
