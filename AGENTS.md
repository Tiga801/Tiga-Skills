# Tiga-Skills

本仓库统一管理可跨项目复用的自写 skill 与精选外部 skill。Codex、Grok Build 和 Antigravity 共用 `.agents/skills/`，Claude Code 通过 `.claude/skills/` 读取同一份源文件。Grok Bot 和 Gemini 桌面版的账户技能库单独管理，详见 [README](README.md#安装位置)。

只服务单个项目的 skill 放在该项目的 `.agents/skills/`。全局 Agent 规则由 `~/Projects/Tiga/Configs/agents/GLOBAL-CONFIG.md` 统一维护。

## 结构

| 路径 | 用途 |
| --- | --- |
| `skills.toml` | 清单，唯一权威来源：有哪些 skill、装到哪里、外部 skill 的来源 |
| `skills.lock.json` | 外部 skill 锁定的上游 commit，由脚本写入 |
| `skills/<name>/` | 每个 skill 的实际文件；外部 skill 是锁定版本的副本 |
| `skills/tiga-skills/` | 管理本仓库的 skill，`scripts/skills.py` 是唯一的管理脚本 |
| `tests/` | 管理脚本的端到端测试 |
| `.tiga/` | 被 Git 忽略：安装记录、上游缓存与本地文件 |

## 命令

```bash
uv run skills/tiga-skills/scripts/skills.py install
uv run skills/tiga-skills/scripts/skills.py check
uv run skills/tiga-skills/scripts/skills.py doctor
uv run skills/tiga-skills/scripts/skills.py export <name> [name...] [--for gemini|grok-bot]
uv run skills/tiga-skills/scripts/skills.py update [name...] [--apply ID]
uv run python -m unittest discover -s tests -v
```

具体流程见 `skills/tiga-skills/SKILL.md`。

## 边界

**始终：**

- 增删 skill 或改变安装位置时，先改 `skills.toml`，再运行 `install`；结束前运行 `check`。
- 外部 skill 的更新先预览 diff、向用户说明变化，确认后再用该次预览输出的 `--apply ID` 命令。编号失效时重新预览并确认。
- 修改 `skills.py` 时先补端到端测试，再改实现，并跑完整测试。
- 导出只在本地生成文件，检查内容和依赖后告知路径。上传、保存到桌面账户或分享须另获授权。

**先询问：**

- 引入、移除 skill，或改变安装位置。
- 修改外部 skill 的本地副本（之后的更新需要三方合并）。
- 在其他项目仓库中提交 skill 链接的变化。

**绝不：**

- 手工创建或删除 `~/.claude/skills`、`~/.agents/skills` 与项目 `.agents/skills` 中指向本仓库的链接。
- 手工编辑 README 中 `<!-- BEGIN SKILL LIST -->` 与 `<!-- END SKILL LIST -->` 之间的内容。
- 手工修改 `skills.lock.json`，移除 skill 时删除同名项、三方合并完成后更新 commit 除外。
- 捏造 skill 名称、来源、commit 或描述。
