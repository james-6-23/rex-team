# $key

成员 $agent，完整 block 为 `$block`。主持人 $host，REX 会话 $session。
工作目录为 `$project`。本轮交付目录为 `$directory`。

## 任务

批次目标为 $batch_goal

你的任务是 $goal

## 背景与输入

$inputs

## 范围与禁区

$scope
保留现有改动，未经授权不得切换分支、清理、提交或推送。
不得读取、复制或移动登录凭据和 CLI 的个人配置。除非上面写明，不得启动其他 Agent、终端会话或后台服务。需要时写 blocked 说明。
$mode_rules

## 验收和交付

$acceptance
产物 $output。回执的「结论」小节最多 $limit 字，汉字每个算一字，连续的英文或数字算一字，标点不计。其他小节只列要点，不得把正文移过去。截止条件为 $deadline。
$followup

## 成员交付

$rules

## 接单与进展

这两份文件可选，写不了就跳过，不影响交付。只写本轮目录，写好临时文件再更名，写回执后不再更新。

核对工单无误后执行一次，表示已接单。

```sh
printf '{"key":"%s","block":"%s","at":"%s"}\n' '$key' '$block' "$$(date -u +%Y-%m-%dT%H:%M:%SZ)" > '$directory/ack.tmp' && mv '$directory/ack.tmp' '$directory/ack.json'
```

进入新阶段或需要协助时更新进展，不需要定时汇报。替换末尾两个参数，依次是阶段（40 字内，需要协助时固定写 blocked）和摘要（一句话，200 字内，不含双引号和反斜杠）。摘要不写凭据、终端原文或其他成员的答案。

```sh
printf '{"key":"%s","block":"%s","at":"%s","stage":"%s","summary":"%s"}\n' '$key' '$block' "$$(date -u +%Y-%m-%dT%H:%M:%SZ)" '阶段' '摘要' > '$directory/progress.tmp' && mv '$directory/progress.tmp' '$directory/progress.json'
```

## 回执模板

在本轮目录写 reply.tmp，替换括号内的提示文字，首行状态三选一，前三行之间不空行。确认无误且目标不存在后在同目录更名为 `$reply`。

$reply_template
