"""digest.py 端到端测试。

在 Tiga-Skills 仓库根目录运行：
  uv run --with pymupdf python -m unittest discover -s skills/core-digest/tests -v

每个用例在临时目录里造一份 Markdown 源文件（或借 book-full-digest 测试里的 build_epub 造一本小 epub），
写一份核心观点成品，用子进程调用真实脚本，检查退出码和输出。

check 覆盖的失败方式：
1. 合法成品被误报（Markdown 源文件、epub 源文件）
2. frontmatter 缺字段、tags 不含「核心观点」、created 不是日期、source 没有指向源文件、status 不对
3. 一级标题与 title 不一致
4. 观点少于 5 个或多于 12 个；编号不从 1 连续；出现三级及以下标题
5. 开头缺少一句话总结；观点目录漏掉观点、顺序不对或链接到不存在的标题
6. 观点内结构不对：缺核心命题、缺展开段落、缺示例、示例多于 2 个、示例不以「例：」开头或没有出处、
   金句框不止一句或不在最后、出现不该有的块
7. 金句不是原文；Markdown 原文里的强调标记、换行与空白差异，以及英文金句的译文子项不应误报
8. 文内链接指向不存在的标题；文件链接指向同目录下不存在的笔记（存在时通过）
9. 末尾不是折叠的版本边界框；标题或末尾折叠框前缺分隔线
10. $ 没有转义且不是公式；不认识的 callout 类型；末尾以外出现折叠 callout
11. 字数超过 5000 只警告，退出码仍为 0
12. 成品或源文件不存在、源文件格式不支持时退出码 2
"""

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "digest.py"
FULL_TESTS = HERE.parents[1] / "book-full-digest" / "tests" / "test_notes.py"


def build_epub(path):
    spec = importlib.util.spec_from_file_location("full_digest_tests", FULL_TESTS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build_epub(path)


def run(*args):
    return subprocess.run(
        ["uv", "run", "--quiet", "--script", str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
    )


SOURCE = """\
---
title: 习惯的力量
---
# 习惯的力量

## 一、提示

习惯始于一个**提示**，
它让大脑进入自动模式。早上闻到咖啡香，就会想起要喝一杯。

## 二、惯常行为

惯常行为是回路的主体，可以是身体动作，也可以是思维和情绪。

## 三、奖赏

奖赏让大脑记住这个回路是否值得。没有奖赏的行为很难坚持下去。

## 四、渴求

渴求才是驱动习惯的真正动力。

## 五、改变

改变习惯的黄金法则：保留提示和奖赏，只替换惯常行为。

> Habits never really disappear.
"""

POINTS = [
    ("提示启动习惯", "提示让大脑进入自动模式。", "闻到咖啡香就想喝一杯（一、提示）。", "它让大脑进入自动模式。"),
    ("惯常行为是主体", "惯常行为可以是动作、思维或情绪。", "早起跑步是动作型惯常行为（二、惯常行为）", "惯常行为是回路的主体"),
    ("奖赏决定去留", "奖赏让大脑判断回路是否值得。", "没有奖赏的行为很难坚持（三、奖赏）。", None),
    ("渴求是动力", "渴求驱动习惯。", "对咖啡的期待先于咖啡本身（四、渴求）。", "渴求才是驱动习惯的真正动力。"),
    ("替换中间环节", "改变习惯只换惯常行为。", "保留提示与奖赏（五、改变）。", "Habits never really disappear."),
]


def point(n, title, claim, example, quote):
    text = f"""\
---

## {n}. {title}

> [!abstract] 核心命题
> {claim}

这是对「{title}」的展开说明，第一句。第二句补充条件。

- 例：{example}
"""
    if quote:
        text += f"\n> [!quote] 原文\n> - {quote}\n"
        if quote.startswith("Habits"):
            text += ">   - 译：习惯从未真正消失。\n"
    return text


def build_note(points=POINTS):
    toc = "\n".join(f"{i}. [[#{i}. {p[0]}|{p[0]}]]" for i, p in enumerate(points, 1))
    body = "\n".join(point(i, *p) for i, p in enumerate(points, 1))
    return f"""\
---
title: 习惯的力量
author: 某作者
source: "./习惯的力量.md"
tags:
  - 核心观点
  - 习惯
  - 某作者
created: 2026-12-10
status: 已完成
---
# 《习惯的力量》核心观点

> [!abstract] 一句话总结
> 习惯由提示、惯常行为和奖赏构成回路，公式 $\\sigma$ 照常书写，\\$100 也可以。

**观点目录**

{toc}

{body}
---

> [!note]- 版本边界与局限性提示
> 1. **版本边界**：依据全文。
"""


VALID = build_note()


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.source = self.dir / "习惯的力量.md"
        self.source.write_text(SOURCE, encoding="utf-8")
        self.note = self.dir / "习惯的力量（核心观点）.md"

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, note, source=None):
        self.note.write_text(note, encoding="utf-8")
        return run("check", self.note, source or self.source)

    def assert_ok(self, note, source=None):
        result = self.check(note, source)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        return out

    def assert_problem(self, note, tag, *needles):
        """check 报错（退出码 1），且有一行含 [tag] 并含有每个 needle。"""
        result = self.check(note)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, f"应当报错：\n{out}")
        lines = [line for line in out.splitlines() if f"[{tag}]" in line]
        self.assertTrue(lines, f"输出里没有 [{tag}]：\n{out}")
        for needle in needles:
            self.assertTrue(any(needle in line for line in lines), f"[{tag}] 行里缺少「{needle}」：\n{out}")

    def replace(self, old, new, count=1):
        self.assertIn(old, VALID)
        return VALID.replace(old, new, count)

    # 1
    def test_valid_passes(self):
        out = self.assert_ok(VALID)
        self.assertNotIn("[", out.replace("[[", ""))
        self.assertIn("观点 5 个", out)

    def test_valid_epub_source(self):
        book = self.dir / "测试书 - 某作者.epub"
        build_epub(book)
        note = (
            VALID.replace('source: "./习惯的力量.md"', 'source: "./测试书 - 某作者.epub"')
            .replace("它让大脑进入自动模式。", "火鸡被喂养了一千天，每一天都让它更加确信人类是友善的。")
            .replace("> - 惯常行为是回路的主体", "> - 一只黑天鹅就足以推翻所有白天鹅的结论。")
            .replace("渴求才是驱动习惯的真正动力。", "过去的经验不能告诉你未来会发生什么。")
            .replace("> - Habits never really disappear.\n>   - 译：习惯从未真正消失。\n", "> - 第二本书也是黑天鹅。\n")
        )
        self.assert_ok(note, book)
        self.assert_problem_with(note.replace("第二本书也是黑天鹅", "第三本书也是黑天鹅"), book, "金句", "第三本书")

    def assert_problem_with(self, note, source, tag, needle):
        result = self.check(note, source)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, out)
        self.assertTrue(any(f"[{tag}]" in line and needle in line for line in out.splitlines()), out)

    # 2
    def test_frontmatter(self):
        self.assert_problem(self.replace("status: 已完成\n", ""), "属性", "status")
        self.assert_problem(self.replace("author: 某作者\n", "author: \n"), "属性", "author")
        self.assert_problem(self.replace("  - 核心观点\n", ""), "属性", "核心观点")
        self.assert_problem(self.replace("created: 2026-12-10", "created: 昨天"), "属性", "created")
        self.assert_problem(self.replace('"./习惯的力量.md"', '"./别的书.md"'), "属性", "source")
        self.assert_problem(self.replace("status: 已完成", "status: 草稿"), "属性", "status")
        self.assert_problem("# 没有属性\n", "属性", "frontmatter")

    def test_category_optional_but_not_empty(self):
        self.assert_ok(self.replace("author: 某作者\n", "author: 某作者\ncategory: 心理与成长\n"))
        self.assert_problem(self.replace("author: 某作者\n", "author: 某作者\ncategory: \n"), "属性", "category")

    # 3
    def test_h1(self):
        self.assert_problem(self.replace("# 《习惯的力量》核心观点", "# 习惯的力量"), "标题", "《习惯的力量》核心观点")

    # 4
    def test_point_count(self):
        self.assert_problem(build_note(POINTS[:4]), "结构", "5–12")
        many = POINTS + [(f"观点{i}", "命题。", f"示例（出处 {i}）", None) for i in range(6, 14)]
        self.assert_problem(build_note(many), "结构", "5–12")
        twelve = POINTS + [(f"观点{i}", "命题。", f"示例（出处 {i}）", None) for i in range(6, 13)]
        self.assert_ok(build_note(twelve))

    def test_numbering_and_levels(self):
        note = self.replace("## 3. 奖赏决定去留", "## 4. 奖赏决定去留").replace(
            "[[#3. 奖赏决定去留|", "[[#4. 奖赏决定去留|"
        )
        self.assert_problem(note, "标题", "编号")
        self.assert_problem(self.replace("这是对「渴求是动力」", "### 小标题\n\n这是对「渴求是动力」"), "标题", "小标题")

    # 5
    def test_summary_and_toc(self):
        self.assert_problem(self.replace("> [!abstract] 一句话总结", "> [!note] 一句话总结"), "结构", "一句话总结")
        self.assert_problem(self.replace("4. [[#4. 渴求是动力|渴求是动力]]\n", ""), "链接", "渴求是动力")
        swapped = self.replace("1. [[#1. 提示启动习惯|提示启动习惯]]\n2. [[#2. 惯常行为是主体|惯常行为是主体]]",
                               "1. [[#2. 惯常行为是主体|惯常行为是主体]]\n2. [[#1. 提示启动习惯|提示启动习惯]]")
        self.assert_problem(swapped, "链接", "顺序")
        self.assert_problem(self.replace("[[#5. 替换中间环节|", "[[#5. 替换环节|"), "链接", "替换环节")
        self.assert_problem(self.replace("**观点目录**\n\n", ""), "结构", "观点目录")

    # 6
    def test_point_structure(self):
        self.assert_problem(
            self.replace("> [!abstract] 核心命题\n> 渴求驱动习惯。\n\n", ""), "结构", "渴求是动力", "核心命题"
        )
        self.assert_problem(
            self.replace("这是对「渴求是动力」的展开说明，第一句。第二句补充条件。\n\n", ""), "结构", "渴求是动力", "展开"
        )
        self.assert_problem(self.replace("- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n", ""), "结构", "渴求是动力", "示例")
        three = "- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n- 例：甲（四、渴求）\n- 例：乙（四、渴求）\n"
        self.assert_problem(self.replace("- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n", three), "结构", "1–2")
        self.assert_problem(self.replace("- 例：对咖啡", "- 对咖啡"), "结构", "例：")
        self.assert_problem(self.replace("对咖啡的期待先于咖啡本身（四、渴求）。", "对咖啡的期待先于咖啡本身。"), "结构", "出处")
        self.assert_problem(
            self.replace("> - 渴求才是驱动习惯的真正动力。\n", "> - 渴求才是驱动习惯的真正动力。\n> - 惯常行为是回路的主体\n"),
            "结构", "一句",
        )
        moved = self.replace(
            "- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n\n> [!quote] 原文\n> - 渴求才是驱动习惯的真正动力。\n",
            "> [!quote] 原文\n> - 渴求才是驱动习惯的真正动力。\n\n- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n",
        )
        self.assert_problem(moved, "结构", "最后")
        table = "| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |\n\n"
        self.assert_problem(self.replace("- 例：对咖啡", table + "- 例：对咖啡"), "结构", "table")

    def test_two_examples_pass(self):
        two = "- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n- 例：乙（四、渴求）\n"
        self.assert_ok(self.replace("- 例：对咖啡的期待先于咖啡本身（四、渴求）。\n", two))

    # 7
    def test_quotes_verbatim(self):
        self.assert_problem(self.replace("> - 渴求才是驱动习惯的真正动力。", "> - 渴求是驱动习惯的真正动力。"), "金句", "渴求是")

    def test_quote_markup_and_linebreak_tolerated(self):
        # 原文是「习惯始于一个**提示**，\n它让大脑进入自动模式。」
        self.assert_ok(self.replace("> - 它让大脑进入自动模式。", "> - 习惯始于一个提示，它让大脑进入自动模式。"))

    def test_linked_rechecks_quotes_after_source_rewrite(self):
        self.note.write_text(VALID)
        args = ("check-linked", self.source)
        r = run(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("金句", r.stdout)
        self.source.write_text(SOURCE.replace("自动模式", "另一个版本"))
        r = run(*args)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("[金句]", r.stdout)
        self.assertEqual(self.note.read_text(), VALID)

    def test_linked_skips_absent_or_independent_core(self):
        args = ("check-linked", self.source)
        self.assertEqual(run(*args).returncode, 0)
        self.assertFalse(self.note.exists())
        for ext in ("epub", "pdf"):
            with self.subTest(ext=ext):
                self.note.write_text(VALID.replace("习惯的力量.md", f"习惯的力量.{ext}"))
                r = run(*args)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("跳过", r.stdout)

    def test_linked_rejects_missing_or_wrong_source(self):
        for note in ("# 无属性", VALID.replace("习惯的力量.md", "另一篇.md")):
            self.note.write_text(note)
            r = run("check-linked", self.source)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("[属性]", r.stdout)

    # 8
    def test_links(self):
        self.assert_problem(self.replace("依据全文。", "依据全文，见 [[#不存在的标题]]。"), "链接", "不存在的标题")
        with_file = self.replace("依据全文。", "依据全文，全书提炼见 [[习惯的力量 - 某作者]]。")
        self.assert_problem(with_file, "链接", "习惯的力量 - 某作者")
        (self.dir / "习惯的力量 - 某作者.md").write_text("# 全书提炼\n", encoding="utf-8")
        self.assert_ok(with_file)

    # 9
    def test_final_callout_and_separators(self):
        self.assert_problem(self.replace("> [!note]- 版本边界与局限性提示", "> [!note] 版本边界与局限性提示"), "callout", "版本边界")
        self.assert_problem(self.replace("> [!note]- 版本边界与局限性提示\n> 1. **版本边界**：依据全文。\n", ""), "callout", "版本边界")
        self.assert_problem(self.replace("---\n\n## 3. 奖赏决定去留", "## 3. 奖赏决定去留"), "分隔线", "奖赏决定去留")
        self.assert_problem(self.replace("---\n\n> [!note]- 版本边界", "> [!note]- 版本边界"), "分隔线", "折叠框")

    # 10
    def test_dollar_and_callouts(self):
        self.assert_problem(self.replace("\\$100", "$100"), "$", "\\$")
        self.assert_problem(self.replace("> [!quote] 原文\n> - 渴求", "> [!warning] 原文\n> - 渴求"), "callout", "warning")
        self.assert_problem(self.replace("> [!abstract] 一句话总结", "> [!abstract]- 一句话总结"), "callout", "折叠")

    # 11
    def test_length_only_warns(self):
        long = "很长" * 2600
        out = self.assert_ok(self.replace("第二句补充条件。", "第二句补充条件。" + long))
        self.assertIn("[字数]", out)
        self.assertIn("5000", out)

    # 12
    def test_missing_files(self):
        self.note.write_text(VALID, encoding="utf-8")
        self.assertEqual(run("check", self.dir / "无.md", self.source).returncode, 2)
        self.assertEqual(run("check", self.note, self.dir / "无.md").returncode, 2)
        other = self.dir / "习惯的力量.txt"
        other.write_text("x", encoding="utf-8")
        self.assertEqual(run("check", self.note, other).returncode, 2)


if __name__ == "__main__":
    unittest.main()
