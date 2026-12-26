# 在 REX 中操作真实终端

## 定位

```sh
command -v rex
printf '%s\n' "${REX_BLOCK:-}"
rex skill show
rex ls
rex block ls --json
```

缺少 rex 或服务不可达时报告实际阻塞，不声称已开分屏。按本机 help 核对版本差异。优先用户指定的目标，否则用当前 REX_BLOCK 所属会话。外部启动或恢复对话时重新定位，必要时用 rex block ls -s "$SESSION" --json。多个候选无法区分才询问。跨会话显式传 -s 与完整 ID，勿依赖焦点。跨主机先核实执行主机、路径和共享存储，默认 split 可能运行在服务器上。

## 新建或复用

派发、追问和关闭前重新列出 block，并对目标执行如下检查。B 是已核实的完整 ID。

```sh
rex block call -b "$B" process
rex block call -b "$B" program_status
rex block capture -b "$B" --trim
```

process 的 foreground 是实际前台程序，用它确认开的是预期 CLI。program_status 是程序自报状态，Claude Code 完成时为 done，Codex 空闲时为 idle，blocked 通常表示停在弹窗。records 为空表示该程序不上报，不等于空闲，此时以画面为准。rex block inspect 只列元数据和可用方法，不显示进程。

仅复用允许使用、同项目、上下文相关、有充足余量、明确空闲且输入框为空的 Agent。无法确认余量或历史、独立首轮、用户要求新开时创建新 block。不得向 shell、权限弹窗、登录页、运行中程序或他人输入框投递工单。

位置按主文件「主持人准备」的询问结果执行，尚无结果先回去询问，不自行决定。tab 在 CLI 中叫 window。

- 每个成员一个新 tab 时，逐个执行 rex run。
- 一个新 tab 内分屏时，首个成员用 rex run，其余以首个成员的 block 为 ANCHOR 执行 rex split。
- 在当前 tab 分屏时，以主持人 block 为 ANCHOR 执行 rex split，后续成员可以已建成员为 ANCHOR 加 --split=below。

以下假设同一会话同一主机，SESSION 是该会话完整 ID，ANCHOR 是已核实的锚点，ROOT 是项目绝对路径，LABEL 是批次内唯一标签。以 Claude 为例，先确认相应程序存在。按实际情况将末尾程序换成 codex、opencode、agy 或 pi。Grok、Kimi、Devin 等需核实实际启动命令和交互方式。模型沿用已有配置，明确指定时查该 CLI 的帮助，禁止猜参数或静默切换提供商。

```sh
command -v claude
# 分屏，默认在右侧，可加 --split=below
rex split -b "$ANCHOR" --focus=false --cwd "$ROOT" --label "$LABEL" --json -- claude
# 新 tab
rex run -s "$SESSION" --focus=false --cwd "$ROOT" --label "$LABEL" --json -- claude
```

新 block 的完整 ID 是返回 JSON 的 block_ids[0]。分屏返回的 anchor_id 是原终端，勿混用。新 tab 返回 window_id，一并登记。--label 只命名 block，tab 名需另行执行 rex window rename "$WINDOW" "$LABEL"。

逐个成员写明命令，勿用未加引号的变量拼 CLI 名循环启动，zsh 默认不分词，会开错程序。用 process 确认程序后，把完整 ID 写入索引和该成员的 task.md，再投递。

批次目录在项目之外，成员可能需要授权才能读工单、写回执。

- codex 启动时加 --add-dir "$TASK_DIR"，将该目录加入沙箱可写范围。agy 用同名参数，实测可正常读写。
- claude 不加 --add-dir。它对每个新目录都会弹信任确认。按用户现有权限模式运行，出现写入确认时留给用户处理。
- opencode 和 pi 没有此参数，实测按用户现有配置可直接读写。
- 其他 CLI 先查 --help。没有对应参数时同样留给用户处理。

TASK_DIR 是已建好的任务目录，如 T-01，可覆盖后续轮次。圆桌的 TASK_DIR 为 D-01/成员代号，勿放行整个讨论目录。不得为省事擅自加跳过权限或关闭沙箱的参数。

投递前必须 capture 确认已出现空输入框。项目目录未被信任时会先弹确认，此时投递会误操作弹窗，甚至让成员直接退出。

目录信任弹窗由主持人直接确认，无需再问用户，但须同时满足以下条件。

- 弹窗只询问是否信任目录，且显示的路径就是用户指定的项目目录或本批目录。
- capture 看到光标已停在信任选项上。各 CLI 默认项不同，agy 默认信任，claude 默认退出，需先用方向键移动并再次 capture。

确认用 rex send-key -b "$B" enter，随后 capture 核对已进入空输入框，并记入索引。路径不符、登录、权限、命令执行等其他弹窗一律停下，交用户处理。

若启动依赖 zsh 交互配置，先检查本机 split --help 的 --interactive。启动失败先定位原 block，防止重复创建。确认就绪后将 TASK 设为工单绝对路径，KEY 设为批次、任务和轮次组合。

```sh
rex send -b "$B" "[rex-task] $KEY 请读取并执行工单，按约定写回执 $TASK" &&
  sleep 1 &&
  rex send-key -b "$B" enter
```

send 只填入文字，send-key enter 才提交。中间稍停，避免部分 CLI 把回车并入粘贴内容。若文字仍留在输入框，只补一次回车，不重发文字。

命令成功只证明输入已发送。检查一次目标画面或接单证据。异常先查工单可读性、状态与已落盘结果，未确认未送达前不重发。过程通知用 [rex-msg]，回执提示用 [rex-reply]，两者均附 KEY 和路径。只允许对已确认空闲且接受通知的 Agent 使用 send。

## 等待和关闭

先做独立工作。使用已有文件事件监听或宿主可靠通知等待 reply.md 的最终更名。没有监听时可用下面的单次限时等待，参数为尚未完成的回执绝对路径，可追加多个。WAIT 为等待秒数，默认 100，必须短于宿主的命令超时，否则脚本会在报告待收项前被终止。Claude Code 的 Bash 默认 120 秒超时，久等时用 run_in_background 运行并调大 WAIT，结束后会自动唤醒主持人。想先到先审就为每份回执各开一个等待。避免连续调用。

```sh
python3 - "$REPLY" <<'PY'
from pathlib import Path
import os, sys, time
pending = {Path(p) for p in sys.argv[1:]}
end = time.monotonic() + float(os.environ.get("WAIT", "100"))
while pending:
    pending = {p for p in pending if not p.is_file() or p.is_symlink()}
    if not pending or time.monotonic() >= end:
        break
    time.sleep(max(0, min(3, end - time.monotonic())))
for p in sorted(pending):
    print("pending", p)
sys.exit(1 if pending else 0)
PY
```

超时只说明尚未收齐。检查一次现场，按预算决定继续、排障或报告待收项。没有唤醒机制时不得承诺自动恢复。rex wait --for 2m "$B" 仅适合等待子进程退出，不能证明交互式任务通过。

交付后核对创建记录、process、program_status、未保存输入和保留要求。回执发布后成员可能仍在收尾，等状态转为 idle 或 done 再关。仅对本批新建、已完成、明确空闲、无人接管的 block 执行 rex block close "$B"。复用、用户手开、运行中、等待授权、状态不明或要求保留的一律留下。关闭后核对列表。新 tab 在最后一个 block 关闭后自动消失，不要用 rex window close 关闭整个 tab，也不要关闭会话。成员若改过会话名，恢复为索引中记录的原名。

官方参考：[Agents](https://www.superlogical.com/rex/docs/automate/agent-skill) 和 [CLI Commands](https://www.superlogical.com/rex/docs/reference/cli)。
