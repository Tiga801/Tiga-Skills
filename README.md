# Tiga-Skills

个人多 Agent 共享技能库。可跨项目复用的自写 skill 和精选外部 skill 集中在 `skills/`，由 `skills.toml` 记录来源、依赖和安装位置。Codex、Claude Code、Grok Build 和 Antigravity 通过本地符号链接共用同一份文件。

只服务单个项目的 skill 放在该项目的 `.agents/skills/`。全局 Agent 规则由 Tiga-Configs 仓库的 `agents/GLOBAL-CONFIG.md` 统一维护。

## 快速开始

以下命令使用 Git、uv 和 Python 3.11.4+。

```bash
git clone git@github.com:Tiga801/Tiga-Skills.git ~/Projects/Tiga/Skills
cd ~/Projects/Tiga/Skills
uv run skills/tiga-skills/scripts/skills.py install   # 建立链接并刷新下方清单
uv run skills/tiga-skills/scripts/skills.py check     # 核对清单、依赖、链接和 README
```

之后可在能读写本地仓库并运行命令的 Agent 会话中，用 `tiga-skills` 管理技能。

## Skill 列表

由 `install` 根据 `skills.toml` 生成。

<!-- BEGIN SKILL LIST -->
| 名称 | 来源 | 安装位置 | 描述 |
| --- | --- | --- | --- |
| apple-productivity | 自写 | 用户级 | 通过 Mac 本机 EventKit 查询和管理 Apple 日历与提醒事项，支持日程改期、设置通知和标记待办完成。 |
| book-full-digest | 自写 | 用户级 | 把非虚构电子书（epub 或文本型 pdf）逐章提炼成 Obsidian 全书笔记。支持分组并行或顺序提炼，脚本抽取原文、逐字校验金句并检查格式。仅手动调用。 |
| core-digest | 自写 | 用户级 | 从非虚构电子书（epub 或文本型 pdf）或 Markdown 文档中提炼 5–12 个核心观点及示例，写成 5000 字以内的 Markdown。长文支持分组并行或顺序提炼，脚本逐字校验金句并检查格式。依赖 book-full-digest，仅手动调用。 |
| defuddle | `obsidianmd/obsidian-skills` @ `43d0e1f` | 用户级 | 用 Defuddle CLI 提取网页正文，去除导航和广告，输出 Markdown；需另装 defuddle 命令。 |
| diagnosing-bugs | `mattpocock/skills` @ `0cf239c` | 用户级 | 排查难以复现的故障和性能回退：构造最小复现用例，逐项验证假设，修复后运行回归测试。 |
| domain-modeling | `mattpocock/skills` @ `0cf239c` | 用户级 | 构建并打磨项目的领域模型，维护 GLOSSARY.md 与 ADR；grill-with-docs 的依赖。 |
| frontend-design | `anthropics/skills` @ `ca45fc4` | 项目 `~/Projects/Tiga/Website` | UI 视觉设计指南：先定配色、字体、布局并对照需求自查，避开 AI 生成页面的常见套路。 |
| grill-with-docs | `mattpocock/skills` @ `0cf239c` | 用户级 | 以追问方式打磨计划或设计，同时沉淀 ADR 与术语表；依赖 grilling 与 domain-modeling。 |
| grilling | `mattpocock/skills` @ `3e16bfa` | 用户级 | 以设计树方式分轮追问计划、决策或想法，直到达成共同理解；grill-with-docs 的依赖。 |
| handoff | `mattpocock/skills` @ `0cf239c` | 用户级 | 把当前会话压缩成交接文档，存到系统临时目录，供新会话或其他 agent 接手；仅手动调用。 |
| ponytail-audit | `DietrichGebert/ponytail` @ `96608e0` | 用户级 | 对整个仓库做一次性质量审查：bug、安全、负载、测试缺口、速度与可删减代码，按优先级排序，只出报告不改代码。 |
| proofread-markdown | 自写 | 用户级 | 审校 Markdown 文档的中文表达：语病、误用、翻译腔、歧义、长句与术语一致性；先出对比清单，确认后再改；译文走核译；仅手动调用。 |
| research | `mattpocock/skills` @ `0cf239c` | 用户级 | 由后台子 Agent 调研官方文档、源码等一手资料，逐项标注来源，在项目中保存 Markdown 报告。 |
| retro | `mattpocock/skills` @ `0cf239c` | 用户级 | 复盘一次编码会话，从导航、自动检查、AGENTS.md 精简、工具开销等方面提出环境改进建议；依赖 writing-for-agents，仅手动调用。 |
| tiga-skills | 自写 | 用户级 | 管理本仓库：按清单安装用户级与项目级 skill，增删 skill，审查并采纳外部 skill 的上游更新，从关注列表发现新 skill。 |
| writing-for-agents | `mattpocock/skills` @ `0cf239c` | 用户级 | 编写供 Agent 读取的文档（skill、AGENTS.md、CLAUDE.md）的参考：上下文指针、信息层级、完成标准与精简；retro 的依赖。 |
| writing-fragments | `mattpocock/skills` @ `0cf239c` | 项目 `~/Projects/Tiga/Writer` | 在列提纲前通过追问挖掘写作素材，把对话双方提出的经历、观点和表达逐条追加到指定的 Markdown 文件；仅手动调用。 |
<!-- END SKILL LIST -->

## 安装位置

| 本地工具 | 用户级 `user` | 项目级 `project:<路径>` |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/build-skills)、[Grok Build](https://docs.grok.com/build/features/skills-plugins-marketplaces)（`grok`）、[Antigravity](https://antigravity.google/docs/skills/)（`agy`） | `~/.agents/skills/<name>` | `<路径>/.agents/skills/<name>` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `~/.claude/skills/<name>` | `<路径>/.claude/skills` 缺失时，创建指向 `../.agents/skills` 的链接 |

`install` 只修复指向本仓库的链接。其他来源的链接即使已失效也会保留并报错。

**桌面应用**的账户技能库单独管理。[Grok Bot](https://docs.grok.com/grok-bot/skills-routines-and-automations) 可在对话中保存 skill，并为指定 Bot 启用。[Gemini 桌面版](https://support.google.com/gemini/answer/17094296) 可上传 `SKILL.md`、技能目录或 ZIP。运行 `install` 不会上传或更新账户中的副本。使用依赖本地脚本、文件路径或其他 skill 的工作流前，先确认运行环境支持这些依赖。

## 排查技能加载问题

在仓库根目录运行 `uv run skills/tiga-skills/scripts/skills.py doctor`。它会执行 `check` 的静态检查，核对 Python、uv、Git、各工具版本和手动调用策略，并检查常见目录中的同名冲突。

- Codex 使用本地 `skills/list`，Grok Build 使用 `grok inspect --json`，逐个核对本仓库和清单中各项目的技能来源。Grok Build 对未受信任的项目跳过项目级检查，并列出受影响的 skill。
- Claude Code、Antigravity CLI 和桌面账户技能库的实际加载情况需在客户端查看。未安装、权限不足或接口不可用时会标明「未验证」。
- 已确认的问题会使命令以非零状态退出。未验证项和跳过项单独提示。诊断不改变链接或项目授权，也不发起模型对话。

## 手动调用

`book-full-digest`、`core-digest` 和 `proofread-markdown` 仅在用户明确调用时运行。例如，在 Codex 中输入 `$core-digest 文章.md`，在 Claude Code、Grok Build 或 Antigravity CLI 中输入 `/core-digest 文章.md`。

全书提炼和超过 8 万字的核心观点提炼支持分组处理。可用时由子 Agent 并行处理，否则由当前 Agent 按组号顺序完成。两种方式共用 `plan.md`、`parts/` 和校验步骤，可从未完成的组继续。

## 导出到桌面应用

按名称导出，默认同时生成两种格式。也可以用 `--for gemini` 或 `--for grok-bot` 只生成一种。

```bash
uv run skills/tiga-skills/scripts/skills.py export grilling writing-for-agents
uv run skills/tiga-skills/scripts/skills.py export proofread-markdown --for gemini
```

| 本地文件 | 用法 |
| --- | --- |
| `.tiga/exports/gemini/<name>.zip` | 在 Gemini 的 Skills 页面上传 ZIP。压缩包根目录有 `SKILL.md`，参考文件保留相对路径。 |
| `.tiga/exports/grok-bot/<name>.md` | 核对内容后，将全文粘贴到 Grok Bot 对话中，请它保存为私有技能。参考文件和许可声明附在正文后。 |

依赖按 `requires` 递归导出，每个 skill 一份，按输出顺序先保存依赖。导出只写本机，重复运行会替换同名产物。修改源文件后需重新导出，并在应用中更新副本。导出的文件不进入 Git。

导出范围为技能根目录、`references/` 和 `assets/` 中的 Markdown、纯文本及许可证。含符号链接的技能会被拒绝。含 `scripts/` 的技能默认留在本地，若正文有独立可用的桌面部分，以独占一行的 `<!-- END DESKTOP -->` 为截止标记。例如 `proofread-markdown` 桌面版只出审校意见，应用修改仍在本地进行。导出前请核对文件访问、工具和账户权限，导出成功不代表应用已启用该技能。

## 外部 skill

外部 skill 以副本形式提交在 `skills/<name>/`，保留上游许可证，锁定的 commit 记录在 `skills.lock.json`。本地改过的副本需要三方合并，流程见 `skills/tiga-skills/SKILL.md`。

1. 运行 `uv run skills/tiga-skills/scripts/skills.py update` 预览全部更新，也可以在命令末尾列出要更新的名称。
2. 确认差异后，运行预览末尾带 `--apply ID` 的完整命令。编号绑定本批名称、来源、锁定版本和目标提交。若其中一项变化，或只想采纳一部分，按新的范围重新预览并确认。
3. 运行 `install` 刷新列表，再运行 `check`。

`install`、`update`（含预览）和 `export` 共用 `.tiga/write.lock`。有其他进程正在写入时，等它退出再重试。系统自动释放锁，无需删除文件。

## 测试

```bash
uv run python -m unittest discover -s tests -v
```
