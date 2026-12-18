#!/usr/bin/env python3
"""Tiga-Skills 管理脚本。

以仓库根目录的 skills.toml 为唯一权威来源：
  install                    按清单创建、修复、清理链接，并刷新 README skill 列表
  check                      只读检查清单、skill 目录、调用策略、链接与 README，有问题时退出码为 1
  doctor                     检查本地运行环境、调用策略和各 Agent 实际发现的 skill
  export name...             按需导出桌面应用使用的本地文件
  update [name...]           预览外部 skill 的上游变化
  update [name...] --apply ID  采纳已预览的版本并更新 skills.lock.json

只依赖 Python 3.11.4+ 标准库与 git。
"""

import argparse
import fcntl
import functools
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "skills"
MANIFEST = ROOT / "skills.toml"
LOCK = ROOT / "skills.lock.json"
STATE = ROOT / ".tiga" / "installed.json"
CACHE = ROOT / ".tiga" / "cache"
README = ROOT / "README.md"
BEGIN, END = "<!-- BEGIN SKILL LIST -->", "<!-- END SKILL LIST -->"
# 用户级目录分别供 Claude Code 和读取共享目录的 Agent 使用
USER_DIRS = (".claude/skills", ".agents/skills")
# 项目里的 .claude/skills 指向同一项目的共享目录
BRIDGE = "../.agents/skills"
LICENSE_RE = re.compile(r"^(licen[cs]e|copying)(\.\w+)?$", re.I)
ESCAPE_RE = re.compile(r"\]\((\.\./[^)\s]*)\)")
# 比较本地副本与上游版本时忽略的系统与运行时产物
IGNORED = {".DS_Store", "__pycache__"}
# 清单条目与 upstream 允许的字段，拼错的字段不会被静默忽略
FIELDS = ("zh", "targets", "upstream", "requires")
UPSTREAM_FIELDS = ("repo", "path")


# ---------- 基础 ----------

def git(cwd, *args, binary=False):
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=not binary)
    if result.returncode:
        stderr = result.stderr if not binary else result.stderr.decode(errors="replace")
        raise SystemExit(f"git {' '.join(args)} 失败：\n{stderr.strip()}")
    return result.stdout if binary else result.stdout.strip()


def load_manifest():
    with MANIFEST.open("rb") as f:
        manifest = tomllib.load(f).get("skills", {})
    problems = []
    for name, spec in manifest.items():
        if unknown := spec.keys() - FIELDS:
            problems.append(f"skills.toml 中的 {name} 有未知字段：{'、'.join(sorted(unknown))}（可用：{'、'.join(FIELDS)}）")
        if "targets" not in spec:
            problems.append(f"skills.toml 中的 {name} 缺少 targets")
        if "upstream" in spec:
            upstream = spec["upstream"]
            if unknown := upstream.keys() - UPSTREAM_FIELDS:
                problems.append(f"skills.toml 中 {name} 的 upstream 有未知字段：{'、'.join(sorted(unknown))}")
            problems += [f"skills.toml 中 {name} 的 upstream 缺少 {k}" for k in UPSTREAM_FIELDS if k not in upstream]
    report(problems)
    return manifest


def load_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def report(problems, ok=None):
    if problems:
        print("\n".join(problems), file=sys.stderr)
        sys.exit(1)
    if ok:
        print(ok)


# ---------- 链接 ----------

def project_root(target):
    # 解析真实路径，保证相对链接按磁盘上的实际层级计算
    return Path(target.removeprefix("project:")).expanduser().resolve()


def project_dirs(manifest):
    return {
        project_root(t)
        for spec in manifest.values()
        for t in spec.get("targets", [])
        if t.startswith("project:")
    }


def missing_projects(manifest):
    """不存在的项目根目录多半是路径写错，只报告，不创建。"""
    return [
        f"项目目录不存在：{p}（检查 skills.toml 中的 project: 路径）"
        for p in sorted(project_dirs(manifest))
        if not p.is_dir()
    ]


def desired_links(manifest):
    """返回 {链接路径: 链接内容}。用户级写绝对路径，项目级写相对路径；跳过不存在的项目。"""
    links = {}
    for name, spec in manifest.items():
        source = SKILLS / name
        for target in spec.get("targets", []):
            if target == "user":
                for d in USER_DIRS:
                    links[Path.home() / d / name] = str(source)
            elif target.startswith("project:"):
                if not project_root(target).is_dir():
                    continue
                link = project_root(target) / ".agents" / "skills" / name
                links[link] = os.path.relpath(source, link.parent)
            else:
                raise SystemExit(f"skills.toml 中 {name} 的目标无法识别：{target}")
    return links


def is_managed(link):
    """只有指向本仓库 skills/ 的链接才归脚本管理，其余条目一律不动。"""
    if not link.is_symlink():
        return False
    target = Path(os.path.normpath(os.path.join(link.parent, os.readlink(link))))
    return target.is_relative_to(SKILLS)


def candidate_links(manifest):
    """可能需要清理的受管理链接：上次安装记录的，加上用户级与各项目目录里现有的。"""
    paths = {Path(p) for p in load_json(STATE, [])}
    dirs = [Path.home() / d for d in USER_DIRS] + [p / ".agents" / "skills" for p in project_dirs(manifest)]
    for d in dirs:
        if d.is_dir():
            paths.update(d.iterdir())
    return {p for p in paths if is_managed(p)}


def install(_args):
    manifest = load_manifest()
    desired = desired_links(manifest)
    changes, errors = [], missing_projects(manifest)
    for link in sorted(candidate_links(manifest) - desired.keys()):
        link.unlink()
        changes.append(f"删除 {link}")
    for link, target in sorted(desired.items()):
        if link.is_symlink() and os.readlink(link) == target:
            continue
        if is_managed(link):
            link.unlink()
        elif os.path.lexists(link):
            kind = f"指向 {os.readlink(link)} 的链接" if link.is_symlink() else "真实文件或目录"
            errors.append(f"{link} 已是{kind}，未改动")
            continue
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        changes.append(f"链接 {link} -> {target}")
    for project in sorted(p for p in project_dirs(manifest) if p.is_dir()):
        bridge = project / ".claude" / "skills"
        if not os.path.lexists(bridge):
            bridge.parent.mkdir(parents=True, exist_ok=True)
            bridge.symlink_to(BRIDGE)
            changes.append(f"链接 {bridge} -> {BRIDGE}")
    installed = [str(link) for link, target in desired.items() if link.is_symlink() and os.readlink(link) == target]
    save_json(STATE, sorted(installed))
    readme = render_readme(manifest)
    if README.read_text(encoding="utf-8") != readme:
        README.write_text(readme, encoding="utf-8")
        changes.append("刷新 README.md skill 列表")
    print("\n".join(changes) or "无变化")
    report(errors)


# ---------- README ----------

def render_readme(manifest):
    lock = load_json(LOCK, {})
    rows = ["| 名称 | 来源 | 安装位置 | 描述 |", "| --- | --- | --- | --- |"]
    for name in sorted(manifest):
        spec = manifest[name]
        upstream = spec.get("upstream")
        if upstream:
            repo = "/".join(upstream["repo"].removesuffix(".git").rstrip("/").split("/")[-2:])
            source = f"`{repo}` @ `{lock.get(name, '未引入')[:7]}`"
        else:
            source = "自写"
        where = "、".join("用户级" if t == "user" else f"项目 `{t.removeprefix('project:')}`" for t in spec.get("targets", []))
        rows.append(f"| {name} | {source} | {where} | {spec.get('zh', '')} |")
    text = README.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text:
        raise SystemExit(f"README.md 缺少 {BEGIN} / {END} 标记")
    start, end = text.index(BEGIN) + len(BEGIN), text.index(END)
    return text[:start] + "\n" + "\n".join(rows) + "\n" + text[end:]


# ---------- check ----------

def check_skill(name, spec, lock):
    directory = SKILLS / name
    skill_md = directory / "SKILL.md"
    if not skill_md.is_file():
        return [f"skills/{name} 缺少 SKILL.md"]
    problems = []
    match = re.match(r"---\n(.*?)\n---\n", skill_md.read_text(encoding="utf-8"), re.S)
    fields = dict(re.findall(r"^([\w-]+):[ \t]*(.*)$", match.group(1), re.M)) if match else {}
    actual = fields.get("name", "").strip("\"'")
    if actual != name:
        problems.append(f"skills/{name}/SKILL.md 的 name 是 {actual!r}，应为 {name!r}")
    if not fields.get("description"):
        problems.append(f"skills/{name}/SKILL.md 缺少 description")
    if not spec.get("zh"):
        problems.append(f"skills.toml 中的 {name} 缺少 zh 描述")
    if "upstream" in spec and name not in lock:
        problems.append(f"外部 skill {name} 尚未引入（先运行 update {name} 预览）")
    root = directory.resolve()
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(SKILLS)
        if path.is_symlink():
            if not path.resolve().is_relative_to(root):
                problems.append(f"skills/{rel} 链接到 skill 目录之外")
        elif path.suffix == ".md" and path.is_file():
            for ref in ESCAPE_RE.findall(path.read_text(encoding="utf-8")):
                if not (path.parent / ref).resolve().is_relative_to(root):
                    problems.append(f"skills/{rel} 引用了 skill 目录之外的 {ref}")
    return problems


def check_requires(name, spec, manifest):
    """被依赖的 skill 必须已登记，并覆盖依赖方的每个安装位置；用户级覆盖所有位置。"""
    problems = []
    for dep in spec.get("requires", []):
        if dep not in manifest:
            problems.append(f"{name} 依赖的 {dep} 不在 skills.toml 中")
            continue
        provided = manifest[dep].get("targets", [])
        if "user" in provided:
            continue
        projects = {project_root(t) for t in provided if t.startswith("project:")}
        for target in spec.get("targets", []):
            if target == "user" or project_root(target) not in projects:
                problems.append(f"{name} 依赖的 {dep} 没有装到 {target}")
    return problems


def check_policy(name):
    """只比较 frontmatter 和 policy 分区中本库使用的布尔开关。"""
    directory = SKILLS / name
    md, config = directory / "SKILL.md", directory / "agents/openai.yaml"
    if not md.is_file():
        return []
    front = md.read_text(encoding="utf-8").split("\n---\n", 1)[0]
    yaml = config.read_text(encoding="utf-8") if config.is_file() else ""
    section = re.search(r"^policy:[ \t]*(?:#[^\n]*)?\n(.*?)(?=^\S|\Z)", yaml, re.M | re.S)
    policy = section[1] if section else ""
    manual = re.search(r"^disable-model-invocation:[ \t]*(true|false)[ \t]*(?:#.*)?$", front, re.M)
    implicit = re.search(r"^[ \t]+allow_implicit_invocation:[ \t]*(true|false)[ \t]*(?:#.*)?$", policy, re.M)
    if (re.search(r"^disable-model-invocation:", front, re.M) and not manual or
            re.search(r"^[ \t]+allow_implicit_invocation:", policy, re.M) and not implicit):
        print(f"{name} 调用策略未验证，请核对 YAML 格式")
    elif bool(manual and manual[1] == "true") != bool(implicit and implicit[1] == "false"):
        return [f"{name} 调用策略不一致：核对 SKILL.md 与 agents/openai.yaml"]
    return []


def check_problems(manifest):
    lock = load_json(LOCK, {})
    problems = []
    dirs = {p.name for p in SKILLS.iterdir() if p.is_dir()}
    problems += [f"skills/{n} 未在 skills.toml 登记" for n in sorted(dirs - manifest.keys())]
    problems += [f"skills.toml 中的 {n} 没有对应目录" for n in sorted(manifest.keys() - dirs)]
    for name in sorted(manifest.keys() & dirs):
        problems += check_skill(name, manifest[name], lock)
        problems += check_policy(name)
    for name in sorted(manifest):
        problems += check_requires(name, manifest[name], manifest)
    external = {n for n, s in manifest.items() if "upstream" in s}
    problems += [f"skills.lock.json 中的 {n} 不是外部 skill" for n in sorted(lock.keys() - external)]
    desired = desired_links(manifest)
    for link, target in sorted(desired.items()):
        if not os.path.lexists(link):
            problems.append(f"缺失链接 {link}")
        elif not link.is_symlink() or os.readlink(link) != target:
            problems.append(f"链接不符 {link}（应指向 {target}）")
        elif not link.exists():
            problems.append(f"链接失效 {link}")
    problems += [f"多余链接 {l}（运行 install 清理）" for l in sorted(candidate_links(manifest) - desired.keys())]
    problems += missing_projects(manifest)
    for project in sorted(p for p in project_dirs(manifest) if p.is_dir()):
        bridge = project / ".claude" / "skills"
        if not (bridge.is_symlink() and os.readlink(bridge) == BRIDGE):
            problems.append(f"{bridge} 不是指向 {BRIDGE} 的链接，Claude Code 读不到该项目的 skill")
    if README.read_text(encoding="utf-8") != render_readme(manifest):
        problems.append("README.md skill 列表已过期（运行 install 刷新）")
    return problems


def check(_args):
    report(check_problems(load_manifest()), ok="全部正常")


# ---------- doctor ----------

def local_diagnostics(manifest):
    """检查其他本机目录里的同名来源。"""
    problems = []
    home = Path.home()
    for name, spec in manifest.items():
        md = SKILLS / name / "SKILL.md"
        if not md.is_file():
            continue
        if "user" in spec["targets"]:
            for folder in (".gemini/config", ".gemini", ".gemini/antigravity-cli", ".grok", ".cursor"):
                other = home / folder / "skills" / name / "SKILL.md"
                if other.is_file() and other.resolve() != md.resolve():
                    problems.append(f"{name} 同名来源：{other}")
    return problems


def codex_skills(roots):
    """只请求本地技能列表，不创建对话。整个请求超时后关闭子进程。"""
    with subprocess.Popen(["codex", "app-server", "--stdio"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
        timer = threading.Timer(12, proc.kill)
        timer.start()
        try:
            def rpc(method, params, request_id=None):
                request = {"jsonrpc": "2.0", "method": method, "params": params}
                if request_id is not None:
                    request["id"] = request_id
                print(json.dumps(request), file=proc.stdin, flush=True)
                if request_id is None:
                    return
                for line in proc.stdout:
                    response = json.loads(line)
                    if response.get("id") == request_id:
                        return response["result"]
                raise ValueError("未收到答复")

            rpc("initialize", {"clientInfo": {"name": "tiga_skills", "version": "1"}}, 1)
            rpc("initialized", {})
            result = rpc("skills/list", {"cwds": list(map(str, roots)), "forceReload": True}, 2)
            return {Path(row["cwd"]).resolve(): row for row in result["data"]}
        finally:
            timer.cancel()
            proc.kill()


def compare_skills(label, row, expected):
    problems = []
    if not isinstance(row["skills"], list):
        raise ValueError("缺少技能列表")
    if row.get("errors"):
        problems.append(f"{label} 加载出错，请在该工具中查看详情")
    count = 0
    for name in sorted(expected):
        matches = [s for s in row["skills"] if s["name"] == name]
        if not matches:
            problems.append(f"{label} 未发现 {name}")
            continue
        if len(matches) > 1:
            problems.append(f"{label} 重复加载 {name}")
            continue
        entry = matches[0]
        path = entry.get("path") or entry.get("source", {}).get("path")
        if not entry.get("enabled", True) or entry.get("disabled"):
            problems.append(f"{label} 已停用 {name}")
        elif not path:
            print(f"{label} {name} 来源未验证")
        elif Path(path).resolve() != (SKILLS / name / "SKILL.md").resolve():
            problems.append(f"{label} {name} 同名来源覆盖了本仓库版本")
        else:
            count += 1
    print(f"{label} 已核实 {count}/{len(expected)}")
    return problems


def doctor(_args):
    manifest = load_manifest()
    problems = check_problems(manifest) + local_diagnostics(manifest)
    print(f"Python {sys.version.split()[0]}（管理脚本需要 3.11.4+）")
    if sys.version_info < (3, 11, 4):
        problems.append("请升级 Python 至 3.11.4 或更高版本")
    roots = [ROOT, *sorted(p for p in project_dirs(manifest) if p.is_dir() and p != ROOT)]
    users = {n for n, s in manifest.items() if "user" in s["targets"]}
    tools = {"uv": "uv", "git": "Git", "codex": "Codex", "grok": "Grok Build",
             "claude": "Claude Code", "agy": "Antigravity CLI"}
    for cmd, tool in tools.items():
        if not shutil.which(cmd):
            print(f"{tool} 未安装或不在 PATH，未验证")
            continue
        try:
            version = subprocess.run([cmd, "--version"], capture_output=True, text=True,
                                     check=True, timeout=5).stdout.strip().splitlines()
            print(f"{tool} {version[0] if version else '版本未验证'}")
            if cmd in ("uv", "git"):
                continue
            if cmd in ("claude", "agy"):
                print(f"  {tool} 实际加载和项目信任未验证，请在客户端查看技能列表")
                continue
            if cmd == "codex":
                rows = codex_skills(roots)
                print("  Codex 项目信任未验证")
            for root in roots:
                label = f"  {tool} [{root}]"
                project = {n for n, s in manifest.items()
                           if root in project_dirs({n: s})}
                if cmd == "grok":
                    output = subprocess.run([cmd, "inspect", "--json"], cwd=root, capture_output=True,
                                            text=True, check=True, timeout=10)
                    row = json.loads(output.stdout)
                    trusted = row.get("projectTrusted")
                    if trusted is False:
                        print(f"{label} 未受信任，跳过项目级检查：{'、'.join(sorted(project)) or '无'}")
                        project = set()
                    else:
                        print(f"{label} {'已受信任' if trusted else '信任状态未验证'}")
                else:
                    row = rows[root]
                problems += compare_skills(label, row, users | project)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
            # CLI 输出可能含私人配置，失败时不回显。
            print(f"  {tool} 未验证，请检查命令权限、版本及输出格式")
    print("Grok Bot 和 Gemini 桌面版账户技能库未验证。")
    report(problems)


# ---------- export ----------

def export_order(names, manifest):
    """先导出依赖。每个 skill 都有独立的包，不拼接多个入口。"""
    ordered, visiting = [], set()

    def visit(name):
        if name not in manifest:
            raise SystemExit(f"未登记的 skill：{name}")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise SystemExit(f"无法导出此名称：{name}")
        if name in visiting:
            raise SystemExit(f"循环依赖：{name}")
        if name in ordered:
            return
        visiting.add(name)
        for dep in manifest[name].get("requires", []):
            visit(dep)
        visiting.remove(name)
        ordered.append(name)

    for name in names:
        visit(name)
    return ordered


def desktop_files(name, spec, lock):
    directory = SKILLS / name
    if directory.is_symlink() or any(p.is_symlink() for p in directory.rglob("*")):
        raise SystemExit(f"{name} 含符号链接，未导出")
    report(check_skill(name, spec, lock))
    main = (directory / "SKILL.md").read_text(encoding="utf-8")
    front, body = main.split("\n---\n", 1)
    # 只认正文里独占一行的标记，忽略说明文字中的行内引用。
    boundary = re.search(r"^<!-- END DESKTOP -->[ \t]*$", body, re.M)
    if (directory / "scripts").exists() and not boundary:
        raise SystemExit(f"{name} 需要本地脚本，未声明可独立使用的桌面部分，未导出")
    if boundary:
        body = body[:boundary.start()]
        if not body.strip():
            raise SystemExit(f"{name} 桌面版正文为空，未导出")
    notes = []
    if re.search(r"^disable-model-invocation:\s*true\s*$", front, re.M) and "仅在用户明确调用" not in body:
        notes.append(f"仅在用户明确调用 {name} 时执行。")
    if deps := spec.get("requires"):
        notes.append(f"请先启用以下技能，并按名称调用：{'、'.join(deps)}。")
    if re.search(r"\bsub-?agent[s]?\b", body, re.I):
        notes.append("无法使用子 Agent 时，自行使用当前可用的工具核实信息，注明无法核实的部分。")
    if notes:
        body = "\n" + "\n".join(notes) + "\n\n" + body.lstrip()
    main = front + "\n---\n" + body
    files = {"SKILL.md": main.rstrip() + "\n"}
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory)
        if any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
            continue
        if len(rel.parts) > 1 and rel.parts[0] not in ("references", "assets"):
            continue
        if not path.is_file() or rel.as_posix() == "SKILL.md":
            continue
        if path.suffix.lower() not in (".md", ".markdown", ".txt") and not LICENSE_RE.fullmatch(path.name):
            raise SystemExit(f"{name} 含未支持的文件 {rel}，请核对桌面兼容性")
        key = rel.as_posix() if path.suffix else f"{rel}.txt"
        if key in files:
            raise SystemExit(f"{name} 导出文件重名：{key}")
        files[key] = path.read_text(encoding="utf-8")
    return files


def export(args):
    manifest, lock = load_manifest(), load_json(LOCK, {})
    names = export_order(args.names, manifest)
    targets = [args.target] if args.target else ["gemini", "grok-bot"]
    root = STATE.parent / "exports"
    if root.is_symlink() or any((root / target).is_symlink() for target in targets):
        raise SystemExit("导出目录是符号链接，未写入")
    # 整批校验通过后再发布，失败时保留此前导出的文件。
    with tempfile.TemporaryDirectory(dir=STATE.parent) as tmp:
        outputs = []
        for name in names:
            files = desktop_files(name, manifest[name], lock)
            if "gemini" in targets:
                if sum(len(text.encode()) for text in files.values()) > 100_000_000:
                    raise SystemExit(f"{name} 超出 Gemini 的 100 MB 限制")
                archive = Path(tmp) / f"{name}.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    for rel, text in files.items():
                        z.writestr(zipfile.ZipInfo(rel), text, compress_type=zipfile.ZIP_DEFLATED)
                outputs.append((archive, root / "gemini" / archive.name))
            if "grok-bot" in targets:
                doc = Path(tmp) / f"{name}.md"
                parts = [f"请把以下内容保存为私有技能 {name}，保留附录和许可声明。本次只保存，不执行。"]
                parts += [f"## {rel}\n\n{text.rstrip()}" for rel, text in files.items()]
                doc.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
                outputs.append((doc, root / "grok-bot" / doc.name))
        for src, dest in outputs:
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dest)
            print(f"已导出 {dest}")


# ---------- update ----------

@functools.cache
def fetch(repo):
    """把上游仓库拉到 .tiga/cache/：只取提交与目录结构，文件内容按需下载；每次运行每个仓库只拉一次。"""
    cache = CACHE / re.sub(r"[^\w.-]+", "-", repo.removesuffix(".git")).strip("-")
    if cache.exists():
        git(cache, "fetch", "--quiet", "origin")
    else:
        CACHE.mkdir(parents=True, exist_ok=True)
        git(CACHE, "clone", "--quiet", "--filter=blob:none", "--no-checkout", repo, str(cache))
    return cache


def materialize(cache, commit, path, dest):
    """导出上游某个 commit 的 skill 目录；目录内没有许可证时补上仓库根目录的许可证。"""
    data = git(cache, "archive", "--format=tar", commit, "--", path, binary=True)
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(tmp, filter="data")
        if not (Path(tmp) / path).is_dir():
            raise SystemExit(f"上游 {commit[:12]} 中没有目录 {path}")
        shutil.copytree(Path(tmp) / path, dest, symlinks=True)
    if not any(LICENSE_RE.match(p.name) for p in dest.iterdir()):
        names = git(cache, "ls-tree", "--name-only", commit).splitlines()
        license_name = next((n for n in names if LICENSE_RE.match(n)), None)
        if license_name:
            (dest / license_name).write_bytes(git(cache, "show", f"{commit}:{license_name}", binary=True))
        else:
            print(f"警告：上游 {path} 没有许可证文件", file=sys.stderr)
    return dest


def snapshot(directory):
    """目录内容的可比较快照：相对路径 -> 文件内容或链接目标。"""
    return {
        str(p.relative_to(directory)): os.readlink(p) if p.is_symlink() else p.read_bytes()
        for p in directory.rglob("*")
        if (p.is_symlink() or p.is_file()) and not IGNORED & set(p.relative_to(directory).parts)
    }


def preview_diff(tmp):
    """比较实际将安装的文件，包括从上游根目录补入的许可证。"""
    result = subprocess.run(
        ["git", "diff", "--no-index", "--no-ext-diff", "--no-textconv", "--", "base", "new"],
        cwd=tmp, capture_output=True, text=True, errors="replace",
    )
    if result.returncode not in (0, 1):
        raise SystemExit(f"无法预览差异：{result.stderr.strip()}")
    print(result.stdout.rstrip() or "（上游有新提交，但安装内容没有变化）")


def preview_id(plan):
    # 绑定所选 skill、来源、基线和上游提交，避免并发预览相互覆盖。
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:16]


def update(args):
    manifest = load_manifest()
    external = {n: s["upstream"] for n, s in manifest.items() if "upstream" in s}
    names = list(dict.fromkeys(args.names)) or sorted(external)
    unknown = [n for n in names if n not in external]
    if unknown:
        raise SystemExit(f"不是外部 skill：{', '.join(unknown)}")
    lock = load_json(LOCK, {})
    plan = {}
    for name in names:
        source = external[name]
        head = git(fetch(source["repo"]), "rev-parse", "origin/HEAD")
        plan[name] = (source, lock.get(name), head)
    token = preview_id(plan)
    if args.apply is not None and args.apply != token:
        raise SystemExit("预览编号与当前清单、锁定版本或上游提交不符，请重新预览并确认。")
    problems = []
    for name, (source, locked, latest) in plan.items():
        path = source["path"]
        cache = fetch(source["repo"])
        dest = SKILLS / name
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base"
            if locked:
                materialize(cache, locked, path, base)
                modified = not dest.exists() or snapshot(dest) != snapshot(base)
                status = "本地有修改" if modified else "本地未改动"
                if locked == latest:
                    print(f"== {name}：已是最新 {latest[:12]}（{status}）")
                    continue
                print(f"== {name}：{locked[:12]} -> {latest[:12]}（{status}）")
            else:
                base.mkdir()
            fresh = materialize(cache, latest, path, Path(tmp) / "new")
            if not locked:
                modified = dest.exists() and snapshot(dest) != snapshot(fresh)
                status = "（本地已有目录且与上游不同）" if modified else ""
                print(f"== {name}：尚未引入，上游最新 {latest[:12]}{status}")
            if not args.apply:
                preview_diff(tmp)
                continue
            if modified:
                reason = "本地有修改，请按三方合并流程处理" if locked else "本地已有目录且与上游不同"
                problems.append(f"{name} {reason}，未采纳")
                continue
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(fresh, dest, symlinks=True)
        # 每采纳一个就写入，后面的 skill 失败时副本与锁定 commit 仍然一致
        lock[name] = latest
        save_json(LOCK, lock)
        print(f"已采纳 {name} @ {latest[:12]}")
    if not args.apply and any(base != head for _, base, head in plan.values()):
        print("确认后运行：")
        print(f"uv run skills/tiga-skills/scripts/skills.py update {' '.join(names)} --apply {token}")
    report(problems)


def main():
    parser = argparse.ArgumentParser(description="Tiga-Skills 管理脚本")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "install", help="按清单创建、修复、清理链接并刷新 README",
        description=(
            "用户级 skill 安装到共享目录 ~/.agents/skills 和 Claude Code 的 ~/.claude/skills。"
            "项目级 skill 安装到项目的 .agents/skills，缺少 .claude/skills 时创建指向共享目录的链接。"
            "仅管理本地链接，不同步到桌面应用的账户技能库。"
        ),
    )
    sub.add_parser("check", help="只读检查清单、skill 目录、链接与 README")
    sub.add_parser("doctor", help="只读诊断本地工具、调用策略和技能加载情况")
    e = sub.add_parser("export", help="按名称导出本地文件，不上传")
    e.add_argument("names", nargs="+", help="要导出的 skill 名称，自动包含依赖")
    e.add_argument("--for", dest="target", choices=("gemini", "grok-bot"), help="只生成指定格式，默认两种")
    p = sub.add_parser("update", help="预览或采纳外部 skill 的上游更新")
    p.add_argument("names", nargs="*", help="只处理这些 skill，默认全部外部 skill")
    p.add_argument("--apply", metavar="ID", help="采纳已确认的预览编号对应的版本")
    args = parser.parse_args()
    if args.command in ("check", "doctor"):
        return {"check": check, "doctor": doctor}[args.command](args)
    # 预览也会更新 Git 缓存。保留锁文件，进程退出时系统自动释放锁。
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with (STATE.parent / "write.lock").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("其他进程正在写入本仓库，请稍后重试。")
        {"install": install, "update": update, "export": export}[args.command](args)


if __name__ == "__main__":
    main()
