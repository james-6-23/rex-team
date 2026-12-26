"""Worktree mode: every member works in its own copy, and the host merges what it accepts.

Nothing here commits to, or switches, a branch of the user. Versions are kept as commits that only
private refs point to, and a merge ends up as uncommitted changes in the project.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import batch
from batch import now, require
from changes import NOISE

# Set by the entry point, which tightens the umask for its own records. Merged files are the user's.
UMASK = -1
# merge-tree takes a merge base from this version on.
GIT = (2, 40)
EXCLUDE = [f":(exclude,glob)**/{name}/**" for name in sorted(NOISE - {".git", ".DS_Store"})]
EXCLUDE.append(":(exclude,glob)**/.DS_Store")


def run(folder, *args, ok=(0,), data=None, **env):
    """Git without hooks, monitors or settings inherited from the caller's own repository."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in IDENTITY.items()}
    command = ["git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-C", str(folder)]
    try:
        done = subprocess.run(
            [*command, *args],
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            capture_output=True,
            env={**base, **who, **env},
            umask=UMASK,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"git {args[0]} took too long") from exc
    if done.returncode not in ok:
        reason = done.stderr.decode(errors="replace").strip() or f"exit code {done.returncode}"
        raise ValueError(f"git {args[0]} failed, {reason}")
    return done


IDENTITY = {"NAME": "rex-team", "EMAIL": "rex-team@localhost"}


def text(folder, *args, **kw):
    return run(folder, *args, **kw).stdout.decode(errors="surrogateescape").rstrip("\n")


def check(project):
    """Refuse before anything is created when this project can't be used this way."""
    found = re.search(r"(\d+)\.(\d+)", subprocess.check_output(["git", "--version"], text=True, timeout=15))
    version = tuple(map(int, found.groups()))
    require(version >= GIT, f"worktrees need git {GIT[0]}.{GIT[1]} or newer, this is {found[0]}")
    try:
        top = text(project, "rev-parse", "--show-toplevel")
        text(project, "rev-parse", "-q", "--verify", "HEAD^{commit}")
    except ValueError as exc:
        raise ValueError("worktrees need a git repository with at least one commit") from exc
    return top


def snapshot(folder, parent=None):
    """Keep the files as they are now, uncommitted ones included, without touching index or branch."""
    top = text(folder, "rev-parse", "--show-toplevel")
    index = Path(text(top, "rev-parse", "--absolute-git-dir")) / "index"
    with tempfile.TemporaryDirectory(prefix="rex-team-") as spare:
        copy = Path(spare) / "index"
        if index.exists():
            shutil.copyfile(index, copy)
        text(top, "add", "-A", "--", ".", *EXCLUDE, GIT_INDEX_FILE=str(copy))
        tree = text(top, "write-tree", GIT_INDEX_FILE=str(copy))
    parent = parent or text(top, "rev-parse", "HEAD")
    return text(top, "commit-tree", tree, "-p", parent, "-m", "rex-team snapshot")


def tree_of(folder, commit):
    return text(folder, "rev-parse", f"{commit}^{{tree}}")


def patch(folder, old, new):
    options = ("-r", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv")
    return run(folder, "diff-tree", *options, old, new).stdout


def files(folder, old, new):
    listing = run(folder, "diff-tree", "-r", "-z", "--name-only", "--no-renames", old, new).stdout
    names = [n for n in listing.decode("utf-8", "replace").split("\0") if n]
    return ["".join(c if c.isprintable() else "?" for c in n) for n in names]


def ref(root, ident, item):
    return f"refs/rex-team/{root.name}/{ident}-r{item['round']}"


def setup(root, data):
    """Decide where each member will work. The copies are made when members start."""
    rel = os.path.relpath(data["project"], check(data["project"]))
    for name, member in data["members"].items():
        member["tree"] = str(root / "trees" / name / rel) if rel != "." else str(root / "trees" / name)
    batch.save(root, data)


def ensure(root, data, name):
    """Create a member's copy the first time it starts."""
    member = data["members"][name]
    top = root / "trees" / name
    if not top.exists():
        batch.private_mkdir(root, top.parent)
        base = snapshot(data["project"])
        run(data["project"], "worktree", "add", "-q", "--detach", str(top), base)
        member["seen"] = tree_of(top, base)
    require(Path(member["tree"]).is_dir(), "git does not track the project folder, so it cannot be copied")


def keep_stray(root, data, name):
    """Save edits nobody delivered before the copy is reused or removed."""
    member, top = data["members"][name], root / "trees" / name
    found = tree_of(top, snapshot(top))
    if found == member["seen"]:
        return None
    batch.private_mkdir(root, root / "records")
    numbers = (root / "records" / f"{name}-stray-{n}.patch" for n in range(1, 1000))
    path = next(p for p in numbers if not p.exists())
    path.write_bytes(patch(top, member["seen"], found))
    member["seen"] = found
    return str(path)


def switch(root, data, name, base, content):
    """Show one version in a member's copy, as uncommitted changes on top of its base."""
    keep_stray(root, data, name)
    top = root / "trees" / name
    # Detach first, in case the member made a branch of its own.
    for args in (
        ("checkout", "-q", "--detach"),
        ("reset", "-q", "--hard", content),
        ("clean", "-q", "-f", "-d"),
        ("reset", "-q", base),
    ):
        run(top, *args)
    data["members"][name]["seen"] = tree_of(top, content)


def prepare(root, data, ident, name):
    """Give a member the version its next ticket is about."""
    task, project = data["tasks"][ident], data["project"]
    if task.get("review_of"):
        target = data["tasks"][task["review_of"]]
        require(target.get("snap"), f"no saved version of {task['review_of']}, run status first")
        return switch(root, data, name, target["base"], target["snap"])
    last = next((r for r in reversed(task["history"]) if r.get("snap")), None)
    carry = last and not task.get("audit") and not last.get("merged") and not last.get("conflict")
    if carry and tree_of(project, last["snap"]) != tree_of(project, last["base"]):
        base, content = last["base"], last["snap"]
    else:
        base = content = snapshot(project)
    switch(root, data, name, base, content)
    task["base"] = base


def deliver(root, data, ident):
    """Freeze what a round left behind. Later edits in the copy no longer matter to this task."""
    task = data["tasks"][ident]
    if not task.get("tree") or task.get("review_of") or task.get("snap") or not task.get("base"):
        return
    top = root / "trees" / task["member"]
    snap = snapshot(top, task["base"])
    run(data["project"], "update-ref", ref(root, ident, task), snap)
    task["snap"] = snap
    data["members"][task["member"]]["seen"] = tree_of(top, snap)


def unmerged(data, ident):
    """Accepted work that has not reached the project yet."""
    task = data["tasks"][ident]
    return bool(
        data.get("worktrees")
        and task["state"] == "accepted"
        and not task.get("review_of")
        and not task.get("audit")
        and not task.get("merged")
    )


def merge(root, data, ident):
    """Bring one accepted task into the project, or change nothing at all and name the conflicts."""
    task, project = data["tasks"][ident], data["project"]
    require(
        data.get("worktrees"), "this batch does not use worktrees, its changes are already in the project"
    )
    require(not task.get("review_of") and not task.get("audit"), "a review has nothing to merge")
    require(task["state"] == "accepted", "only accepted work can be merged")
    require(not task.get("merged"), "already merged")
    top = text(project, "rev-parse", "--show-toplevel")
    ours = snapshot(project)
    base = f"--merge-base={task['base']}"
    options = ("--write-tree", "--name-only", "--no-messages", "-z")
    done = run(top, "merge-tree", *options, base, ours, task["snap"], ok=(0, 1))
    tree, *names = [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]
    at = now().isoformat(timespec="seconds")
    if done.returncode:
        task["conflict"] = {"at": at, "files": sorted(set(names))}
        batch.save(root, data)
        return {
            "task": ident,
            "conflicts": task["conflict"]["files"],
            "next": "Nothing was changed. Use revise to have the author redo it on the current project, "
            "or ask the user if the two sides want different things",
        }
    changed = files(top, ours, tree)
    if changed:
        # Fails as a whole when the user saved one of these files in the meantime.
        run(top, "apply", "--binary", "--whitespace=nowarn", "-", data=patch(top, ours, tree))
    task.pop("conflict", None)
    task["merged"] = {"at": at, "files": len(changed)}
    batch.save(root, data)
    return {
        "task": ident,
        "merged": changed,
        "next": "The changes are in the project, not committed. Run schedule for what waited on this",
    }


def clean(root, data, alive):
    """Remove the copies once nothing in them is needed. Work that was never merged stays as a patch."""
    require(data.get("worktrees"), "this batch does not use worktrees")
    busy = [i for i, t in data["tasks"].items() if t["state"] not in ("accepted", "dropped")]
    require(not busy, f"some tasks are not settled yet {busy}")
    waiting = [i for i in data["tasks"] if unmerged(data, i)]
    require(not waiting, f"accepted work is not merged yet {waiting}")
    panes = [n for n, m in data["members"].items() if m.get("block") in alive]
    require(not panes, f"close the panes of these members first {panes}")
    project, kept, removed = data["project"], [], []
    for ident, task in data["tasks"].items():
        last = next((r for r in [task, *reversed(task["history"])] if r.get("snap")), None)
        if last and not last.get("merged") and files(project, last["base"], last["snap"]):
            batch.private_mkdir(root, root / "records")
            path = root / "records" / f"{ident}-r{last['round']}.patch"
            path.write_bytes(patch(project, last["base"], last["snap"]))
            kept.append(str(path))
    for name in data["members"]:
        top = root / "trees" / name
        if top.exists():
            stray = keep_stray(root, data, name)
            kept += [stray] if stray else []
            run(project, "worktree", "remove", "--force", str(top))
            removed.append(name)
    run(project, "worktree", "prune")
    for name in text(
        project, "for-each-ref", "--format=%(refname)", f"refs/rex-team/{root.name}/"
    ).splitlines():
        run(project, "update-ref", "-d", name)
    data["cleaned"] = now().isoformat(timespec="seconds")
    batch.save(root, data)
    return {"batch": str(root), "removed": removed, "patches": kept}
