<div align="center">

<img src="skills/rex-team/assets/icon.svg" width="88" alt="rex-team 图标">

# rex-team

**让多个 AI 编程 Agent 在 REX 终端里组队干活**

一个 Agent 当主持人，负责开终端、派工单、收回执、复核，最后给你一份汇总。

[![License: MIT](https://img.shields.io/badge/License-MIT-2EC9B0.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent-Skill-2EC9B0.svg)](skills/rex-team/SKILL.md)

</div>

## 快速安装

```bash
npx skills add james-6-23/rex-team -g
```

按提示选择要安装到哪些 Agent 即可。`-g` 表示装到用户目录，对所有项目生效。

> [!NOTE]
> 需要先装好 Node.js、[REX](https://www.superlogical.com/rex/docs/automate/agent-skill)，以及至少一个下表中的 CLI。

<details>
<summary>不想逐项选择？一条命令装到全部支持的 Agent</summary>

```bash
npx skills add james-6-23/rex-team -g -y -a claude-code codex opencode pi grok antigravity antigravity-cli
```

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

### 开工前先问你一次

没指定成员时，主持人会查看本机装了哪些 CLI，用当前 Agent 自带的提问工具给出几种搭配，你选一个就开工。例如：

| 选项 | 分工 |
|---|---|
| **Claude + Codex（推荐）** | Claude 审实现，Codex 跑测试 |
| **Codex ×1** | 更省额度，一人通审 |
| **Claude + Codex + OpenCode** | 覆盖更广，再加一个首次使用者视角 |

也可以自己写，比如“Claude ×2 加 agy”。协作方式和终端位置会在同一次提问里问完，你已经说过的不会再问。没有得到你的答复，不会启动任何成员。

如果当前 Agent 没有可用的提问工具（例如没装提问扩展的 Pi），会改用一句话给出建议，等你确认。

### 两种协作方式

可以只用一种，也可以先开圆桌定方案，再派活实现。

| | 派活 | 圆桌 |
|---|---|---|
| 适合 | 能拆开、各自验收的工作 | 方案有分歧、需要做决定的问题 |
| 成员 | 各做各的任务 | 拿到相同事实，从不同角度独立判断 |
| 结果 | 逐项复核后的产物汇总 | 推荐方案、关键证据、代价和保留意见 |

### 成员终端放在哪里

需要新开终端而你没说位置时，可以选下面三种。只说“新 tab”或“分屏”也行，分别按第一种和第三种处理。

- **每个成员一个新 tab**：互不挤占，适合三人及以上
- **一个新 tab 内分屏**：当前 tab 不变，又能同时看到所有成员
- **当前 tab 分屏**：与主持人并排，适合一两个成员。主持人认不出自己在哪个终端时，不会提供这一项

## 工作流程

```mermaid
flowchart LR
    U([你]) -->|提需求| H[主持人]
    H -.->|询问组合| U
    H -->|工单 task.md| A[成员 A]
    H -->|工单 task.md| B[成员 B]
    A -->|回执 reply.md| R{主持人复核}
    B -->|回执 reply.md| R
    R -->|不通过，最多追加两轮| H
    R -->|通过| D([汇总交付])
```

- **工单自带规则**：没装这个 Skill 的成员也能照着执行。
- **回执不等于通过**：成员说完成后，主持人还要核对证据和改动范围。
- **过程可追溯**：工单、回执和索引都存成本地文件，中断后可以接着做。

## 使用前须知

> [!IMPORTANT]
> 每个成员都是真实运行的 CLI，会消耗对应账号的额度，工单内容也会发送给相应的模型。

- **弹窗**：成员启动时出现的信任选择，主持人会一律自动选信任，该目录里的配置可能随之自动运行，各 CLI 也会记住这个选择。请只在你信任的目录里使用。登录、权限和命令执行类弹窗仍由你处理。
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
├── SKILL.md              角色判断、主持人准备、成员交付规则
├── agents/openai.yaml    Codex 等产品的展示信息
├── assets/icon.svg       图标
└── references/
    ├── assemble.md       组队询问：成员组合、协作方式、终端位置
    ├── dispatch.md       派活、验收与任务状态
    ├── discussion.md     圆桌讨论
    └── operations.md     REX 终端操作
```

## 许可证

[MIT](LICENSE)
