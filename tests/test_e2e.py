"""skills.py 端到端测试。

每个用例都在临时目录里搭一套独立的仓库、HOME、项目和上游 git 仓库，
通过子进程调用真实脚本，不触碰本机配置，也不访问网络。

覆盖的失败方式：
1. 用户级链接没有同时装到共享目录与 Claude Code 目录
2. 重复执行 install 产生多余改动
3. install 改动或删除了不归它管理的条目（synced/、别人的链接、普通文件）
4. 从清单移除 skill 或整个项目后，旧链接残留
5. 项目级链接不是相对路径，或缺少 .claude/skills 桥接链接
6. 目标位置已有真实目录或别人的有效链接时被覆盖
7. 漏修本仓库的失效链接，或误改其他来源的失效链接
8. check 漏报缺失链接、frontmatter 错误、未登记目录、README 过期、越界引用
9. 首次引入外部 skill 时没有锁定 commit 或丢失上游 LICENSE
10. 预览更新时修改了文件；采纳更新后锁定 commit 未前进
11. 本地改过的外部 skill 被上游版本直接覆盖
12. 一次采纳多个 skill 时中途失败，已替换的副本与锁定 commit 错位
13. requires 中的 skill 未登记或没有覆盖依赖方的安装位置时，check 没有报出
14. project: 路径不存在（如拼写错误）时，install 静默创建该目录，check 报全部正常
15. 清单字段拼错或缺少必填字段时被静默忽略，或抛出 traceback
16. 首次引入时覆盖了 skills/<name>/ 中已有且与上游不同的内容
17. 安装帮助没列出本地安装目录，或查看帮助时写入了链接
18. 并发写入，或采纳未预览的版本
19. doctor 混淆实际加载与静态检查，漏报同名冲突、调用策略不一致或项目未受信任
20. 导出遗漏引用、许可或依赖，打包了私有文件，或更改了原件
21. 本地脚本、越界链接、未知名称或依赖环导致不可用的导出包
22. check 漏报调用策略冲突，或误读正文和其他配置分区，影响 doctor 或桌面导出
"""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "tiga-skills" / "scripts" / "skills.py"

README = textwrap.dedent("""\
    # 测试仓库

    <!-- BEGIN SKILL LIST -->
    <!-- END SKILL LIST -->
    """)


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def write_skill(directory, name, body="正文"):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {name} 的描述\n---\n\n{body}\n", encoding="utf-8"
    )


class SkillsE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repo = self.tmp / "repo"
        script_dir = self.repo / "skills" / "tiga-skills" / "scripts"
        script_dir.mkdir(parents=True)
        shutil.copy(SCRIPT, script_dir / "skills.py")
        write_skill(self.repo / "skills" / "tiga-skills", "tiga-skills")
        write_skill(self.repo / "skills" / "alpha", "alpha")
        (self.repo / "README.md").write_text(README, encoding="utf-8")
        self.project = self.home / "Projects" / "demo"
        self.project.mkdir(parents=True)

    # ---------- 辅助 ----------

    def manifest(self, text):
        (self.repo / "skills.toml").write_text(textwrap.dedent(text), encoding="utf-8")

    def cli(self, *args, ok=True, env=None):
        result = subprocess.run(
            [sys.executable, str(self.repo / "skills" / "tiga-skills" / "scripts" / "skills.py"), *args],
            env={**os.environ, "HOME": str(self.home), **(env or {})}, timeout=30, capture_output=True, text=True,
        )
        output = result.stdout + result.stderr
        if ok:
            self.assertEqual(result.returncode, 0, output)
        else:
            self.assertNotEqual(result.returncode, 0, output)
        return output

    def make_upstream(self):
        """创建一个上游仓库：skills/beta 加根目录 LICENSE。"""
        up = self.tmp / "upstream"
        write_skill(up / "skills" / "beta", "beta", body="第一版")
        (up / "LICENSE").write_text("MIT License\n", encoding="utf-8")
        git(up, "init", "-q", "-b", "main")
        git(up, "add", ".")
        git(up, "commit", "-q", "-m", "v1")
        return up

    def upstream_commit(self, up, body):
        write_skill(up / "skills" / "beta", "beta", body=body)
        git(up, "commit", "-q", "-am", body)

    def head(self, up):
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=up, capture_output=True, text=True).stdout.strip()

    def beta_manifest(self, up):
        self.manifest(f"""\
            [skills.tiga-skills]
            zh = "管理"
            targets = ["user"]

            [skills.alpha]
            zh = "阿尔法"
            targets = ["user"]

            [skills.beta]
            zh = "贝塔"
            targets = ["user"]
            upstream = {{ repo = "file://{up}", path = "skills/beta" }}
            """)

    def basic_manifest(self, alpha_targets='["user"]'):
        self.manifest(f"""\
            [skills.tiga-skills]
            zh = "管理"
            targets = ["user"]

            [skills.alpha]
            zh = "阿尔法"
            targets = {alpha_targets}
            """)

    # ---------- install ----------

    def test_install_help_lists_local_destinations_without_installing(self):
        self.basic_manifest()
        output = self.cli("install", "--help")
        for directory in (".agents/skills", ".claude/skills"):
            self.assertIn(f"~/{directory}", output)
            self.assertFalse(os.path.lexists(self.home / directory))

    def test_install_links_user_skills_to_shared_and_claude_directories(self):
        self.basic_manifest()
        self.cli("install")
        for agent_dir in (".claude/skills", ".agents/skills"):
            for name in ("tiga-skills", "alpha"):
                link = self.home / agent_dir / name
                self.assertTrue(link.is_symlink(), link)
                self.assertEqual(link.resolve(), (self.repo / "skills" / name).resolve())
        readme = (self.repo / "README.md").read_text(encoding="utf-8")
        self.assertIn("| alpha | 自写 | 用户级 | 阿尔法 |", readme)

    def test_install_is_idempotent(self):
        self.basic_manifest()
        self.cli("install")
        self.assertIn("无变化", self.cli("install"))

    def test_install_leaves_foreign_entries(self):
        claude = self.home / ".claude" / "skills"
        (claude / "synced" / "x").mkdir(parents=True)
        other = self.tmp / "other-skill"
        write_skill(other, "other")
        (claude / "other").symlink_to(other)
        (claude / "notes.txt").write_text("keep", encoding="utf-8")
        self.basic_manifest()
        self.cli("install")
        self.assertTrue((claude / "synced" / "x").is_dir())
        self.assertEqual((claude / "other").resolve(), other.resolve())
        self.assertEqual((claude / "notes.txt").read_text(encoding="utf-8"), "keep")

    def test_install_removes_links_dropped_from_manifest(self):
        self.basic_manifest(alpha_targets=f'["user", "project:{self.project}"]')
        self.cli("install")
        project_link = self.project / ".agents" / "skills" / "alpha"
        self.assertTrue(project_link.is_symlink())
        # 整个 alpha 条目连同项目目标一起删掉，仍应清理项目里的链接
        shutil.rmtree(self.repo / "skills" / "alpha")
        self.manifest("""\
            [skills.tiga-skills]
            zh = "管理"
            targets = ["user"]
            """)
        self.cli("install")
        self.assertFalse(os.path.lexists(self.home / ".claude" / "skills" / "alpha"))
        self.assertFalse(os.path.lexists(self.home / ".agents" / "skills" / "alpha"))
        self.assertFalse(os.path.lexists(project_link))
        self.assertTrue((self.home / ".claude" / "skills" / "tiga-skills").is_symlink())

    def test_install_project_target(self):
        self.basic_manifest(alpha_targets=f'["project:~/Projects/demo"]')
        self.cli("install")
        link = self.project / ".agents" / "skills" / "alpha"
        self.assertFalse(os.path.isabs(os.readlink(link)), os.readlink(link))
        self.assertEqual(link.resolve(), (self.repo / "skills" / "alpha").resolve())
        bridge = self.project / ".claude" / "skills"
        self.assertEqual(os.readlink(bridge), "../.agents/skills")
        self.assertFalse(os.path.lexists(self.project / ".codex"))
        self.assertFalse(os.path.lexists(self.home / ".claude" / "skills" / "alpha"))

    def test_install_refuses_to_overwrite_real_dir_or_foreign_link(self):
        real = self.home / ".claude" / "skills" / "alpha"
        write_skill(real, "alpha", body="手写的")
        other = self.tmp / "other-alpha"
        write_skill(other, "alpha")
        codex = self.home / ".agents" / "skills"
        codex.mkdir(parents=True)
        (codex / "alpha").symlink_to(other)
        self.basic_manifest()
        output = self.cli("install", ok=False)
        self.assertIn("未改动", output)
        self.assertIn("手写的", (real / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual((codex / "alpha").resolve(), other.resolve())
        # 其余条目照常安装
        self.assertTrue((self.home / ".claude" / "skills" / "tiga-skills").is_symlink())

    def test_missing_project_dir_is_reported_not_created(self):
        self.basic_manifest(alpha_targets='["project:~/Projects/tpyo"]')
        output = self.cli("install", ok=False)
        self.assertIn("项目目录不存在", output)
        self.assertFalse(os.path.lexists(self.home / "Projects" / "tpyo"))
        # 其余目标照常安装
        self.assertTrue((self.home / ".claude" / "skills" / "tiga-skills").is_symlink())
        self.assertIn("项目目录不存在", self.cli("check", ok=False))
        self.assertFalse(os.path.lexists(self.home / "Projects" / "tpyo"))

    def test_manifest_rejects_unknown_or_missing_fields(self):
        cases = {
            'targets = ["user"]\nrequries = ["x"]': ("requries",),
            'target = ["user"]': ("target", "缺少 targets"),
            'targets = ["user"]\nupstream = { repo = "file:///x" }': ("缺少 path",),
            'targets = ["user"]\nupstream = { repo = "file:///x", path = "p", ref = "main" }': ("ref",),
        }
        for body, expected in cases.items():
            self.manifest(f'[skills.tiga-skills]\nzh = "管理"\ntargets = ["user"]\n\n'
                          f'[skills.alpha]\nzh = "阿尔法"\n{body}\n')
            for command in ("install", "check", "update"):
                with self.subTest(body=body, command=command):
                    output = self.cli(command, ok=False)
                    for text in expected:
                        self.assertIn(text, output)
                    self.assertNotIn("Traceback", output)
        # 清单有误时 install 不做任何改动
        self.assertFalse(os.path.lexists(self.home / ".claude"))

    def test_install_preserves_foreign_broken_link_even_if_previously_managed(self):
        self.basic_manifest()
        self.cli("install")
        link = self.home / ".agents/skills/alpha"
        link.unlink()
        target = self.tmp / "old-location" / "alpha"
        link.symlink_to(target)
        self.assertIn("未改动", self.cli("install", ok=False))
        self.assertEqual(os.readlink(link), str(target))

    def test_install_repairs_broken_link(self):
        claude = self.home / ".claude" / "skills"
        claude.mkdir(parents=True)
        (claude / "alpha").symlink_to(self.repo.resolve() / "skills" / "old-alpha")
        self.basic_manifest()
        self.cli("install")
        self.assertEqual((claude / "alpha").resolve(), (self.repo / "skills" / "alpha").resolve())

    # ---------- check ----------

    def test_check_reports_clean_state(self):
        self.basic_manifest()
        self.cli("install")
        self.assertIn("全部正常", self.cli("check"))

    def test_check_reports_policy_drift_without_blocking_export(self):
        self.basic_manifest()
        self.cli("install")
        skill = self.repo / "skills/alpha"
        md = skill / "SKILL.md"
        config = skill / "agents/openai.yaml"
        config.parent.mkdir()
        original = md.read_text()
        md.write_text(original.replace("name: alpha", "name: alpha\ndisable-model-invocation: true"))
        self.assertIn("alpha 调用策略不一致", self.cli("check", ok=False))
        self.assertEqual(self.doctor(ok=False).count("alpha 调用策略不一致"), 1)
        self.cli("export", "alpha", "--for", "grok-bot")
        self.assertIn("仅在用户明确调用", (self.repo / ".tiga/exports/grok-bot/alpha.md").read_text())

        config.write_text("policy:\n  allow_implicit_invocation: false  # 仅手动\n")
        self.assertIn("全部正常", self.cli("check"))
        md.write_text(original + "\ndisable-model-invocation: true\n")
        self.assertIn("alpha 调用策略不一致", self.cli("check", ok=False))

    def test_check_compares_only_invocation_flags_in_their_own_sections(self):
        self.basic_manifest()
        self.cli("install")
        skill = self.repo / "skills/alpha"
        md = skill / "SKILL.md"
        md.write_text(md.read_text().replace("name: alpha", "name: alpha\ndisable-model-invocation: true  # 手动"))
        config = skill / "agents/openai.yaml"
        config.parent.mkdir()
        config.write_text("interface:\n  allow_implicit_invocation: false\n")
        self.assertIn("alpha 调用策略不一致", self.cli("check", ok=False))
        config.write_text("interface:\n  allow_implicit_invocation: false\npolicy:\n  allow_implicit_invocation: true\n")
        self.assertIn("alpha 调用策略不一致", self.cli("check", ok=False))
        md.write_text(md.read_text().replace("true  # 手动", "false"))
        self.assertIn("全部正常", self.cli("check"))

    def test_check_reports_problems(self):
        self.basic_manifest()
        self.cli("install")
        (self.home / ".agents" / "skills" / "alpha").unlink()
        write_skill(self.repo / "skills" / "tiga-skills", "wrong-name")
        write_skill(self.repo / "skills" / "orphan", "orphan")
        write_skill(self.repo / "skills" / "alpha", "alpha", body="见 [共享说明](../../docs/x.md)")
        readme = self.repo / "README.md"
        readme.write_text(README, encoding="utf-8")
        output = self.cli("check", ok=False)
        for expected in ("缺失", "wrong-name", "orphan", "README", "../../docs/x.md"):
            self.assertIn(expected, output)

    def test_check_reports_unmet_requires(self):
        write_skill(self.repo / "skills" / "dep", "dep")
        (self.home / "Projects" / "other").mkdir()
        self.manifest(f"""\
            [skills.tiga-skills]
            zh = "管理"
            targets = ["user"]

            [skills.alpha]
            zh = "阿尔法"
            targets = ["user"]
            requires = ["dep", "missing"]

            [skills.dep]
            zh = "依赖"
            targets = ["project:{self.home / 'Projects' / 'other'}"]
            """)
        self.cli("install")
        output = self.cli("check", ok=False)
        self.assertIn("alpha 依赖的 missing 不在", output)
        self.assertIn("alpha 依赖的 dep 没有装到 user", output)

    def test_check_accepts_requires_covered_by_user_or_same_project(self):
        write_skill(self.repo / "skills" / "dep", "dep")
        self.manifest(f"""\
            [skills.tiga-skills]
            zh = "管理"
            targets = ["user"]

            [skills.alpha]
            zh = "阿尔法"
            targets = ["project:~/Projects/demo"]
            requires = ["dep", "tiga-skills"]

            [skills.dep]
            zh = "依赖"
            targets = ["project:{self.project}"]
            """)
        self.cli("install")
        self.assertIn("全部正常", self.cli("check"))

    def test_write_lock_guards_install_and_update(self):
        self.basic_manifest()
        state = self.repo / ".tiga"
        state.mkdir()
        with (state / "write.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for command in ("install", "update"):
                self.assertIn("正在写入", self.cli(command, ok=False))
            self.assertFalse((self.home / ".agents").exists())
        self.cli("install")

    # ---------- doctor ----------

    def fake_tool(self, name, code):
        tool = self.tmp / "bin" / name
        tool.parent.mkdir(exist_ok=True)
        tool.write_text(f"#!{sys.executable}\n" + textwrap.dedent(code), encoding="utf-8")
        tool.chmod(0o755)

    def doctor(self, ok=True):
        return self.cli("doctor", ok=ok, env={"PATH": str(self.tmp / "bin")})

    def test_doctor_marks_unknowns_and_does_not_write(self):
        self.basic_manifest()
        self.cli("install")
        self.fake_tool("grok", 'print("bad response")')
        self.fake_tool("claude", 'print("2.0.1")')
        before = {f: f.stat().st_mtime_ns for f in self.repo.rglob("*")}
        out = self.doctor()
        for value in ("Codex", "未安装", "未验证", "2.0.1", "uv", "Git", "Python", "Grok Build"):
            self.assertIn(value, out)
        self.assertEqual(before, {f: f.stat().st_mtime_ns for f in self.repo.rglob("*")})

    def test_doctor_reports_policy_drift_and_shadowing(self):
        self.basic_manifest()
        self.cli("install")
        md = self.repo / "skills/alpha/SKILL.md"
        md.write_text(md.read_text().replace("name: alpha", "name: alpha\ndisable-model-invocation: true"))
        write_skill(self.home / ".gemini/config/skills/alpha", "alpha")
        out = self.doctor(ok=False)
        self.assertIn("调用策略", out)
        self.assertIn("同名", out)
        self.assertIn("alpha", out)
        (md.parent / "agents").mkdir()
        (md.parent / "agents/openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n")
        self.assertNotIn("调用策略不一致", self.doctor(ok=False))

    def test_doctor_distinguishes_untrusted_project_from_missing_user_skill(self):
        self.basic_manifest(alpha_targets='["project:~/Projects/demo"]')
        self.cli("install")
        self.fake_tool("grok", """
            import sys, json
            from pathlib import Path
            if "--version" in sys.argv:
                print("grok 1.0")
            else:
                print(json.dumps({"projectTrusted": False, "skills": [
                    {"name":"tiga-skills","source":{"path":str(Path.home()/".agents/skills/tiga-skills/SKILL.md")}}
                ], "private": "不要输出其他字段"}))
        """)
        out = self.doctor()
        self.assertIn("未受信任", out)
        self.assertIn("alpha", out)
        self.assertIn("1/1", out)
        self.assertNotIn("不要输出其他字段", out)
        self.fake_tool("grok", """print('{"projectTrusted":true,"skills":[]}')""")
        self.assertIn("未发现", self.doctor(ok=False))

    def test_doctor_codex_verifies_paths_duplicates_and_disabled(self):
        self.basic_manifest()
        self.cli("install")
        self.fake_tool("codex", """
            import sys, json
            from pathlib import Path
            if "--version" in sys.argv:
                print("codex-cli 1.0")
                sys.exit()
            for line in sys.stdin:
                req = json.loads(line)
                if "id" not in req:
                    continue
                result = {}
                if req["method"] == "skills/list":
                    skills = [{"name": n, "enabled": n != "alpha",
                               "path": str(Path.home()/".agents/skills"/n/"SKILL.md")}
                              for n in ("tiga-skills", "alpha")]
                    skills.append({"name":"tiga-skills","path":"/other/SKILL.md","enabled":True})
                    result = {"data":[{"cwd":cwd,"skills":skills,"errors":[]} for cwd in req["params"]["cwds"]]}
                print(json.dumps({"id":req["id"],"result":result}),flush=True)
        """)
        out = self.doctor(ok=False)
        for value in ("Codex", "重复", "tiga-skills", "停用", "alpha"):
            self.assertIn(value, out)

    # ---------- export ----------

    def test_export_packages_only_portable_files_and_repeats_cleanly(self):
        self.basic_manifest()
        skill = self.repo / "skills/alpha"
        write_skill(skill, "alpha", "参考 [示例](references/example.md)，可派 sub-agent。")
        for rel in ("references/example.md", "RULES.md", "LICENSE", ".private.md",
                    "agents/openai.yaml", "tests/test.md", "references/.hidden.md", "__pycache__/x.pyc"):
            file = skill / rel
            file.parent.mkdir(exist_ok=True)
            file.write_text(f"内容 {rel}\n")
        original = (skill / "SKILL.md").read_bytes()
        self.cli("export", "alpha")
        out = self.repo / ".tiga/exports"
        archive = out / "gemini/alpha.zip"
        before = archive.read_bytes()
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(set(z.namelist()), {"SKILL.md", "RULES.md", "references/example.md", "LICENSE.txt"})
            self.assertEqual(z.read("LICENSE.txt"), (skill / "LICENSE").read_bytes())
            self.assertIn("自行", z.read("SKILL.md").decode())
        text = (out / "grok-bot/alpha.md").read_text()
        for included in ("alpha", "内容 references/example.md", "内容 LICENSE", "内容 RULES.md"):
            self.assertIn(included, text)
        self.assertNotIn("hidden", text)
        self.cli("export", "alpha")
        self.assertEqual(archive.read_bytes(), before)
        self.assertEqual((skill / "SKILL.md").read_bytes(), original)
        self.assertFalse((self.repo / ".tiga/installed.json").exists())
        self.assertFalse((self.home / ".agents").exists())

    def test_export_dependencies_once_and_only_selected_format(self):
        self.basic_manifest()
        write_skill(self.repo / "skills/guide", "guide")
        write_skill(self.repo / "skills/terms", "terms")
        with (self.repo / "skills.toml").open("a") as f:
            f.write('requires = ["guide"]\n'
                    '[skills.guide]\nzh = "指南"\ntargets = ["user"]\nrequires = ["terms"]\n'
                    '[skills.terms]\nzh = "术语"\ntargets = ["user"]\n')
        log = self.cli("export", "alpha", "guide", "--for", "grok-bot")
        out = self.repo / ".tiga/exports"
        self.assertFalse((out / "gemini").exists())
        self.assertEqual([Path(line).stem for line in log.splitlines()], ["terms", "guide", "alpha"])
        self.assertEqual(sorted(p.stem for p in (out / "grok-bot").iterdir()), ["alpha", "guide", "terms"])
        self.assertIn("guide", (out / "grok-bot/alpha.md").read_text())

    def test_export_local_only_and_explicit_desktop_boundary(self):
        self.basic_manifest()
        skill = self.repo / "skills/alpha"
        (skill / "scripts").mkdir()
        (skill / "scripts/task.py").write_text("print(123)")
        self.assertIn("本地", self.cli("export", "alpha", ok=False))
        out = self.repo / ".tiga/exports"
        self.assertFalse(out.exists())
        write_skill(skill, "alpha", "列出意见\n<!-- END DESKTOP -->\n改写本机文件")
        self.assertIn("tiga-skills 需要本地", self.cli("export", "alpha", "tiga-skills", ok=False))
        self.assertFalse(out.exists())
        self.cli("export", "alpha", "--for", "gemini")
        with zipfile.ZipFile(out / "gemini/alpha.zip") as z:
            self.assertEqual(z.namelist(), ["SKILL.md"])
            text = z.read("SKILL.md").decode()
            self.assertIn("列出意见", text)
            self.assertNotIn("改写本机文件", text)
            self.assertNotIn("END DESKTOP", text)
        self.assertFalse((out / "grok-bot").exists())

    def test_export_inline_marker_cannot_enable_local_skill(self):
        self.basic_manifest()
        write_skill(self.repo / "skills/tiga-skills", "tiga-skills", "示例：`<!-- END DESKTOP -->`")
        self.assertIn("需要本地脚本", self.cli("export", "tiga-skills", ok=False))
        self.assertFalse((self.repo / ".tiga/exports").exists())

    def test_export_rejects_missing_names_dependencies_and_cycles(self):
        self.basic_manifest()
        self.cli("export", ok=False)
        self.assertIn("未登记", self.cli("export", "alpha", "../other", ok=False))
        with (self.repo / "skills.toml").open("a") as f:
            f.write('requires = ["absent"]\n')
        self.assertIn("absent", self.cli("export", "alpha", ok=False))
        self.basic_manifest()
        with (self.repo / "skills.toml").open("a") as f:
            f.write('requires = ["alpha"]\n')
        self.assertIn("循环", self.cli("export", "alpha", ok=False))
        self.assertFalse((self.repo / ".tiga/exports").exists())

    def test_export_rejects_links_and_honors_write_lock(self):
        self.basic_manifest()
        root = self.repo / ".tiga"
        root.mkdir()
        with (root / "write.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("正在写入", self.cli("export", "alpha", ok=False))
        link = self.repo / "skills/alpha/ref.md"
        link.symlink_to(self.repo / "README.md")
        self.assertIn("链接", self.cli("export", "alpha", ok=False))
        link.unlink()
        (root / "exports").symlink_to(self.home)
        self.assertIn("链接", self.cli("export", "alpha", ok=False))
        self.assertFalse((self.home / "gemini").exists())

    # ---------- update ----------

    def preview_id(self, preview):
        return re.findall(r"--apply ([a-f0-9]{16})", preview)[-1]

    def preview_and_apply(self, preview=None, ok=True):
        token = self.preview_id(preview or self.cli("update", "beta"))
        return self.cli("update", "beta", "--apply", token, ok=ok)

    def test_update_preview_includes_scripts_and_copied_license(self):
        up = self.make_upstream()
        (up / "skills/beta/helper.py").write_text("print(42)\n")
        git(up, "add", ".")
        git(up, "commit", "-m", "helper")
        self.beta_manifest(up)
        preview = self.cli("update", "beta")
        self.assertIn("+print(42)", preview)
        self.assertIn("+MIT License", preview)
        self.preview_and_apply(preview)
        (up / "LICENSE").write_text("new-license\n")
        git(up, "commit", "-am", "license")
        self.assertIn("+new-license", self.cli("update", "beta"))

    def test_update_requires_matching_preview_even_after_another_preview(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        self.cli("update", "beta", "--apply", ok=False)
        self.assertFalse((self.repo / "skills/beta").exists())
        self.preview_and_apply()
        base = (self.repo / "skills.lock.json").read_bytes()
        self.upstream_commit(up, "第二版")
        old = self.preview_id(self.cli("update", "beta"))
        self.upstream_commit(up, "第三版")
        new = self.preview_id(self.cli("update", "beta"))
        self.assertNotEqual(old, new)
        self.assertIn("重新预览", self.cli("update", "beta", "--apply", old, ok=False))
        self.assertEqual(base, (self.repo / "skills.lock.json").read_bytes())
        self.assertIn("第一版", (self.repo / "skills/beta/SKILL.md").read_text())
        self.cli("update", "beta", "--apply", new)
        self.assertIn("第三版", (self.repo / "skills/beta/SKILL.md").read_text())

    def test_update_vendors_new_upstream_skill(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        preview = self.cli("update", "beta")
        self.assertIn("尚未引入", preview)
        self.assertFalse((self.repo / "skills" / "beta").exists())
        self.preview_and_apply(preview)
        beta = self.repo / "skills" / "beta"
        self.assertIn("第一版", (beta / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual((beta / "LICENSE").read_text(encoding="utf-8"), "MIT License\n")
        lock = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["beta"], self.head(up))
        self.cli("install")
        self.assertIn("全部正常", self.cli("check"))

    def test_update_applies_upstream_change_when_unmodified(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        self.preview_and_apply()
        self.upstream_commit(up, "第二版")
        preview = self.cli("update", "beta")
        self.assertIn("+第二版", preview)
        skill_md = self.repo / "skills" / "beta" / "SKILL.md"
        self.assertIn("第一版", skill_md.read_text(encoding="utf-8"))
        self.preview_and_apply(preview)
        self.assertIn("第二版", skill_md.read_text(encoding="utf-8"))
        lock = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["beta"], self.head(up))
        self.assertIn("已是最新", self.cli("update", "beta"))

    def test_update_refuses_when_locally_modified(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        self.preview_and_apply()
        locked = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))["beta"]
        write_skill(self.repo / "skills" / "beta", "beta", body="本地改过")
        self.upstream_commit(up, "第二版")
        preview = self.cli("update", "beta")
        self.assertIn("本地有修改", preview)
        self.assertIn("本地有修改", self.preview_and_apply(preview, ok=False))
        skill_md = self.repo / "skills" / "beta" / "SKILL.md"
        self.assertIn("本地改过", skill_md.read_text(encoding="utf-8"))
        lock = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["beta"], locked)

    def test_update_refuses_to_overwrite_existing_dir_on_first_vendor(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        beta = self.repo / "skills" / "beta"
        write_skill(beta, "beta", body="本地自写")
        preview = self.cli("update", "beta")
        self.assertIn("本地已有目录且与上游不同", preview)
        self.assertIn("本地已有目录", self.preview_and_apply(preview, ok=False))
        self.assertIn("本地自写", (beta / "SKILL.md").read_text(encoding="utf-8"))
        self.assertFalse((self.repo / "skills.lock.json").exists())

    def test_update_records_lock_when_existing_dir_matches_upstream(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        self.preview_and_apply()
        # 锁定项丢失，但本地副本与上游最新版一致：只补记锁定 commit
        (self.repo / "skills.lock.json").unlink()
        self.preview_and_apply()
        lock = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["beta"], self.head(up))
        self.assertIn("本地未改动", self.cli("update", "beta"))

    def test_update_keeps_lock_in_sync_when_later_skill_fails(self):
        up = self.make_upstream()
        self.beta_manifest(up)
        # 批量预览后，gamma 在本地出现冲突，不能影响前面已引入的 beta
        write_skill(up / "skills/gamma", "gamma")
        git(up, "add", ".")
        git(up, "commit", "-m", "gamma")
        with (self.repo / "skills.toml").open("a", encoding="utf-8") as f:
            f.write(f'\n[skills.gamma]\nzh = "伽马"\ntargets = ["user"]\n'
                    f'upstream = {{ repo = "file://{up}", path = "skills/gamma" }}\n')
        token = self.preview_id(self.cli("update"))
        write_skill(self.repo / "skills/gamma", "gamma", body="冲突")
        self.assertIn("gamma 本地已有目录", self.cli("update", "--apply", token, ok=False))
        self.assertIn("第一版", (self.repo / "skills" / "beta" / "SKILL.md").read_text(encoding="utf-8"))
        lock = json.loads((self.repo / "skills.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["beta"], self.head(up))
        self.assertIn("本地未改动", self.cli("update", "beta"))


if __name__ == "__main__":
    unittest.main()
