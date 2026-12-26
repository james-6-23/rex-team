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
npx skills add james-6-23/rex-team -g -y -a claude-code codex opencode pi antigravity antigravity-cli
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

### 两种协作方式

| | 派活 | 圆桌 |
|---|---|---|
| 适合 | 能拆开、各自验收的工作 | 方案有分歧、需要做决定的问题 |
| 成员 | 各做各的任务 | 拿到相同事实，从不同角度独立判断 |
| 结果 | 逐项复核后的产物汇总 | 推荐方案、关键证据、代价和保留意见 |

### 成员终端放在哪里

需要新开终端而你没说位置时，主持人会先问一次：

- **每个成员一个新 tab**：互不挤占，适合成员多的时候
- **一个新 tab 内分屏**：当前 tab 不变，又能同时看到所有成员
- **当前 tab 分屏**：与主持人并排，适合一两个成员

## 工作流程

```mermaid
flowchart LR
    U([你]) -->|提需求| H[主持人]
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

- **弹窗**：主持人会自动确认目录信任弹窗，但仅限你指定的项目目录或本批任务目录。登录、权限和命令执行类弹窗仍由你处理。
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
    ├── dispatch.md       派活、验收与任务状态
    ├── discussion.md     圆桌讨论
    └── operations.md     REX 终端操作
```

## 许可证

[MIT](LICENSE)
