# $key

You are member $agent and your full block is `$block`. The host is $host in REX session $session.
Work in `$project`. The folder for this round is `$directory`.

Language of the user is `$language`. Write the text of your reply, your progress notes and any document made for the user in that language. Keep the section headings of the reply, the first words done, failed and blocked, and the KEY and BLOCK lines exactly as in the template. Code, code comments and project files follow the conventions of the project.

## Task

Goal of the batch: $batch_goal

Your task: $goal

## Background and inputs

$inputs

## Scope and limits

$scope
Keep existing changes. Do not switch branches, clean up, commit or push unless you are authorised to.
Do not read, copy or move login credentials or the personal configuration of any CLI. You may start sub-agents with the built-in feature of your own CLI, as described under Member delivery. Do not start other CLIs, terminal sessions or background services unless it says so above. If you need one, reply blocked and explain.
$mode_rules

## Acceptance and delivery

$acceptance
Output: $output. The Conclusion section of the reply has at most $limit words. Each Chinese character or Japanese kana counts as one word, so does each run of letters or digits, and punctuation does not count. Other sections only list key points. Do not move the main text there. Deadline: $deadline.
$followup

## Member delivery

$rules

## Taking on the task and reporting progress

Both files are optional. Skip them if you cannot write them, delivery is not affected. Write only in the folder of this round, write a temporary file first and then rename it, and stop updating once the reply is written.

Once you have checked the ticket, run this one time to say you have taken it on.

```sh
printf '{"key":"%s","block":"%s","at":"%s"}\n' '$key' '$block' "$$(date -u +%Y-%m-%dT%H:%M:%SZ)" > '$directory/ack.tmp' && mv '$directory/ack.tmp' '$directory/ack.json'
```

Update progress when you enter a new stage or need help, not on a schedule. Replace the last two arguments. The first is the stage, up to 40 characters, and always blocked when you need help. The second is a one-sentence summary, up to 200 characters, with no double quotes, single quotes or backslashes. Leave out credentials, raw terminal output and the answers of other members.

```sh
printf '{"key":"%s","block":"%s","at":"%s","stage":"%s","summary":"%s"}\n' '$key' '$block' "$$(date -u +%Y-%m-%dT%H:%M:%SZ)" 'STAGE' 'SUMMARY' > '$directory/progress.tmp' && mv '$directory/progress.tmp' '$directory/progress.json'
```

## Reply template

Write reply.tmp in the folder of this round. Replace every hint in brackets, start the first line with one of the three states, and leave no blank lines between the first three lines. When everything is right and the target does not exist yet, rename it in the same folder to `$reply`.

$reply_template
