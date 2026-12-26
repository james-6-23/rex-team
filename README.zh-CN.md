<div align="center">

<img src="skills/rex-team/assets/icon.svg" width="88" alt="rex-team 图标">

# rex-team

**让多个 AI 编程 Agent 在 REX 终端里组队干活**

一个 Agent 当主持人，负责开终端、派工单、收回执、复核，最后给你一份汇总。

[![License: MIT](https://img.shields.io/badge/License-MIT-2EC9B0.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent-Skill-2EC9B0.svg)](skills/rex-team/SKILL.md)

[English](README.md) | 简体中文

</div>

## 快速安装

```bash
npx skills add james-6-23/rex-team -g -y
```

在任意目录运行即可，不用先克隆仓库。它会检测本机已安装的 Agent 并全部装上，装完重启已打开的 Agent 会话。

- `-g`：装到用户目录，对所有项目生效
- `-y`：跳过勾选和确认

> [!NOTE]
> 安装工具需要 Node.js。主持人需要 [REX](https://www.superlogical.com/rex/docs/automate/agent-skill)、Python 3.9+（macOS 或 Linux，仅用标准库）和至少一种下表中的 CLI。成员只需能读工单、写回执。

<details>
<summary>想自己指定装到哪些 Agent？</summary>

用 `-a` 写明，例如只装 Claude Code 和 Codex：

```bash
npx skills add james-6-23/rex-team -g -y -a claude-code codex
```

也可以去掉 `-y`，在界面里用空格勾选：

- **不用勾**：Codex、OpenCode、Pi、Grok、Antigravity CLI（`agy`）归在顶部的 Universal 里，会自动安装
- **要确认已勾上**：Claude Code，以及 Antigravity 桌面版（和 `agy` 是两个选项）。安装工具会沿用你上次的选择，可能漏掉它们

</details>

## 支持的 Agent

| Agent | 启动命令 |
|---|---|
| Claude Code | `claude` |
| Codex | `codex` |
| OpenCode | `opencode` |
| Antigravity CLI | `agy` |
| Pi | `pi` |
| Grok | `grok` |

每一个都可以当主持人，也可以当成员。

## 怎么用

在 REX 终端里启动任意一个 Agent，直接说需求：

```text
用 rex-team 让 Claude 审查实现、Codex 审查测试，最后汇总结论
```

```text
用 rex-team 开一场圆桌，讨论批量请求该怎么限流
```

在 Claude Code 里也可以输入 `/rex-team` 加上需求。

### 跟随你的语言

用中文提需求，提问、窗格标题、回执和报告就是中文，用英文提需求就是英文。其他语言也可以直接用，提问、窗格标题和回执会跟随你的语言，报告的标题用英文。想换一种语言，直接说就行。

Skill 的说明文档和脚本提示统一用英文，由主持人用你的语言转述。

### 开工前先问你一次

没指定成员时，主持人会查看本机装了哪些 CLI，用当前 Agent 自带的提问工具给出几种搭配，你选一个就开工。例如：

| 选项 | 分工 |
|---|---|
| **Claude + Codex（推荐）** | Claude 审实现，Codex 跑测试 |
| **Codex ×1** | 更省额度，一人通审 |
| **Claude + Codex + OpenCode** | 覆盖更广，再加一个首次使用者视角 |

也可以自己写，比如“Claude ×2 加 agy”。上表是派活示例，圆桌至少两名成员，只有一种 CLI 时也能开两个独立终端。协作方式和终端位置会在同一次提问里问完，你已经说过的不会再问。需要提问时，收到答复后才会启动成员。

如果当前 Agent 没有可用的提问工具（例如没装提问扩展的 Pi），会改用一句话给出建议，等你确认。

### 随时查看进度，中断后接着做

```text
用 rex-team 看看现在谁在做什么，哪里需要我处理
```

```text
用 rex-team 接着做上次没完成的批次
```

- **看进度**：列出每个成员的任务、轮次、耗时、最近进展，以及等待授权、已退出、超期等需要留意的情况。
- **先到先审**：哪位成员先交回执就先复核哪份。有人卡在弹窗或意外退出时，主持人会提前知道。
- **接着做**：核对原来的终端、工单和回执后再继续，不重复启动成员，不重复派单，已验收的直接跳过。有多个未完成批次时会让你选。
- **汇总归档**：生成含结论、证据路径、耗时和未决项的报告。归档只做登记，不删除任何文件。

### 两种协作方式

可以只用一种，也可以先开圆桌定方案，再派活实现。

| | 派活 | 圆桌 |
|---|---|---|
| 适合 | 能拆开、各自验收的工作 | 方案有分歧、需要做决定的问题 |
| 成员 | 各做各的任务 | 拿到相同事实，从不同角度独立判断 |
| 结果 | 逐项复核后的产物汇总 | 推荐方案、关键证据、代价和保留意见 |

### 两个人做六件事

任务比成员多、有先后顺序，或想让成员互相审查时，直接说就行：

```text
用 rex-team 让 Claude 定接口并写后端，Codex 写前端，互相审查，最后联调
```

主持人会先检查有没有循环依赖和写入冲突，再按顺序派单。成员做完一项就接下一项，写同一处文件的任务自动排队。安排了审查的改动，审查通过前不能验收，返工后要重新审查，除非你同意放弃这项审查。每一轮改了哪些文件、有没有超出约定范围，都会记录下来（被 `.gitignore` 忽略的文件除外）。有人中途退出时，确认它真的停了，再从你同意的成员里选人接手。最后主持人还要跑一次整体检查，通过才算完成。想知道某项任务为什么还没开始，直接问就行。

### 成员需要改同一批文件时

成员平时共用你的工作目录，要写同一批文件的任务会排队。如果这样不方便，比如两人必须改同一批文件、各做一版来比较，或者你自己也在改，主持人可以给每名成员一个独立的 git worktree。用不用由主持人判断，并告诉你原因。你也可以直接要求用或不用：

```text
用 rex-team 让 Claude 和 Codex 在各自的 worktree 里各做一版，最后留下更好的那版
```

副本从你当前的文件开始，包含未提交的改动。验收后的改动会合回项目，保持未提交状态，不动你的分支、提交和暂存区。有冲突时一个文件都不改，由作者在最新代码上重做。Git 忽略的文件（如 `node_modules`）不会带进副本。需要 Git 2.40 或更新版本。

### 成员终端放在哪里

需要新开终端而你没说位置时，可以选下面三种。只说“新 tab”或“分屏”也行，分别按第一种和第三种处理。

- **每个成员一个新 tab**：互不挤占，适合人多或窗口较小时
- **一个新 tab 内分屏**：当前 tab 不变，又能同时看到所有成员，适合三人及以上
- **当前 tab 分屏**：主持人占左边一列，适合一两个成员。主持人认不出自己在哪个终端时，不会提供这一项

每个窗格的标题写明成员的职责，例如“账单实现”“安全审查”。

分屏会按人数和窗口大小自动排成均匀的网格。例如窗口为 167×53 时，六名成员在新 tab 里排成三列两行，在当前 tab 则是主持人一列、成员两列三行。放不下时，主持人会先提醒你换一种方式。

## 工作流程

```mermaid
flowchart LR
    U([你]) -->|提需求| H[主持人]
    H -.->|询问组合| U
    H -->|工单 task.md| A[成员 A]
    H -->|工单 task.md| B[成员 B]
    A -->|回执 reply.md| R{主持人复核}
    B -->|回执 reply.md| R
    R -->|不通过，派活最多追加两轮，圆桌一轮| H
    R -->|通过| D([汇总交付])
```

- **工单自带规则**：没装这个 Skill 的成员也能照着执行。
- **回执不等于通过**：成员说完成后，主持人还要核对证据和改动范围。
- **过程可追溯**：每个批次用 `batch.json` 保存状态，自动生成 `index.md`。每轮的工单、回执和复核记录分别保留。

主持人用 [操作脚本](skills/rex-team/references/operations.md) 管理批次，在仓库根目录运行以下命令可检查本机环境和查看用法。两条命令都不会启动成员。

```bash
python3 skills/rex-team/scripts/rex_team.py doctor
python3 skills/rex-team/scripts/rex_team.py --help
```

## 使用前须知

> [!IMPORTANT]
> 每个成员都是真实运行的 CLI，会消耗对应账号的额度，工单内容也会发送给相应的模型。

- **弹窗**：成员启动时的目录信任弹窗默认自动选信任，该目录里的配置可能随之自动运行，各 CLI 也会记住这个选择。请只在你信任的目录里使用，或让主持人改为由你确认。登录、权限和命令执行类弹窗始终由你处理。
- **定位**：主持人无法确认自己所在的终端时，不会猜测分屏位置。每次投递前会核对会话、成员终端、前台进程、工作目录和输入框。输入框里有你没发出的草稿时，不会投递，也不会关闭终端。
- **文件**：任务记录保存在 `~/.local/state/rex-team/`，不会自动清理。
- **终端**：任务完成后，只关闭本批新开且已空闲的终端，不会动你自己开的。

## 更新与卸载

```bash
npx skills update rex-team -g   # 更新
npx skills remove rex-team -g   # 卸载
```

## 项目结构

```text
skills/rex-team/
├── SKILL.md              角色判断、语言、主持人准备、成员交付规则
├── agents/openai.yaml    Codex 等产品的展示信息
├── assets/               图标、工单与回执模板
├── scripts/
│   ├── rex_team.py       主持人命令入口
│   ├── terminal.py       REX 定位、启动、投递、关闭
│   ├── layout.py         分屏网格与窗格大小
│   ├── style.py          按颜色区分输入框里的提示和草稿
│   ├── batch.py          批次索引、工单和轮次
│   ├── monitor.py        回执、接单和进展的校验
│   ├── live.py           实时状态与事件等待
│   ├── recover.py        查找批次、生成恢复清单
│   ├── report.py         汇总报告与归档
│   ├── words.py          报告的中英文用词
│   ├── pool.py           依赖、写入冲突与分配规则
│   ├── trees.py          worktree 模式：副本、合并与清理
│   ├── schedule.py       成员池派单
│   └── changes.py        每轮改动清单
└── references/
    ├── assemble.md       组队询问：成员组合、协作方式、终端位置
    ├── dispatch.md       派活、验收与任务状态
    ├── discussion.md     圆桌讨论
    └── operations.md     REX 终端操作
```

## 本地测试

```bash
python3 -m unittest discover -s tests -v
REX_TEAM_TEST_LIVE=1 python3 -m unittest discover -s tests -v
```

第一条运行模拟测试。第二条还会在临时目录启动独立的 REX 服务，用本地测试程序验证建窗、分屏网格、投递、收件、成员池派单、替补交接、中断恢复、事件断线和关闭。不会连接日常使用的会话，也不调用模型。

已在 macOS 的 Rex 1.0.1 上用六种 CLI 实测派活，用 Claude、OpenCode 和 Grok 实测圆桌，两次都包含一次启动中断后的恢复。成员池用 Claude 和 Codex 实测了六项任务，包含一次拒收、修复和复验。中途关闭 Codex 和 OpenCode 的终端，再由 Claude 接手，也已实测。六种 CLI 在当前 tab 同屏启动和排布，以及空输入框与草稿的区分也已实测。模拟测试另在 Linux 容器里跑过。跨主机恢复、Linux 上的真实 Rex 和 CLI，以及更新版 Rex 才有的一次性提交，目前只经过模拟测试或尚未验证。

## 许可证

[MIT](LICENSE)
