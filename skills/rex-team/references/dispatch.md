# Dispatch and acceptance

First list dependencies, owners, write scopes and how each task will be accepted. Write goals and criteria that can be followed as they stand. With a vague ticket, members widen the scope themselves. Run work that can be accepted separately in parallel. Let one person settle shared interfaces first, and name a single writer each for lock files, migrations, generated files and the final integration. Share one working tree by default. When a shared tree would get in the way, the host may choose worktree mode, see below. Never stash, reset, clean, switch branches, rebase, commit, push or clean up someone else's changes without permission.

## Example ticket

Fill in the [batch plan](operations.md) with real content. The script writes the ticket from the template and adds the delivery rules.

- The ID is (batch)/T-01/r1, the host (full ID), the member's block (full ID) and the folder (absolute path).
- The goal is to check whether the SSE parser of an AI API testing tool handles events that span packets. Read only source and existing tests, and do not call a real paid API.
- Build an event that spans packets from a local fixture. Record what was expected, what happened, the command to reproduce it and the code location. Write reports and temporary data only in (this round's folder).
- Deliver (folder)/reply.md with a conclusion of at most 300 words. Accepted if it can be reproduced and nothing in the project was written. If something is missing in the environment, report blocked. The deadline is (time or budget).

## Collecting a batch

1. First record the baseline of the working tree, staged and untracked content and the results of related tests. Send items one by one by the index and record their state by the table below (commands in [REX operations](operations.md)). Drop repeated notices by batch, task and round.
2. Collect replies with status and record their modification time and hash. Read the actual reply and output, and look at the member's terminal with probe --show for corrections made after the reply was final. Check once more before finishing acceptance. A change counts as editing a final reply, so keep everything as it is, note it, and do not accept by the original conclusion. Compare baseline, current changes and task scope. When several people share a folder, a difference alone does not prove who made it. Rerun high-risk checks yourself. For a read-only task check whether the evidence supports the conclusion. Finding product defects can be a successful review.
3. If a reply says done but your review fails, reject it and write down the counterexample. Open a new round only for the member concerned and limit what is to be fixed. Each task gets at most two extra rounds, not counting rounds reopened because a block was lifted. If it still fails, record the failure and let the user decide. When work conflicts, pause overlapping writes and keep everything as it is. If a dependency is not accepted, note what it affects downstream.
4. Once everything is in, run the integration check and then report as one. If a reply is still missing at the deadline, look at the pane once. If there is real progress, extend once and note it in the index. If not, record it as pending. Interrupting early is recorded as pending too. Report what was delivered, what is missing, the path of the index and the next step. Never present partial completion as the whole batch having passed.

## Member pool

Use it when there are more tasks than members, when tasks depend on each other or when members review each other's work. List each task's prerequisites, what it reads and writes and who may take it before you create the batch (fields and commands in [REX operations](operations.md)).

For example, Claude settles the interface, both write one half and review each other, and the parts are integrated at the end.

| ID | Task | May take it | When it can start |
|---|---|---|---|
| T-01 | Settle the interface | M01 | Right away |
| T-02 / T-03 | Implement backend / frontend | M01 / M02 | Once T-01 is accepted |
| T-04 / T-05 | Review backend / frontend | Anyone but the author | Once that implementation is delivered with a done reply |
| T-06 | Integrate | Anyone | Once T-02 and T-03 are accepted |

- A dependency is released only when the host accepts it. A delivered reply is not enough. A failure affects only what is downstream of it.
- Tasks run one after another when their write scopes overlap or one writes what the other reads. Delivered changes that are not accepted yet keep their write scope. A task without reads or writes is treated as covering the whole project and will almost always run alone, so state them whenever you can. Name a single writer each for lock files, migrations and generated files. These declarations only order the work. They cannot stop a member from writing elsewhere.
- A task with a review (review_of) cannot be accepted before that review is, and an author is never sent to review its own work. A reviewer who takes over the rework becomes an author too. The second review then goes to another eligible member, and waits if there is none. The review and the implementation are judged separately. A review that found defects can be accepted.
- When a defect is confirmed, accept the review first, then mark the reviewed task failed and revise it. The fix goes back to the original author. Once the new version is delivered the old review no longer holds. Revise the review to check again, and accept the implementation after it passes.
- For a task that will not be done, get the user's consent and mark it dropped, which releases its scope. Dropping a review means skipping it. Dropping a prerequisite leaves everything downstream waiting.
- The state of the project is recorded before and after every delivery to list what the round changed, untracked files included, files ignored by .gitignore not included. outside_scope lists changes outside the declared scope. They may come from a member or from the user, so check each one before accepting. other_scope lists changes inside the declared scope of another task that was out at the same time, by task. They are usually that member's own work, but the script cannot tell who wrote them, so compare them with that member's reply. If files change again after delivery, the work can be neither reviewed nor accepted. Restore them or open a new round. unverified lists tasks whose state could not be recorded. The script cannot notice out-of-scope or later edits there and will not block acceptance, so check by hand before you mark them.
- When a member leaves with a ticket out, the files it may write are frozen. Make sure it has really stopped, then use handover to pass the task to a replacement. Replacements come only from eligible_members. If nobody fits, ask the user, and do not widen the list yourself. The old round and whatever was left behind go into the new ticket. A late reply to the old round does not count as delivery.
- Accepting every task does not make the whole batch usable. The host runs one integration check itself against the goal of the batch and records the result with integrate. If it fails, name the affected tasks, have them fixed and reviewed, then integrate again.

## Larger projects

A member pool can carry a project of several stages. Use this when later work builds on earlier work that has to run as a whole first, when the job will take hours rather than minutes, or when the user asks for it. For anything smaller it only costs quota and time, so just dispatch. The host decides, as with worktree mode, and the two can be combined.

**Agree on a brief before anything starts.** Look at the project first, then write one page in the user's language: what will exist afterwards, what is left out (excluded), how anyone can tell that it is done (criteria), the milestones and who does the final audit. Describe results, not how to build them. Every criterion needs a check with a clear answer, such as a command and its expected result. "Works well" is not one. Ask only about gaps that change the result, and suggest an answer for each. Show the brief and let the user confirm it together with the team, see [Assembling the team](assemble.md). If the user changes the goal later, stop, agree on a new brief and create a new batch for what is left.

**Milestones.** Two to four are usually enough. Each ends with something that runs and can be checked, not with "backend finished". Tasks of the next milestone go out only after the host has run the check of the current one in the project and recorded it as passed. If the check fails, name the tasks that caused it, have them fixed and reviewed, then check again. Tell the user briefly at each milestone what works now and what comes next. Do not wait for an answer unless something in the brief no longer holds.

**Reviews with a focus.** An ordinary review reads the change. Two others go further, and a task may have more than one:

- counterexamples: the reviewer tries to break it. Use it for parsing, money, permissions, concurrency, data migration and whatever else is costly when wrong.
- evidence: the reviewer runs the checks again and looks for skipped, weakened or faked ones. Use it when acceptance rests on tests or measurements that the author wrote.

Do not put both on every task. Where possible schedule picks a reviewer with another CLI than the author's.

**Final audit.** One task with audit goes to a member that has not been given any change. It starts when everything else is accepted, and checks the criteria one by one in the finished project. Plan the team for this: with two members, one of them builds and the other reviews and audits. Accept the audit once its evidence holds, even if it found defects. Then run the integration check yourself, and judge by both. If a defect is confirmed, record the integration as failed with the tasks concerned. After the fix the audit has to look again before the batch can pass.

The team runs only as long as the host does. If your agent is not woken when a background command ends, say so before a long project, and do not promise that it will finish unattended. After an interruption resume shows the brief and which milestone is next.

## Worktree mode

Every member works in its own copy of the project, a git worktree, and the host merges what it accepts. Whether to use it is the host's decision. Do not add a question for it. When you repeat the arrangement before starting, say in one sentence that you use it and why. If the user asked for it or against it, follow that.

Use it when at least one of these holds:

- Two or more tasks have to change the same files and waiting for each other would cost much time.
- Two members each build a version of the same thing and only one is kept.
- The user keeps editing the project meanwhile, or half-finished changes of one member would break the checks of another.

Keep the shared tree when tasks split cleanly by file, when they mostly depend on each other, for reviews without changes and for small jobs. Also keep it when the checks need files git ignores, such as installed dependencies, local configuration or a database, because copies do not have them. Do not copy credentials into a worktree to get around this. It needs a member pool, a git repository with at least one commit, git 2.40 or newer and a project on this machine.

What changes compared with the shared tree:

- Copies start from the project as it is, uncommitted and untracked files included. No branch is created, and nothing is committed to a branch of the user.
- Overlapping writes no longer queue. overlaps in the output of create lists tasks that write the same files, which is where merging may conflict. Settle shared interfaces first here too.
- A delivery is saved the moment the reply is collected. Later edits in the copy do not count. A reviewer finds the delivered version in its own copy.
- Accepting does not bring the work into the project. Run merge for each accepted task that is not a review, in the order later work needs it. Dependent tasks wait for the merge.
- merge leaves uncommitted changes in the project and does not touch the index. On a conflict it changes nothing and names the files. Then revise the task, and its author redoes the change on the current project. This is not counted as an extra round, and the review has to be repeated. If the two sides want different things, ask the user instead.
- merge takes everything the task changed, also outside its declared scope. Look at outside_scope before accepting.
- To keep one of two versions, accept and merge one and mark the other dropped.
- Run the integration check in the project itself, after everything is merged.
- When all is delivered and the panes are closed, run clean. It removes the copies and saves work that was never merged as patches in the batch folder. Tell the user about any patches.

## Task states

| State | When to record it | Next step |
|---|---|---|
| sent | The ticket was submitted | Look at the screen or program_status |
| received | The member is seen working on this ticket | Wait for the reply |
| review | A done reply with a matching identity arrived | Review it |
| accepted | The review passed | Finished. In worktree mode merge it |
| failed | The reply says failed, or was rejected | Open a new round and send it, or let the user decide |
| blocked | The reply says blocked | Open a new round once what was missing is there |
| dropped | The user agreed not to do it | Finished, but does not satisfy anything downstream |
| pending | No reply at the deadline | Report the gap. A late reply goes to review |
