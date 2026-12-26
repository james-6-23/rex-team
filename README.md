# rex-team

在 [REX](https://www.superlogical.com/rex/docs/automate/agent-skill) 终端里组织多个 Agent 协作的 Skill。由当前 Agent 担任主持人，负责开终端、派工单、收回执、复核并汇总交付。

支持 Claude Code、Codex、OpenCode、Antigravity CLI（agy）和 Pi。

## 安装

需要 Node.js、REX，以及至少一个上述 CLI。

```bash
npx skills add james-6-23/rex-team -g
```

按提示选择要安装到的 Agent。`-g` 表示装到用户目录，对所有项目生效。

不想逐项选择时，一次装到全部支持的 Agent：

```bash
npx skills add james-6-23/rex-team -g -y -a claude-code codex opencode pi antigravity antigravity-cli
```

## 更新与卸载

```bash
npx skills update rex-team -g
npx skills remove rex-team -g
```

## 使用

在 REX 终端里启动 Agent，然后直接说需求，例如：

- 用 rex-team 让 Claude 和 Codex 分别审查实现与测试，再汇总结论
- 用 rex-team 开一场圆桌，讨论这个接口该怎么设计

在 Claude Code 里也可以输入 `/rex-team` 加上需求。

需要新开终端时，主持人会先问成员放在哪里：每人一个新 tab、集中在一个新 tab 里分屏，或在当前 tab 分屏。

## 使用前须知

- 每个成员都是真实运行的 CLI，会消耗对应账号的额度，工单内容也会发送给相应的模型。
- 主持人会自动确认目录信任弹窗，仅限路径是你指定的项目目录或本批任务目录时。登录、权限和命令执行类弹窗仍由你处理。
- 工单、回执和索引保存在 `~/.local/state/rex-team/`，不会自动清理。

## 目录

```text
skills/rex-team/
├── SKILL.md                  角色判断、主持人准备、成员交付规则
└── references/
    ├── dispatch.md           派活、验收与任务状态
    ├── discussion.md         圆桌讨论
    └── operations.md         REX 终端操作
```
