---
name: tiga-skills
description: Manage the Tiga-Skills library at ~/Projects/Tiga/Skills. Use when adding, removing, installing, checking, updating, discovering or exporting skills, or diagnosing missing skills across local agents.
---

# Tiga-Skills 管理

仓库位于 `~/Projects/Tiga/Skills`。以下命令都在仓库根目录执行，需要本地文件访问权限、Git、uv 和 Python 3.11.4+。只有读取权限时可审查清单和链接，说明哪些操作未执行。

即使从其他项目调用，也先读 `~/Projects/Tiga/Skills/AGENTS.md`。引入或移除 skill、改变安装位置、修改外部 skill 的本地副本，或在其他仓库提交 skill 链接变更，都须先获得用户明确同意。同一任务中已授权的事项不重复询问。上游更新仍按下文的预览编号确认。

- `skills.toml`：唯一权威来源，记录有哪些 skill、装到哪里、外部 skill 的来源。
- `skills/<name>/`：每个 skill 的实际文件；外部 skill 是锁定版本的副本。
- `skills.lock.json`：外部 skill 锁定的上游 commit，由脚本写入。

确定性操作一律交给脚本：

```bash
uv run skills/tiga-skills/scripts/skills.py install           # 按清单创建、修复、清理链接，刷新 README skill 列表
uv run skills/tiga-skills/scripts/skills.py check             # 只读检查，含手动调用策略一致性，有问题时退出码为 1
uv run skills/tiga-skills/scripts/skills.py doctor            # 诊断本机各工具的技能加载情况
uv run skills/tiga-skills/scripts/skills.py export <name> [name...] [--for gemini|grok-bot]
uv run skills/tiga-skills/scripts/skills.py update [name...]  # 预览外部 skill 的上游变化
uv run skills/tiga-skills/scripts/skills.py update [name...] --apply ID
```

本地安装有两个范围。

- `user` 将每个 skill 链接到 `~/.agents/skills/`（Codex、Grok Build、Antigravity 共享）和 `~/.claude/skills/`（Claude Code）。
- `project:<路径>` 将 skill 链接到 `<路径>/.agents/skills/`，缺少 `<路径>/.claude/skills` 时创建指向 `../.agents/skills` 的链接。

只通过管理脚本维护链接。遇到其他来源的同名文件、目录或链接时保留原件，先说明冲突。Grok Bot 和 Gemini 桌面版的账户技能库由应用单独管理。

排查 skill 未加载时运行 `doctor`。分别汇报已核实、未验证和因项目未受信任而跳过的项目。不要替用户修改信任设置。

写入命令共用仓库锁，遇到占用时等其他进程结束后重试，保留锁文件。每个流程结束前运行 `check`，如实报告结果。

## 导出桌面版

1. 按用户指定的名称运行 `export`。默认生成 Gemini ZIP 和 Grok Bot Markdown，可用 `--for` 限定格式。先导出 `requires` 声明的依赖。
2. 核对 `.tiga/exports/` 下的产物、引用、许可声明和工具要求。含 `scripts/` 的技能仅当 `SKILL.md` 用独占一行的 `<!-- END DESKTOP -->` 标出独立可用的部分时才导出，且不打包脚本。保留本地版的完整工作流。
3. 告知用户文件路径、依赖顺序和功能限制。生成本地文件后停止，未经授权不上传、分享或写入账户。

## 新增自写 skill

只服务单个项目的 skill 不收进本仓库，直接写在该项目的 `.agents/skills/<name>/`；可跨项目复用的才按以下步骤处理。

1. 在 `skills/<name>/` 写 `SKILL.md`，`name` 与目录名一致。仅手动调用的 skill 在正文开头说明调用条件，在 frontmatter 设置 `disable-model-invocation: true`，并在 `agents/openai.yaml` 的 `policy` 下设置 `allow_implicit_invocation: false`。
2. 在 `skills.toml` 添加 `[skills.<name>]`，填写 `zh` 与 `targets`；它调用其他 skill 时，把它们写进 `requires`。
3. 运行 `install`、`check`。

## 引入外部 skill

1. 找到上游仓库与 skill 目录，阅读它的 `SKILL.md` 与仓库许可证。确认它自包含：不引用目录之外的文件；若它调用其他 skill（例如 "Call the Skill tool with ..."），把依赖一并引入、写进该条目的 `requires`，并告诉用户。
2. 在 `skills.toml` 添加条目：`upstream = { repo = "<git URL>", path = "<仓库内目录>" }`。
3. 运行 `update <name>` 预览，向用户说明变化，确认后按输出的 `update <name> --apply ID` 命令引入。目录内没有许可证时，脚本会复制仓库根目录的许可证。`skills/<name>/` 已存在且与上游不同时脚本拒绝引入，向用户说明，由用户决定如何处理该目录。
4. 运行 `install`、`check`。

## 安装到项目

在条目的 `targets` 中加入 `"project:~/Projects/<项目>"`，运行 `install`。项目里生成的是相对链接，只在本机有效；是否在该项目仓库中提交这些链接，先问用户。

## 移除 skill

若清单中有条目的 `requires` 包含它，先告诉用户。删除 `skills.toml` 中的条目、`skills/<name>/` 目录，以及 `skills.lock.json` 中的同名项（如有），再运行 `install` 清理链接；`check` 会报出因此未满足的依赖。

## 审查上游更新

1. 运行 `update`（不带 `--apply`），阅读每个 skill 的 diff。
2. 逐个向用户概括：行为有何变化；是否新增脚本、外部命令、网络访问或权限要求；是否新增对其他 skill 的依赖；给出是否采纳的建议。
3. 用户同意后，运行预览末尾带 `--apply ID` 的完整命令。仅采纳部分 skill 时按选定范围重新预览，核对已确认的提交和差异。内容有变或编号失效时重新向用户确认。新增或去掉了对其他 skill 的依赖时同步修改 `requires`。再运行 `install`（刷新 README 中的 commit）与 `check`。

本地改过的外部 skill 会被 `--apply` 拒绝，此时做三方合并。上游缓存位于 `.tiga/cache/` 下以仓库 URL 命名的目录：

- 基线：`git -C <缓存目录> show <锁定 commit>:<path>/<文件>`
- 上游：`git -C <缓存目录> show <已确认的目标 commit>:<path>/<文件>`
- 本地：`skills/<name>/` 中的当前文件

把上游变化合入本地文件并保留本地修改，然后把 `skills.lock.json` 中该项改为 `git -C <缓存目录> rev-parse <已确认的目标 commit>` 的结果。最后运行 `update <name>` 复核，另有新提交时单独审查。

## 发现新 skill

1. 从关注列表（`skills.toml` 的 `[watch].repos`）选仓库；用户另给的仓库同样适用。
2. 浅克隆到 `.tiga/cache/discover/`：`git clone --depth 1 --filter=blob:none <url> .tiga/cache/discover/<仓库名>`。该目录已存在时先删除再克隆，它只是缓存。
3. 检索其中各 `SKILL.md` 的 `name` 与 `description`，按用户需求推荐少量候选，说明用途、依赖、是否自包含、与已有 skill 是否重叠。
4. 用户选定后，按「引入外部 skill」处理。
