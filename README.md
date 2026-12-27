<div align="center">

<img src="skills/rex-team/assets/icon.svg" width="88" alt="rex-team icon">

# rex-team

**Let several AI coding agents work as a team in the REX terminal**

One agent is the host. It opens terminals, hands out tickets, collects and reviews the replies, and gives you one summary.

[![License: MIT](https://img.shields.io/badge/License-MIT-A86BFF.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent-Skill-A86BFF.svg)](skills/rex-team/SKILL.md)

English | [简体中文](README.zh-CN.md)

</div>

## Quick install

```bash
npx skills add james-6-23/rex-team -g -y
```

Run it in any folder, there is no need to clone the repository. It finds the agents on your machine and installs the skill for all of them. Restart agent sessions that are already open.

- `-g`: install for your user, so it works in every project
- `-y`: skip the selection and confirmation

> [!NOTE]
> The installer needs Node.js. The host needs [REX](https://www.superlogical.com/rex/docs/automate/agent-skill), Python 3.9+ (macOS or Linux, standard library only) and at least one CLI from the table below. Members only need to be able to read a ticket and write a reply.

<details>
<summary>Want to choose which agents get it?</summary>

Name them with `-a`, for example only Claude Code and Codex:

```bash
npx skills add james-6-23/rex-team -g -y -a claude-code codex
```

Or leave out `-y` and tick them with the space bar:

- **No need to tick**: Codex, OpenCode, Pi, Grok and Antigravity CLI (`agy`) belong to Universal at the top and are installed automatically
- **Make sure these are ticked**: Claude Code, and the Antigravity desktop app (a separate entry from `agy`). The installer remembers your last selection and may leave them out

</details>

## Supported agents

| Agent | Command |
|---|---|
| Claude Code | `claude` |
| Codex | `codex` |
| OpenCode | `opencode` |
| Antigravity CLI | `agy` |
| Pi | `pi` |
| Grok | `grok` |

Each of them can be the host or a member.

## How to use it

Start any agent in a REX terminal and say what you need:

```text
Use rex-team to have Claude review the implementation and Codex review the tests, then sum up the findings
```

```text
Use rex-team to hold a round table on how to rate limit batch requests
```

In Claude Code you can also type `/rex-team` followed by your request.

### Works in your language

Ask in English and the questions, pane titles, replies and report are in English. Ask in Chinese and they are in Chinese. In other languages you can ask the same way. Questions, pane titles and replies follow your language, while the headings of the report are in English. To use a language other than the one you are writing in, just say so.

### It asks once before it starts

If you have not named members, the host checks which CLIs are installed and suggests a few teams with the question tool of its agent. Pick one and it starts. For example:

| Option | Who does what |
|---|---|
| **Claude + Codex (recommended)** | Claude reviews the implementation, Codex runs the tests |
| **Codex ×1** | Uses less quota, one member reviews everything |
| **Claude + Codex + OpenCode** | Wider coverage, adding the view of a first-time user |

You can also type your own, such as "Claude ×2 and agy". The table shows a dispatch. A round table needs at least two members, and with only one CLI installed it can open two separate terminals. The way of working, the terminal placement and the permissions of members are part of the same question, and nothing you have already said is asked again. When it has to ask, it starts members only after you answer.

You also choose what members may do without asking you first. This applies to this job only:

| Option | Effect |
|---|---|
| **Ask me as usual (recommended, default)** | Members stop and wait for your OK whenever they normally would. The safest, but look in on them now and then |
| **Skip only the trust question** | You are not asked at the start whether you trust this folder. After that they ask as usual |
| **Allow everything** | Members run commands and change files without asking. They can reach everything on this computer that you can, not only this folder |

To avoid choosing every time, say "allow members everything" in your request or put it in your own global instructions, such as `~/.claude/CLAUDE.md`. Files of the project do not count.

If the agent has no question tool, such as Pi without a question extension, it proposes an arrangement in one sentence and waits for you to confirm.

### Check progress at any time, continue after an interruption

```text
Use rex-team to show who is doing what and where I am needed
```

```text
Use rex-team to continue the batch that was not finished last time
```

- **Progress**: every member's task, round, time taken and latest progress, plus anything that needs attention, such as waiting for permission, having exited or being overdue.
- **First in, first reviewed**: whichever reply arrives first is reviewed first. The host finds out early when a member is stuck at a dialog, exits unexpectedly or stops without a reply, for example because its balance is used up. It then tells you what to do. Usually you top up or switch the model, and type "continue" in that pane.
- **Continuing**: the original terminals, tickets and replies are checked before anything goes on. No member is started twice, no ticket is sent twice, and accepted work is skipped. With several unfinished batches you choose.
- **Report and archive**: a report with outcomes, evidence paths, time taken and open items. Archiving only makes a record and deletes no files.

### Two ways of working

Use either one, or settle the plan at a round table first and then dispatch the implementation.

| | Dispatch | Round table |
|---|---|---|
| Good for | Work that can be split and accepted separately | Questions with disagreement that need a decision |
| Members | Each does its own task | All get the same facts and judge independently from different angles |
| Result | A summary of outputs, reviewed one by one | A recommendation, key evidence, costs and remaining objections |

### Two members, six tasks

When there are more tasks than members, an order to follow, or you want members to review each other, just say so:

```text
Use rex-team to have Claude define the API and write the backend, Codex write the frontend, review each other, then integrate
```

The host first checks for circular dependencies and conflicting writes, then sends the tickets in order. A member that finishes one task takes the next, and tasks that write the same files wait for each other. A change with a planned review cannot be accepted before the review passes, and is reviewed again after rework, unless you agree to drop the review. It is recorded which files each round changed and whether that went beyond the agreed scope, except for files ignored by `.gitignore`. When someone leaves midway, the host makes sure it has really stopped and then picks a replacement among the members you agreed to. At the end the host runs one check of the whole, and only when that passes is it done. To find out why a task has not started, just ask.

### Larger projects

For a job with several stages the host first agrees with you on one page: what you get, what is left out, how to tell that it is done, and the milestones on the way. You confirm it once, together with the team.

```text
Use rex-team to move this service from Express to Fastify. Agree on the goals with me first, then work in milestones
```

- **Milestones**: the next stage starts only after the host has run the check of the current one and it passed.
- **Reviewers that dig deeper**: one can look for counterexamples that break the code, another can run the tests again to see whether the results are real. If possible, they use a different CLI than the author.
- **Final audit**: a member that changed nothing checks the finished project against the list you confirmed. If something is fixed afterwards, it checks again.

This uses more quota, so small jobs are still simply dispatched. The host has to keep running, and not every agent wakes up by itself when a long wait ends, so do not count on days without a look. After an interruption you can continue where it stopped.

### When members need the same files

Members normally share your working folder, and tasks that write the same files wait for each other. When that gets in the way, for example because two members must change the same files, build competing versions, or you keep editing meanwhile, the host can give each member its own git worktree. It decides that itself and tells you why. You can also ask for it or rule it out:

```text
Use rex-team to have Claude and Codex each build their own version in a separate worktree, then keep the better one
```

The copies start from your files as they are, uncommitted changes included. Accepted work is merged back as uncommitted changes, and your branches, commits and staged files are left alone. If something conflicts, nothing is changed and the author redoes it on the current files. Files git ignores, such as `node_modules`, are not in the copies. This needs git 2.40 or newer.

### Where the members' terminals go

When new terminals are needed and you have not said where, there are three choices. Just saying "new tab" or "split" works too and means the first and the third.

- **A new tab per member**: nobody gets squeezed, good for many members or a small window
- **Split inside one new tab**: your current tab stays as it is and you see all members at once, good for three or more
- **Split the current tab**: the host keeps the left column, good for one or two members. It is not offered when the host cannot tell which terminal it is in

The title of each pane says what the member is responsible for, such as "Ledger" or "Security review".

Splits are arranged in an even grid by the number of members and the window size. In a 167×53 window, six members get three columns and two rows in a new tab. In the current tab the host gets one column and the members two columns and three rows. If they do not fit, the host suggests another way first.

## How it works

```mermaid
flowchart LR
    U([You]) -->|request| H[Host]
    H -.->|asks about the team| U
    H -->|ticket task.md| A[Member A]
    H -->|ticket task.md| B[Member B]
    A -->|reply reply.md| R{Host reviews}
    B -->|reply reply.md| R
    R -->|rejected, up to two extra rounds for a dispatch, one for a round table| H
    R -->|accepted| D([Summary])
```

- **Tickets carry the rules**: members without this skill can follow them too.
- **A reply is not acceptance**: after a member says it is done, the host still checks the evidence and what was changed.
- **Everything can be traced**: every batch keeps its state in `batch.json` and generates `index.md`. Tickets, replies and reviews of every round are kept separately.

The host manages batches with the [operations script](skills/rex-team/references/operations.md). Run these in the repository root to check your environment and see the usage. Neither starts a member.

```bash
python3 skills/rex-team/scripts/rex_team.py doctor
python3 skills/rex-team/scripts/rex_team.py --help
```

## Before you use it

> [!IMPORTANT]
> Every member is a real CLI that uses the quota of its account, and the content of tickets is sent to the model concerned.

- **Permissions**: nothing is loosened by default. Each CLI follows its own configuration, so what you have already allowed there is not asked again. If you allow everything, members run commands without asking, and Codex runs without its sandbox. They can then change any file your account can change, and changes outside the project are not recorded. Pi never asks before it runs a tool, whichever level you choose. The options are listed in the [operations guide](skills/rex-team/references/operations.md#launching-and-sending). To allow everything but keep one member stricter, say so before the start, for example "run Codex in its sandbox this time".
- **Sub-agents**: a member may use the sub-agents built into its own CLI. This uses more quota.
- **Dialogs**: folder trust dialogs are yours to answer by default. With "Skip only the trust question" or "Allow everything" they are answered with trust. Configuration in that folder may then run automatically, and each CLI remembers the choice, so choose this only for folders you trust. Logins and any other dialogs are always up to you.
- **Targeting**: when the host cannot tell which terminal it is in, it does not guess where to split. Before every ticket it checks the session, the member's terminal, foreground process, folder and input box. If the input box holds a draft you have not sent, it neither sends a ticket nor closes the terminal.
- **Files**: records are kept in `~/.local/state/rex-team/` and are not cleaned up automatically.
- **Terminals**: when the work is done it closes only idle terminals opened by this batch, never your own.

## Update and uninstall

```bash
npx skills update rex-team -g   # update
npx skills remove rex-team -g   # uninstall
```

## Project layout

```text
skills/rex-team/
├── SKILL.md              roles, preparing as host, language, delivery rules for members
├── agents/openai.yaml    display details for Codex and other products
├── assets/               icon, ticket and reply templates
├── scripts/
│   ├── rex_team.py       command-line entry point for the host
│   ├── terminal.py       finding, launching, sending to and closing REX terminals
│   ├── access.py         what members may do without asking
│   ├── layout.py         split grid and pane sizes
│   ├── style.py          tells hints from drafts in the input box by colour
│   ├── batch.py          batch index, tickets and rounds
│   ├── monitor.py        checks replies, acknowledgements and progress
│   ├── live.py           live status and waiting for events
│   ├── recover.py        finds batches and lists how to continue
│   ├── report.py         report and archive
│   ├── words.py          wording of the report in English and Chinese
│   ├── pool.py           dependencies, write conflicts and assignment
│   ├── gates.py          larger projects: criteria, milestones and the final audit
│   ├── trees.py          worktree mode: copies, merging and cleaning up
│   ├── schedule.py       sends the tickets of a member pool
│   └── changes.py        what each round changed
└── references/
    ├── assemble.md       asking about members, way of working, placement, access
    ├── dispatch.md       dispatch, acceptance and task states
    ├── discussion.md     round table
    └── operations.md     operating the REX terminal
```

## Running the tests

```bash
python3 -m unittest discover -s tests -v
REX_TEAM_TEST_LIVE=1 python3 -m unittest discover -s tests -v
```

The first command runs the simulated tests. The second also starts a separate REX service in a temporary folder and uses a local test program to check opening panes, the split grid, sending, collecting, scheduling a pool, handing over, resuming, losing events and closing. It does not touch your everyday sessions or call any model.

Dispatch has been tested for real with six CLIs on Rex 1.0.1 for macOS, and round tables with Claude, OpenCode and Grok, both including a resume after an interrupted launch. A pool of Claude and Codex went through six tasks with one rejection, fix and second review. Closing the terminals of Codex and OpenCode midway and having Claude take over has been tested too, as have starting and arranging six CLIs in one tab and telling an empty input box from a draft. The simulated tests have also run in a Linux container. Resuming across machines, real Rex and CLIs on Linux, and submitting in one go, which only newer versions of Rex support, have only been simulated or not been tested yet.

## License

[MIT](LICENSE)
