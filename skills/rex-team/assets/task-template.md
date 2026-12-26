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
$mode_rules

## 验收和交付

$acceptance
产物 $output。结论正文最多 $limit 字，元信息与附件另计。截止条件为 $deadline。
$followup

## 成员交付

$rules

## 回执模板

在本轮目录写 reply.tmp，替换括号内的提示文字，首行状态三选一。确认无误且目标不存在后在同目录更名为 `$reply`。

$reply_template
