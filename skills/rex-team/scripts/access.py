"""What the user lets members do without asking, and which CLI options would go beyond that."""

import re
from pathlib import Path

from batch import ACCESS, require

# Options that let a new member work without asking, added only at the access level named first.
# The last item lists options that ask for something else and so rule the option out.
SKIP = "--dangerously-skip-permissions"
OPEN = {
    "claude": ("full", SKIP, ("--permission-mode", "--allow-dangerously-skip-permissions")),
    "codex": (
        "full",
        "--yolo",
        ("--dangerously-bypass-approvals-and-sandbox", "--approve-for-me")
        + ("-s", "--sandbox", "-a", "--ask-for-approval"),
    ),
    "agy": ("full", SKIP, ("--mode", "--sandbox")),
    "opencode": ("full", "--auto", ()),
    "grok": ("full", "--yolo", ("--always-approve", "--permission-mode", "--sandbox")),
    # Pi never asks before a tool runs. This only trusts the files of the project.
    "pi": ("trust", "-a", ("--approve", "-na", "--no-approve")),
}
# Options about permissions, with the values that stay possible without full access. None allows no
# value at all. Only what is known to be strict is listed, so a new mode of a CLI is refused at first.
LIMITS = {
    "claude": {
        "--permission-mode": "manual|plan|dontAsk",
        **dict.fromkeys(("--allowedTools", "--allowed-tools", "--settings", "-p", "--print")),
    },
    "codex": {
        **dict.fromkeys(("-s", "--sandbox"), "read-only|workspace-write"),
        **dict.fromkeys(("-a", "--ask-for-approval"), "on-request|untrusted"),
        **dict.fromkeys(("--approve-for-me", "--full-auto")),
        # Any other setting may be changed this way, but not these.
        **dict.fromkeys(("-c", "--config"), r"(?i:(?![^=]*(?:sandbox|approv|permission|trust)).*)"),
    },
    "agy": {"--mode": "plan", "--settings": None},
    "opencode": {"--auto": None},
    "grok": {
        "--permission-mode": "default|plan|dontAsk",
        "--sandbox": "(?!disabled$).+",
        **dict.fromkeys(("--allow", "--allowedTools", "--allowed-tools")),
    },
}
ANYWHERE = re.compile(r"--(?:allow-)?dangerously-.+|--yolo|--always-approve")


def granted(data, item):
    """The level that counts for this member. The user was asked about the project folder only."""
    # Older batches never recorded a choice.
    inside = Path(item["project"]).is_relative_to(data["project"])
    return data.get("access", "ask") if inside else "ask"


def covers(level, needed):
    return ACCESS.index(level) >= ACCESS.index(needed)


def options(agent, args):
    """Name and value of every option, however they were joined: --a=b, --a b, -ab or -a=b."""
    _, flag, rivals = OPEN.get(agent, ("full", "", ()))
    known = {flag, *rivals, *LIMITS.get(agent, ())}
    found = []
    for i, arg in enumerate(args):
        if not arg.startswith("-"):
            continue
        name, joined, value = arg.partition("=")
        if not joined:
            value = args[i + 1] if i + 1 < len(args) else ""
        if not name.startswith("--") and name not in known:
            if "-" + name in known or ANYWHERE.fullmatch("-" + name):
                name = "-" + name  # Programs written in Go take long options with one dash as well.
            elif len(name) > 2:
                name, value = arg[:2], arg[2:].removeprefix("=")
        found.append((name, value))
    return found


def flags(level, agent, args):
    """Options to add for a new member, unless the caller already chose something stricter.

    Refuses options that would allow more than the user did.
    """
    needed, flag, rivals = OPEN.get(agent, ("full", None, ()))
    given = options(agent, args)
    if agent == "pi" and not covers(level, needed):
        found = [n for n, _ in given if n in ("-a", "--approve")]
        require(not found, f"the user did not choose to trust this folder, so leave out {found}")
    if not covers(level, "full"):
        limits = LIMITS.get(agent, {})
        found = [
            n
            for n, value in given
            if ANYWHERE.fullmatch(n)
            or (n in limits and not (limits[n] and re.fullmatch(limits[n], value, re.DOTALL)))
        ]
        require(not found, f"the user did not choose full access for this member, so leave out {found}")
    if not flag or not covers(level, needed):
        return []
    chosen = any(n in (flag, *rivals) for n, _ in given)
    if agent == "codex":
        chosen = chosen or any(re.match("(?:sandbox_mode|approval_policy)\\b", v) for _, v in given)
    return [] if chosen else [flag]
