"""Command-line entry point for the host. All results are JSON."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import batch
import monitor
import terminal
from batch import require


def arguments():
    cli = argparse.ArgumentParser(description="REX 团队主持人工具，使用完整 session / block ID")
    commands = cli.add_subparsers(dest="command", required=True)
    for name, help_text in [
        ("doctor", "列出本机 CLI 和 REX 能力，核实指定目标"),
        ("create", "从标准输入读取 JSON 计划并建批次"),
        ("launch", "新建或绑定终端，生成工单"),
        ("probe", "检查前台进程、状态和输入框"),
        ("dispatch", "仅投递一次已准备的工单"),
        ("status", "收取回执，刷新索引"),
        ("wait", "限时等待指定任务的回执，默认全部"),
        ("mark", "记录接单、待收或人工验收结论"),
        ("revise", "创建下一轮工单，不覆盖前轮"),
        ("close", "交付后关闭已确认可收回的终端"),
    ]:
        p = commands.add_parser(name, help=help_text)
        if name in ("doctor", "create"):
            p.add_argument("-S", "--server", help="REX 目标主机，需要共享同一路径")
            p.add_argument("-s", "--session", required=name == "create")
            p.add_argument("-b", "--host", help="已确认的主持人 block")
        else:
            p.add_argument("batch", type=Path)
            if name != "status":
                p.add_argument("task", nargs="*" if name == "wait" else None)
        if name == "create":
            p.add_argument("--project", type=Path, default=Path.cwd())
        if name == "launch":
            p.add_argument("--interactive", action="store_true")
            p.add_argument("--arg", action="append", default=[], help="已核实的模型参数，逐个传 --arg=值")
        if name == "probe":
            p.add_argument("--trust-project", action="store_true", help="已获准信任此项目目录")
            p.add_argument("--show", action="store_true", help="显示待人工核实的画面，注意隐私")
        if name in ("probe", "wait"):
            p.add_argument("--timeout", type=float, default=100 if name == "wait" else 0)
        if name in ("dispatch", "close"):
            p.add_argument("--checked", help="主持人已核实特殊空输入框的画面指纹")
        if name == "mark":
            p.add_argument("state", choices=("received", "pending", "accepted", "failed"))
            p.add_argument("--note", required=True)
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
    rex = None
    while True:
        with batch.locked(args.batch) as (root, data):
            rex = rex or terminal.Rex(data["server"], data["session"])
            result = terminal.probe(rex, root, data, args.task, args.trust_project, args.show)
        if result["state"] != "starting" or time.monotonic() >= end:
            return result
        time.sleep(min(0.5, max(0, end - time.monotonic())))


def execute(args):
    command = args.command
    if command in ("doctor", "create"):
        rex = terminal.Rex(args.server, args.session)
        if command == "doctor":
            return rex.doctor(args.host)
        project = args.project.resolve(strict=True)
        require(project.is_dir(), "项目目录不存在")
        data = batch.prepare(json.load(sys.stdin), project, args.host)
        data.update(server=args.server, session=args.session, original_label=rex.inspect(), host=args.host)
        if args.host:
            rex.target(args.host)
        for task in data["tasks"].values():
            if task["reuse"]:
                rex.target(task["reuse"])
        root = batch.create(data)
        return monitor.summary(root, data)
    if command in ("status", "wait"):
        return monitor.wait(args.batch, args.timeout if command == "wait" else 0, getattr(args, "task", None))
    if command == "probe":
        return probe_until_ready(args)
    with batch.locked(args.batch) as (root, data):
        ident = args.task
        task = data["tasks"][ident]
        before = task["state"]
        monitor.collect(root, ident, task)
        if task["state"] != before:
            batch.save(root, data)
        if command == "mark":
            allowed = {
                "received": ("sent", "sending", "pending"),
                "pending": ("received", "sent", "sending"),
                "accepted": ("review",),
                "failed": ("review",),
            }
            require(
                before == task["state"] and before in allowed[args.state],
                "状态不符或刚收到回执，请先 status 并独立复核",
            )
            task.update(state=args.state, note=batch.one_line(args.note))
            batch.save(root, data)
        elif command == "revise":
            batch.revise(root, data, ident, args.instruction)
        else:
            rex = terminal.Rex(data["server"], data["session"])
            if command == "launch":
                return terminal.launch(rex, root, data, ident, args.arg, args.interactive)
            if command == "dispatch":
                return terminal.dispatch(rex, root, data, ident, args.checked)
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
    if (options.command == "wait" and output["pending"]) or (
        options.command == "probe" and output["state"] != "ready"
    ):
        sys.exit(1)
