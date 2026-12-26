"""Private, host-owned batches. Only batch.json is authoritative."""

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from string import Template

SKILL = Path(__file__).resolve().parents[1]
BASE = Path.home() / ".local/state/rex-team"
AGENTS = ("claude", "codex", "opencode", "agy", "pi", "grok")
TASK_ID = re.compile(r"(?:T-\d{2,}|D-01/M\d{2,})")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def one_line(value):
    require(isinstance(value, str) and value.strip() and value.isprintable(), "需要非空单行文本")
    return value


def atomic_write(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def read_file(path):
    """Read only a single regular file. Never follow a receipt link or wait on a FIFO."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, f"异常文件 {path}")
        data = f.read()
        require(st.st_mtime_ns == os.fstat(fd).st_mtime_ns, f"读取期间文件变化 {path}")
    return data.decode(), {"sha256": hashlib.sha256(data).hexdigest(), "mtime_ns": st.st_mtime_ns}


def private_dir(path):
    st = path.lstat()
    require(
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
        f"目录非私有或是链接 {path}",
    )


def prepare(plan, project, host):
    mode, layout = plan["mode"], plan["layout"]
    require(mode in ("dispatch", "discussion"), "mode 只能是 dispatch / discussion")
    require(layout in ("tabs", "shared", "here"), "layout 只能是 tabs / shared / here")
    specs = plan["tasks"]
    discussion = mode == "discussion"
    require(
        isinstance(specs, list) and len(specs) >= (2 if discussion else 1),
        "至少需要一名成员，圆桌至少需要两名独立成员",
    )
    tasks, reused = {}, set()
    for i, spec in enumerate(specs, 1):
        ident = f"D-01/M{i:02d}" if discussion else f"T-{i:02d}"
        agent = one_line(spec["agent"])
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", agent), "无效 CLI 名称")
        block = spec.get("reuse")
        if block is not None:
            require(
                not discussion and block not in reused and block != host,
                "圆桌首轮、主持人或重复 block 不可复用",
            )
            reused.add(one_line(block))
        elif layout == "here":
            require(host, "当前 tab 分屏必须明确主持人 block")
        limit = spec.get("limit", 400 if discussion else 300)
        require(type(limit) is int and limit > 0, "字数必须是正整数")
        root = (project / spec.get("project", ".")).resolve(strict=True)
        require(root.is_dir() and (not discussion or root == project), "请核对任务目录或圆桌共享项目")
        task = {k: one_line(spec[k]) for k in ("goal", "scope", "acceptance")}
        task.update(
            agent=agent,
            project=one_line(str(root)),
            reuse=block,
            limit=limit,
            output=one_line(spec.get("output", "本轮回执和必要附件")),
            state="planned",
            round=1,
            history=[],
            trust_actions=[],
        )
        tasks[ident] = task
    return {
        "mode": mode,
        "layout": layout,
        "tasks": tasks,
        "project": one_line(str(project)),
        "goal": one_line(plan["goal"]),
        "inputs": one_line(plan["inputs"]),
        "deadline": one_line(plan["deadline"]),
        "source": one_line(plan["source"]),
    }


def create(data):
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_dir(BASE)
    root = Path(tempfile.mkdtemp(prefix="B-", dir=BASE)).resolve()
    one_line(str(root))
    data.update(version=1, id=root.name)
    if data["mode"] == "discussion":
        (root / "D-01").mkdir(mode=0o700)
    for ident in data["tasks"]:
        (root / ident).mkdir(mode=0o700)
    save(root, data)
    return root


@contextmanager
def locked(directory):
    root = Path(directory)
    require(
        root.is_absolute() and root.parent == BASE.resolve() and re.fullmatch(r"B-[\w-]+", root.name),
        "需要 create 返回的完整批次路径",
    )
    private_dir(BASE)
    private_dir(root)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = json.loads(read_file(root / "batch.json")[0])
        require(data["version"] == 1 and data["id"] == root.name, "批次标识或版本不符")
        for ident, task in data["tasks"].items():
            require(TASK_ID.fullmatch(ident) and type(task["round"]) is int, "任务编号或轮次异常")
            current = root
            for part in Path(ident).parts:
                current /= part
                private_dir(current)
        yield root, data
    finally:
        os.close(fd)


def save(root, data):
    atomic_write(root / "batch.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    lines = [f"# {data['id']}  {data['goal']}", "", "由 batch.json 生成，仅供查看。", ""]
    lines += [
        f"- {k}  {data[k]}"
        for k in (
            "mode",
            "layout",
            "source",
            "project",
            "session",
            "original_label",
            "host",
            "server",
            "deadline",
        )
    ]
    for ident, task in data["tasks"].items():
        lines += [
            "",
            f"## {ident}  {task['agent']}  {task['goal']}",
            "",
            f"- 范围  {task['scope']}",
            f"- 工作目录  {task['project']}",
            f"- 终端  {task.get('block', '未绑定')}  新建 {task.get('created', False)}",
        ]
        for item in task["history"] + [task]:
            lines.append(f"- {ident}/r{item['round']}  {item['state']}  {item.get('note', '')}")
    atomic_write(root / "index.md", "\n".join(lines) + "\n")


def paths(root, ident, task):
    folder = root / ident / f"r{task['round']}"
    private_dir(folder)
    return folder, f"{root.name}/{ident}/{folder.name}"


def render(root, data, ident):
    task = data["tasks"][ident]
    (root / ident / f"r{task['round']}").mkdir(mode=0o700)
    folder, key = paths(root, ident, task)
    rules = (SKILL / "SKILL.md").read_text(encoding="utf-8").split("\n## 成员交付\n", 1)[1]
    rules = rules.split("\n## 收尾\n", 1)[0].strip()
    values = {
        **task,
        "session": data["session"],
        "batch_goal": data["goal"],
        "inputs": data["inputs"],
        "deadline": data["deadline"],
        "key": key,
        "directory": folder,
        "reply": folder / "reply.md",
        "rules": rules,
        "host": data["host"] or "未绑定，禁止向主持人发送按键",
        "followup": task.get("followup", ""),
        "mode_rules": "",
    }
    if data["mode"] == "discussion":
        values["mode_rules"] = (
            "仅可读取自己的工单和共享输入，不读取其他成员答案，不实施。"
            "首轮写建议、证据、最强反例、改变判断的条件与未知项。追问只写变化和理由。"
        )
    for name in ("reply", "task"):
        template = (SKILL / "assets" / f"{name}-template.md").read_text(encoding="utf-8")
        values[f"{name}_template"] = Template(template).substitute(values).strip()
    path = folder / "task.md"
    atomic_write(path, values["task_template"] + "\n")
    task["ticket"] = read_file(path)[1]
    task["state"] = "prepared"


def verify_ticket(root, ident, task):
    folder, key = paths(root, ident, task)
    path = folder / "task.md"
    require(read_file(path)[1] == task["ticket"], f"{key} 工单已变化，停止操作")
    return path, key


def revise(root, data, ident, instruction):
    task = data["tasks"][ident]
    require(
        task["state"] in ("failed", "blocked", "review") and "receipt" in task,
        "只对已有回执的待审、失败或阻塞任务开新轮次",
    )
    discussion = data["mode"] == "discussion"
    if discussion:
        require(task["round"] < 2, "圆桌最多追问一次")
        task["limit"] = 200
    elif task["state"] != "blocked":
        require(sum(r["state"] != "blocked" for r in task["history"]) < 2, "已追加两轮")
    task["history"].append(
        {k: task.pop(k) for k in ("round", "state", "ticket", "receipt", "note", "followup") if k in task}
    )
    task["round"] = len(task["history"]) + 1
    task["followup"] = one_line(instruction)
    render(root, data, ident)
    save(root, data)
