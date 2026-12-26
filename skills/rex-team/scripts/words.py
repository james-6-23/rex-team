"""Wording of the report, which the user reads. Everything else the scripts print is for the host.

The English text is the key. Languages without a table get English.
"""

LABELS = {
    "planned": "not started",
    "launching": "launch not confirmed",
    "binding": "pane not registered",
    "prepared": "not sent",
    "sending": "sending not confirmed",
    "sent": "no reply yet",
    "received": "in progress, no reply yet",
    "pending": "reply overdue",
    "review": "waiting for the host's review",
    "failed": "not passed",
    "blocked": "blocked",
    "accepted": "accepted",
    "dropped": "dropped",
    "handed_over": "handed over",
}

ZH = {
    # States
    "not started": "未启动",
    "launch not confirmed": "启动未确认",
    "pane not registered": "绑定未完成",
    "not sent": "未投递",
    "sending not confirmed": "投递未确认",
    "no reply yet": "未收到回执",
    "in progress, no reply yet": "处理中，未收到回执",
    "reply overdue": "待收回执",
    "waiting for the host's review": "待主持人复核",
    "not passed": "未通过",
    "blocked": "受阻",
    "accepted": "已验收",
    "dropped": "已放弃",
    "handed over": "已交接",
    # Small pieces
    ", ": "、",
    "none": "无",
    "None": "无",
    "unknown": "未知",
    "unassigned": "未分配",
    "added": "新增",
    "modified": "修改",
    "deleted": "删除",
    "{hours} h": "{hours} 小时",
    "{minutes} min": "{minutes} 分",
    "{seconds} s": "{seconds} 秒",
    "{text} ({detail})": "{text}（{detail}）",
    # Header
    "Generated {at} from batch.json and the replies of each round.": (
        "生成于 {at}，依据 batch.json 和各轮回执。"
    ),
    "Progress": "进度",
    "{accepted}/{total} accepted, {review} in review": "已验收 {accepted}/{total}，待审 {review}",
    "Mode": "协作方式",
    "round table": "圆桌",
    "dispatch": "派活",
    "Team chosen by": "分工来源",
    "Workspace": "工作区",
    "one git worktree per member": "每名成员一个 git worktree",
    "Project": "项目",
    "Created": "创建时间",
    "Deadline": "截止条件",
    "Archived": "归档",
    # Sections
    "Integration": "集成验收",
    "Open items": "未决项",
    "Problems": "异常",
    "Panes with no record of being closed": "没有关闭记录的终端",
    "Tasks and rounds": "分工与各轮结论",
    "Done when": "完成标准",
    "Not included": "不包含",
    "Milestones": "里程碑",
    "Check": "检查方法",
    "Checked together with the whole batch, see Integration": "随整批一起检查，见集成验收",
    # Integration
    "passed": "通过",
    "failed, affecting {tasks}": "未通过，涉及 {tasks}",
    "Not recorded": "未登记",
    "This result is for an older version. Integrate again after the updates": (
        "上述结论对应旧版本，任务有更新后需重新验收"
    ),
    "the current version has no integration result": "当前版本还没有集成验收结论",
    "integration failed": "集成验收未通过",
    # Tasks
    "Scope": "范围",
    "Depends on": "前置任务",
    "Reviews": "审查对象",
    "Focus": "审查重点",
    "counterexamples": "找反例",
    "evidence": "核实证据",
    "Final audit of the whole batch": "整批的最终验收",
    "Milestone": "里程碑",
    "{task} audited an older version": "{task} 验收的是旧版本",
    "Round {round}": "第 {round} 轮",
    "not judged, replaced by round {round}": "未验收，已由第 {round} 轮取代",
    "Version reviewed": "审查版本",
    "Follow-up": "追问",
    "Conclusion": "结论",
    "Changes": "改动",
    "Merged": "已合入",
    "Could not be merged": "未能合入，冲突文件",
    "In the scope of {task}, author unknown": "落在 {task} 的范围内，无法确定作者",
    "Host's note": "主持人记录",
    "Ticket": "工单",
    "Reply": "回执",
    "Time taken": "耗时",
    # Problems
    "{task} round {round}: changes outside the declared scope  {files}": (
        "{task} 第 {round} 轮期间有声明范围外的改动  {files}"
    ),
    "{task} round {round}: {reason}": "{task} 第 {round} 轮  {reason}",
    "handed over midway by {member}, {note}": "由 {member} 中途交接，{note}",
    "{task}: panes that vanished before a ticket was sent  {panes}": "{task}  曾有未投递就消失的终端 {panes}",
    "{task}: the ticket or reply is damaged, {reason}": "{task}  工单或回执异常，{reason}",
    "cannot read the reply, {reason}": "回执无法读取，{reason}",
    "the reply changed after it was registered, {path}": "回执在登记后发生变化，{path}",
    "the reply has no Conclusion section, so its length cannot be checked": "回执缺少结论小节，无法核对字数",
    "the conclusion has {count} words, over the limit of {limit}": "结论 {count} 字，超过上限 {limit} 字",
    # Changes
    "no record of changes": "没有改动记录",
    "no files changed": "没有文件改动",
    "{count} files in all": "等共 {count} 个文件",
    "Round {round}: {reason}. Edits out of scope or after delivery cannot be detected, check by hand": (
        "第 {round} 轮{reason}。无法自动发现越界和交付后的改动，请人工核对"
    ),
    "accepted, but not merged into the project": "已验收，尚未合入项目",
    # Why a task waits
    "waiting for the check of milestone {number}": "等待里程碑 {number} 检查通过",
    "waiting for {task} to be merged": "等待 {task} 合入项目",
    "waiting for {task} to be accepted, now {state}": "等待 {task} 验收，当前{state}",
    "waiting for {task} to deliver work to review, now {state}": "等待 {task} 交回待审改动，当前{state}",
    "conflicts with {task}, {reason}": "与 {task} 冲突，{reason}",
    "both write {path}": "写入范围重叠 {path}",
    "one writes what the other reads, {path}": "一方写入另一方的输入 {path}",
}


def say(lang, text, **values):
    """Fill in one template, in the language of the batch when there is a table for it."""
    if lang.lower().split("-")[0] == "zh":
        text = ZH.get(text, text)
    return text.format(**values) if values else text
