"""Summaries and archive records. Neither deletes files nor touches terminals."""

import batch
import live
import monitor
from batch import now, one_line, read_file, require

LABELS = {
    "planned": "未启动",
    "launching": "启动未确认",
    "binding": "绑定未完成",
    "prepared": "未投递",
    "sending": "投递未确认",
    "sent": "未收到回执",
    "received": "处理中，未收到回执",
    "pending": "待收回执",
    "review": "待主持人复核",
    "failed": "未通过",
    "blocked": "受阻",
    "accepted": "已验收",
}


def duration(value):
    if value is None:
        return "未知"
    minutes, rest = divmod(value, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours} 小时 " if hours else "") + (f"{minutes} 分 " if minutes else "") + f"{rest} 秒"


def verdict(root, ident, item):
    """First line of a filed receipt, or why it can't be used as evidence any more."""
    if "receipt" not in item:
        return None, None
    path = root / ident / f"r{item['round']}" / "reply.md"
    try:
        text, seen = read_file(path)
    except (OSError, ValueError) as exc:
        return None, f"回执无法读取 {exc}"
    if seen != item["receipt"]:
        return None, f"回执在登记后发生变化 {path}"
    return text.splitlines()[0], None


def markdown(root, data, errors):
    count = live.overview(data)
    gaps, problems, panes, body = [], [], [], []
    for ident, task in data["tasks"].items():
        body += ["", f"### {ident}  {task['agent']}  {task['goal']}", "", f"- 范围  {task['scope']}"]
        for item in [*task["history"], task]:
            folder = root / ident / f"r{item['round']}"
            line, problem = verdict(root, ident, item)
            label = LABELS.get(item["state"], item["state"])
            body.append(f"- 第 {item['round']} 轮  {label}")
            if item.get("followup"):
                body.append(f"  - 追问  {item['followup']}")
            body.append(f"  - 结论  {line or '无'}")
            if item.get("note"):
                body.append(f"  - 主持人记录  {item['note']}")
            if "ticket" in item:
                body.append(f"  - 工单  `{folder / 'task.md'}`")
            if "receipt" in item:
                body.append(f"  - 回执  `{folder / 'reply.md'}`")
            body.append(f"  - 耗时  {duration(live.elapsed(item))}")
            if problem:
                problems.append(f"{ident} 第 {item['round']} 轮  {problem}")
        if task["state"] != "accepted":
            gaps.append(f"{ident}  {LABELS.get(task['state'], task['state'])}")
        if task.get("abandoned"):
            problems.append(f"{ident}  曾有未投递就消失的终端 {', '.join(task['abandoned'])}")
        if task.get("created") and not task.get("closed"):
            panes.append(f"{ident}  {task['block']}")
    problems += [f"{i}  {e}" for i, e in errors.items() if not any(p.startswith(i) for p in problems)]
    lines = [
        f"# {data['id']}  {data['goal']}",
        "",
        f"生成于 {now().isoformat(timespec='seconds')}，依据 batch.json 和各轮回执。",
        "",
        f"- 进度  已验收 {count['accepted']}/{count['total']}，待审 {count['review']}",
        f"- 协作方式  {'圆桌' if data['mode'] == 'discussion' else '派活'}",
        f"- 分工来源  {data['source']}",
        f"- 项目  `{data['project']}`",
        f"- 创建时间  {data.get('created_at') or '未知'}",
        f"- 截止条件  {data['deadline']}" + (f"（{data['deadline_at']}）" if data.get("deadline_at") else ""),
    ]
    if data.get("archived"):
        lines.append(f"- 归档  {data['archived']['at']}  {data['archived']['note']}")
    lines += ["", "## 未决项", ""] + ([f"- {g}" for g in gaps] or ["无"])
    lines += ["", "## 异常", ""] + ([f"- {p}" for p in problems] or ["无"])
    if panes:
        lines += ["", "## 没有关闭记录的终端", "", *(f"- {p}" for p in panes)]
    lines += ["", "## 分工与各轮结论", *body]
    return "\n".join(lines) + "\n", gaps, problems, panes


def report(directory):
    data, result = monitor.scan(directory)
    root = batch.locate(directory)
    text, gaps, problems, panes = markdown(root, data, result["errors"])
    batch.atomic_write(root / "report.md", text)
    return {
        "batch": str(root),
        "report": str(root / "report.md"),
        "complete": not gaps,
        "gaps": gaps,
        "problems": problems,
        "open_panes": panes,
    }


def archive(directory, note):
    """Record when and why a batch was put away. Doing it again changes nothing."""
    note = one_line(note)
    errors = monitor.scan(directory)[1]["errors"]
    with batch.locked(directory) as (root, data):
        states = {ident: task["state"] for ident, task in data["tasks"].items()}
        busy = ("launching", "binding", *monitor.DELIVERED, "review")
        again = bool(data.get("archived"))
        if not again:
            require(not errors, f"有异常回执，请先处理 {errors}")
            left = {i: s for i, s in states.items() if s in busy}
            require(not left, f"仍有运行中或待审任务，请先处理 {left}")
            data["archived"] = {"at": now().isoformat(timespec="seconds"), "note": note}
            batch.save(root, data)
        return {
            "batch": str(root),
            "archived": data["archived"],
            "already": again,
            "unresolved": {i: s for i, s in states.items() if s != "accepted"},
        }
