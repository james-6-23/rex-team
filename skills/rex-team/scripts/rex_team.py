"""Command-line entry point for the host. All results are JSON."""

import argparse
import copy
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import batch
import changes
import layout
import live
import monitor
import pool
import recover
import report
import schedule
import terminal
from batch import require

SETTLE = 2


def arguments():
    cli = argparse.ArgumentParser(description="REX 团队主持人工具，使用完整 session / block ID")
    commands = cli.add_subparsers(dest="command", required=True)
    for name, help_text in [
        ("doctor", "列出本机 CLI 和 REX 能力，核实指定目标"),
        ("list", "列出当前项目和主机的批次"),
        ("resume", "核对现场，生成恢复清单，不改动批次和终端"),
        ("create", "从标准输入读取 JSON 计划并建批次"),
        ("launch", "新建或绑定终端，生成工单"),
        ("adopt", "补登记创建中断的终端，或登记接手的主持人"),
        ("probe", "检查前台进程、状态和输入框"),
        ("schedule", "列出成员池可派任务和等待原因，加 --apply 才投递"),
        ("dispatch", "仅投递一次已准备的工单"),
        ("status", "收取回执，刷新索引"),
        ("wait", "限时等待指定任务的回执，默认全部"),
        ("watch", "等待回执，成员受阻或退出时提前返回"),
        ("handover", "成员确认退出后，把未完成的任务交给替补"),
        ("integrate", "登记主持人对整批结果的集成验收"),
        ("mark", "记录接单、待收或人工验收结论"),
        ("revise", "创建下一轮工单，不覆盖前轮"),
        ("close", "交付后关闭已确认可收回的终端"),
        ("report", "生成 Markdown 汇总 report.md"),
        ("archive", "登记归档结论，保留全部文件和终端"),
    ]:
        p = commands.add_parser(name, help=help_text)
        if name in ("doctor", "create"):
            p.add_argument("-S", "--server", help="REX 目标主机，需要共享同一路径")
            p.add_argument("-s", "--session", required=name == "create")
            p.add_argument("-b", "--host", help="已确认的主持人 block")
        elif name == "list":
            p.add_argument("-S", "--server", help="REX 目标主机，默认本机")
            p.add_argument("--all", action="store_true", help="包含已归档批次和全部旧版批次")
        else:
            p.add_argument("batch", type=Path)
            if name not in ("status", "resume", "report", "archive", "schedule"):
                p.add_argument(
                    "task", nargs={"wait": "*", "watch": "*", "integrate": "*", "adopt": "?"}.get(name)
                )
        if name in ("create", "list"):
            p.add_argument("--project", type=Path, default=Path.cwd())
        if name == "status":
            p.add_argument("--live", action="store_true", help="同时只读查询每个成员的终端")
        if name == "watch":
            p.add_argument("--all", action="store_true", help="等全部回执，默认收到任一份就返回")
            p.add_argument("--receipts", action="store_true", help="只看回执，不因弹窗或退出提前返回")
        if name == "adopt":
            p.add_argument("--missing", action="store_true", help="确认终端不存在，退回待启动")
            p.add_argument("--host", help="登记接手主持人的完整 block ID，保留原记录")
        if name == "schedule":
            p.add_argument("--apply", action="store_true", help="登记分配并投递，每轮最多一次")
            p.add_argument("--timeout", type=float, default=15, help="等成员收尾、回到空闲的秒数")
            p.add_argument(
                "--checked", action="append", help="已核实为空输入框的成员，写作 M01=画面指纹，可重复"
            )
        if name == "archive":
            p.add_argument("--note", required=True, help="归档结论")
        if name == "launch":
            p.add_argument("--interactive", action="store_true")
            p.add_argument("--arg", action="append", default=[], help="已核实的模型参数，逐个传 --arg=值")
        if name == "probe":
            p.add_argument("--no-trust", action="store_true", help="不自动确认启动时的目录信任弹窗")
            p.add_argument("--show", action="store_true", help="显示待人工核实的画面，注意隐私")
        if name in ("probe", "wait", "watch"):
            p.add_argument("--timeout", type=float, default=0 if name == "probe" else 100)
        if name in ("dispatch", "close"):
            p.add_argument("--checked", help="主持人已核实特殊空输入框的画面指纹")
        if name == "mark":
            p.add_argument("state", choices=("received", "pending", "accepted", "failed", "dropped"))
            p.add_argument("--note", required=True)
        if name == "handover":
            p.add_argument("--note", required=True, help="退出原因和核对结果")
            p.add_argument("--to", help="指定替补成员，默认由 schedule 选")
            p.add_argument("--stopped", action="store_true", help="用户已确认原成员的后台会话停止")
        if name == "integrate":
            p.add_argument("--result", required=True, choices=("passed", "failed"))
            p.add_argument("--note", required=True, help="检查命令和结果")
        if name == "revise":
            p.add_argument("--instruction", required=True)
        if name == "close":
            p.add_argument(
                "--released",
                required=True,
                action="store_true",
                help="已交付、无人接管、无未保存输入且无保留要求",
            )
    return cli.parse_args()


def probe_until_ready(args):
    # Don't hold the batch lock while a slow CLI starts. Other members can proceed.
    require(0 <= args.timeout < float("inf"), "超时参数无效")
    end = time.monotonic() + args.timeout
    rex = calm = None
    while True:
        with batch.locked(args.batch) as (root, data):
            rex = rex or terminal.Rex(data["server"], data["session"])
            result = terminal.probe(rex, root, data, args.task, not args.no_trust, args.show)
        if result["state"] == "ready" and not result["reported"]:
            # Codex shows an empty prompt for a moment before its trust dialog. Without a status
            # report to go by, believe the prompt only once it has stayed for a while.
            calm = calm or time.monotonic()
            if time.monotonic() - calm < SETTLE:
                time.sleep(0.5)
                continue
        else:
            calm = None
        if result["state"] != "starting" or time.monotonic() >= end:
            return result
        time.sleep(min(0.5, max(0, end - time.monotonic())))


def interrupted(number, _):
    # Turn a host timeout into a normal exit, so the event listener is always reaped.
    sys.exit(128 + number)


def take_over(rex, root, data, host):
    """Register a new host pane. The old identity stays on record."""
    rex.target(host)
    require(all(t.get("block") != host for t in batch.holders(data).values()), "成员终端不能当主持人")
    if host != data["host"]:
        old = {"host": data["host"], "until": batch.now().isoformat(timespec="seconds")}
        data.setdefault("previous_hosts", []).append(old)
        data["host"] = host
        batch.save(root, data)
    return {"host": host, "previous": data.get("previous_hosts", [])}


def execute(args):
    command = args.command
    if command == "list":
        return recover.listing(args.project, args.server, args.all)
    if command == "resume":
        return recover.resume(args.batch)
    if command == "report":
        return report.report(args.batch)
    if command == "archive":
        return report.archive(args.batch, args.note)
    if command == "watch":
        for number in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, interrupted)
        return live.watch(args.batch, args.timeout, args.task, args.all, args.receipts)
    if command == "status" and args.live:
        return live.status(args.batch)
    if command == "adopt":
        require(bool(args.task) != bool(args.host), "指定任务编号，或用 --host 登记主持人，二选一")
        with batch.locked(args.batch) as (root, data):
            require(not data.get("archived"), "批次已归档")
            rex = terminal.Rex(data["server"], data["session"])
            if args.host:
                return take_over(rex, root, data, args.host)
            return terminal.adopt(rex, root, data, args.task, args.missing)
    if command in ("doctor", "create"):
        rex = terminal.Rex(args.server, args.session)
        if command == "doctor":
            return rex.doctor(args.host)
        project = args.project.resolve(strict=True)
        require(project.is_dir(), "项目目录不存在")
        data = pool.prepare(json.load(sys.stdin), project, args.host)
        data.update(server=args.server, session=args.session, original_label=rex.inspect(), host=args.host)
        if args.host:
            rex.target(args.host)
        for task in batch.holders(data).values():
            if task["reuse"]:
                rex.target(task["reuse"])
        root = batch.create(data)
        result = monitor.summary(root, data)
        if "members" in data:
            result.update(members=list(data["members"]), max_parallel=data["max_parallel"])
            result["serial"] = pool.serial_pairs(data)
        result["grid"] = layout.preview(rex, data, sum(not t["reuse"] for t in batch.holders(data).values()))
        return result
    if command == "schedule":
        return schedule.schedule(args.batch, args.apply, args.timeout, args.checked)
    if command in ("status", "wait"):
        return monitor.wait(args.batch, args.timeout if command == "wait" else 0, getattr(args, "task", None))
    if command == "probe":
        return probe_until_ready(args)
    with batch.locked(args.batch) as (root, data):
        if command == "integrate":
            require("members" in data and not data.get("archived"), "只登记未归档的成员池批次")
            return pool.integrate(root, data, args.result, args.note, args.task)
        ident = args.task
        require(command == "close" or not data.get("archived"), "批次已归档，只能查询、报告或关闭终端")
        if ident in data.get("members", {}):
            require(command in ("launch", "close"), f"{command} 需要任务编号")
            rex = terminal.Rex(data["server"], data["session"])
            if command == "launch":
                return terminal.launch(rex, root, data, ident, args.arg, args.interactive)
            return terminal.close(rex, root, data, ident, args.checked)
        require(ident in data["tasks"], f"批次中没有任务 {ident}")
        task = data["tasks"][ident]
        before = copy.deepcopy(task)
        monitor.receive(root, data, ident)
        if task != before:
            batch.save(root, data)
        if command == "mark":
            allowed = {
                "received": ("sent", "sending", "pending", "received"),
                "pending": ("received", "sent", "sending"),
                "accepted": ("review",),
                "failed": ("review",),
                "dropped": ("planned", "review", "failed", "blocked"),
            }
            require(
                task["state"] in allowed[args.state]
                and (task["state"] != "review" or before["state"] == "review"),
                "状态不符或刚收到回执，请先 status 并独立复核",
            )
            owed = pool.outstanding(data, ident) if args.state == "accepted" else []
            require(not owed, f"先完成对当前版本的交叉审查 {owed}")
            if args.state == "accepted":
                # What gets accepted must be what was handed in and, for a review, what was read.
                for name in filter(None, (ident, task.get("review_of"))):
                    target = data["tasks"][name]
                    if name == ident or target["round"] == task["reviewed"]["round"]:
                        moved = changes.drift(root, name, target)
                        require(not moved, f"{name} 交付后文件又被改动 {moved[:10]}，恢复原样或重新交付")
            task.update(state=args.state, note=batch.one_line(args.note))
            if args.state != "pending" and args.state not in task.get("times", {}):
                batch.stamp(task, args.state)
            batch.save(root, data)
            reason = changes.unverified(task)
            if args.state == "accepted" and reason:
                return dict(monitor.summary(root, data), unverified={ident: reason})
        elif command == "revise":
            batch.revise(root, data, ident, args.instruction)
        elif command == "handover":
            rex = terminal.Rex(data["server"], data["session"])
            require("members" in data, "固定分工的批次没有替补，请用户决定")
            owner = task.get("member") or task.get("pinned")
            require(owner, "任务尚未分配，直接用 schedule")
            pane = task if task.get("block") else data["members"][owner]
            terminal.confirm_stopped(rex, data, pane, owner, args.stopped)
            return pool.transfer(root, data, ident, args.note, args.to)
        else:
            rex = terminal.Rex(data["server"], data["session"])
            if command == "launch":
                return terminal.launch(rex, root, data, ident, args.arg, args.interactive)
            if command == "dispatch":
                return schedule.dispatch(rex, root, data, ident, args.checked)
            if command == "close":
                return terminal.close(rex, root, data, ident, args.checked)
        return monitor.summary(root, data)


if __name__ == "__main__":
    os.umask(0o077)
    options = arguments()
    try:
        output = execute(options)
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    print(json.dumps(output, ensure_ascii=False))
    if output.get("errors"):
        sys.exit(2)
    if (
        (options.command == "wait" and output["pending"])
        or (options.command == "watch" and output["reason"] not in ("receipt", "complete"))
        or (options.command == "probe" and output["state"] != "ready")
    ):
        sys.exit(1)
