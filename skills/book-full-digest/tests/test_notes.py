"""notes.py 端到端测试。

在 Tiga-Skills 仓库根目录运行（测试本身要用 pymupdf 造 PDF 样本）：
  uv run --with pymupdf python -m unittest discover -s skills/book-full-digest/tests -v

每个用例在临时目录里造一本小 epub 或 pdf，必要时再写一份笔记和 plan.md，用子进程调用真实脚本，
检查退出码、输出和产物。

extract 覆盖的失败方式：
1. 目录条目丢失、顺序或层级错误；目录之前的内容（版权页等）丢失
2. 同一文件里用锚点隔开的多章没有切开或切错位置（标题 id 与 <a id> 两种锚点）
3. 相对路径（../）和 URL 编码的 href 解析失败
4. EPUB3 只有 nav、没有 NCX 时读不出目录
5. 表格被压成一段文字；图片没有导出，或正文里没有位置标记；head、style、script 里的文字混进正文
6. 脚注序号残留在正文里（金句逐字校验会因此失败），或脚注正文被丢掉
7. 元数据（书名、作者、出版社）没有写进 toc.md
8. PDF：缺页码标记；有书签时页码范围错误；没有书签时没有提示；图片页清单混入特定工具的指令
9. 扫描版 PDF 没有被识别（退出码 3）
10. 文件不存在或格式不支持时没有明确报错（退出码 2）

check 覆盖的失败方式：
11. 合法笔记被误报
12. frontmatter 缺字段、tags 为空、created 不是日期、source 没有指向这本电子书、H1 与 title 不一致
13. 标题层级越界、固定模块缺失、章节与 plan.md 的清单不一致（缺章、多章、顺序不同）
14. 章内结构不对：缺核心命题、论点被拆成多个列表（编号 10 以后子项缩进不足）、
    金句超过 8 句或缺失、tip 多于一个、表格前没有图注行
15. 文内链接指向不存在的标题；目录表漏掉章节
16. 金句不是原文；空白差异、被剥掉的脚注序号、英文书的译文子项不应误报；PDF 也能逐字比较
17. 原书表格的单元格在正文里找不到时只警告，退出码仍为 0（可能来自图片）；同一术语多次「加粗附英文」也只警告
18. Mermaid 含 HTML 标签，或节点文字没加引号
19. $ 没有转义且不是公式；公式、代码里的和已转义的不报
20. 末尾以外出现折叠 callout、末尾不是折叠的 note、出现不认识的 callout 类型
21. 二、三级标题或末尾折叠框前缺分隔线
22. 笔记、电子书或 plan.md 不存在时退出码 2
"""

import json
import os
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "notes.py"


def run(*args, home=None):
    return subprocess.run(
        ["uv", "run", "--quiet", "--script", str(SCRIPT), *map(str, args)],
        capture_output=True,
        env={**os.environ, "HOME": str(home)} if home else None,
        text=True,
    )


# ---------- 造 epub ----------

CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)

PAGES = {
    "Text/copyright.xhtml": "<p>版权信息：测试出版社 2020 年第 1 版</p>",
    "Text/cover.xhtml": '<div><img src="../Images/cover.png"/></div>',
    "Text/part1.xhtml": "<h1>第一部分　起点</h1><p>这是第一部分的导语，讲述全书的出发点。</p>",
    "Text/ch.xhtml": (
        '<h2 id="c1">第一章　火鸡</h2>'
        '<p>火鸡被喂养了一千天，每一天都让它更加确信人类是友善的。<sup><a href="#n1">[1]</a></sup></p>'
        "<p><b>过去的经验不能告诉你未来会发生什么。</b></p>"
        "<table><tr><td>平均斯坦</td><td>极端斯坦</td></tr><tr><td>温和</td><td>狂野</td></tr></table>"
        '<p><img src="../Images/t1.png"/></p>'
        '<p><a id="c2"></a>第二章　天鹅</p>'
        "<p>一只黑天鹅就足以推翻\n所有白天鹅的结论。</p>"
        '<p id="n1">[1] 这是一个注释。</p>'
    ),
    "Text/post x.xhtml": "<h2>后记　回环</h2><p>第二本书也是黑天鹅。</p>",
}
SPINE = list(PAGES)
TOC = [  # (层级, 标题, 相对 OEBPS 的 href)
    (1, "封面", "Text/cover.xhtml"),
    (1, "第一部分　起点", "Text/part1.xhtml"),
    (2, "第一章　火鸡", "Text/ch.xhtml#c1"),
    (2, "第二章　天鹅", "Text/ch.xhtml#c2"),
    (1, "后记　回环", "Text/post%20x.xhtml"),
]


def tree(toc):
    root, stack = [], [(0, None)]
    stack[0] = (0, root)
    for level, title, href in toc:
        while stack[-1][0] >= level:
            stack.pop()
        node = (title, href, [])
        stack[-1][1].append(node)
        stack.append((level, node[2]))
    return root


def ncx_points(nodes, counter):
    out = ""
    for title, href, children in nodes:
        counter[0] += 1
        out += (
            f'<navPoint id="n{counter[0]}" playOrder="{counter[0]}">'
            f"<navLabel><text>{title}</text></navLabel>"
            f'<content src="../{href}"/>{ncx_points(children, counter)}</navPoint>'
        )
    return out


def nav_ol(nodes):
    items = "".join(
        f'<li><a href="../{href}">{title}</a>{nav_ol(children) if children else ""}</li>'
        for title, href, children in nodes
    )
    return f"<ol>{items}</ol>"


def xhtml(body):
    return (
        '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
        "<head><title>页面标题</title><style>p { color: red; }</style>"
        '<script>var x = "脚本文字";</script></head>'
        f"<body>{body}</body></html>"
    )


def build_epub(path, version=2):
    quote = lambda h: h.replace(" ", "%20")  # noqa: E731
    manifest = [
        f'<item id="p{i}" href="{quote(h)}" media-type="application/xhtml+xml"/>'
        for i, h in enumerate(SPINE)
    ]
    manifest += [
        '<item id="i1" href="Images/t1.png" media-type="image/png"/>',
        '<item id="i2" href="Images/cover.png" media-type="image/png"/>',
    ]
    if version == 2:
        manifest.append('<item id="ncx" href="misc/toc.ncx" media-type="application/x-dtbncx+xml"/>')
        spine_attr = ' toc="ncx"'
    else:
        manifest.append(
            '<item id="nav" href="misc/nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
        )
        spine_attr = ""
    spine = "".join(f'<itemref idref="p{i}"/>' for i in range(len(SPINE)))
    opf = (
        f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="{version}.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>测试书</dc:title><dc:creator>[美]某作者</dc:creator><dc:publisher>测试出版社</dc:publisher>"
        f"</metadata><manifest>{''.join(manifest)}</manifest><spine{spine_attr}>{spine}</spine></package>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        for href, body in PAGES.items():
            z.writestr(f"OEBPS/{href}", xhtml(body))
        z.writestr("OEBPS/Images/t1.png", b"\x89PNG-table")
        z.writestr("OEBPS/Images/cover.png", b"\x89PNG-cover")
        if version == 2:
            z.writestr(
                "OEBPS/misc/toc.ncx",
                '<?xml version="1.0" encoding="UTF-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" '
                f'version="2005-1"><navMap>{ncx_points(tree(TOC), [0])}</navMap></ncx>',
            )
        else:
            z.writestr(
                "OEBPS/misc/nav.xhtml",
                '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
                'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目录</title></head><body>'
                f'<nav epub:type="toc">{nav_ol(tree(TOC))}</nav></body></html>',
            )


# ---------- 造 pdf ----------

PDF_PAGES = [
    "目录\n第一章 火鸡 …… 2\n第二章 天鹅 …… 3\n本书共两章，另附导读与说明文字若干。",
    "第一章 火鸡\n火鸡被喂养了一千天，每一天都让它更加确信人类是友善的。",
    "第二章 天鹅\n一只黑天鹅就足以推翻所有白天鹅的结论。",
]


def build_pdf(path, outline=True, blank=False, image_page=None):
    import pymupdf

    doc = pymupdf.open()
    for text in PDF_PAGES:
        page = doc.new_page()
        if not blank:
            page.insert_text((72, 72), text, fontname="china-s", fontsize=11)
        if page.number + 1 == image_page:
            pixel = pymupdf.Pixmap(pymupdf.csRGB, 1, 1, bytes([255, 0, 0]), False)
            page.insert_image(pymupdf.Rect(72, 140, 96, 164), pixmap=pixel)
    if outline:
        doc.set_toc([[1, "第一章 火鸡", 2], [1, "第二章 天鹅", 3]])
    doc.save(path)


def toc_rows(out):
    """读 toc.md 的目录表，返回每行单元格列表（跳过表头和分隔行）。"""
    rows = []
    for line in (out / "toc.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("|") and not line.startswith("| 序号") and not line.startswith("| ---"):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


# ---------- extract ----------


class ExtractEpubTest(unittest.TestCase):
    version = 2

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.book = self.dir / "测试书 - 某作者.epub"
        build_epub(self.book, self.version)
        self.out = self.dir / "work"
        result = run("extract", self.book, self.out)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.rows = toc_rows(self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def text(self, title):
        for row in self.rows:
            if row[2] == title:
                return (self.out / row[3]).read_text(encoding="utf-8")
        self.fail(f"toc.md 里没有「{title}」：{self.rows}")

    def test_toc_order_and_levels(self):
        self.assertEqual(
            [(r[1], r[2]) for r in self.rows],
            [
                ("0", "（目录之前）"),
                ("1", "封面"),
                ("1", "第一部分 起点"),
                ("2", "第一章 火鸡"),
                ("2", "第二章 天鹅"),
                ("1", "后记 回环"),
            ],
        )

    def test_front_matter_kept(self):
        self.assertIn("测试出版社 2020 年第 1 版", self.text("（目录之前）"))

    def test_fragments_split(self):
        ch1, ch2 = self.text("第一章 火鸡"), self.text("第二章 天鹅")
        self.assertIn("火鸡被喂养了一千天", ch1)
        self.assertIn("过去的经验不能告诉你", ch1)
        self.assertNotIn("黑天鹅就足以推翻", ch1)
        self.assertIn("黑天鹅就足以推翻", ch2)
        self.assertNotIn("火鸡被喂养", ch2)
        self.assertIn("这是第一部分的导语", self.text("第一部分 起点"))

    def test_encoded_href(self):
        self.assertIn("第二本书也是黑天鹅", self.text("后记 回环"))

    def test_table_rows_kept(self):
        self.assertIn("| 平均斯坦 | 极端斯坦 |", self.text("第一章 火鸡"))
        self.assertIn("| 温和 | 狂野 |", self.text("第一章 火鸡"))

    def test_images_exported_and_marked(self):
        self.assertEqual((self.out / "images" / "t1.png").read_bytes(), b"\x89PNG-table")
        self.assertTrue((self.out / "images" / "cover.png").exists())
        self.assertIn("images/t1.png", self.text("第一章 火鸡"))
        row = next(r for r in self.rows if r[2] == "第一章 火鸡")
        self.assertEqual(row[5], "1")

    def test_head_excluded(self):
        for row in self.rows:
            text = (self.out / row[3]).read_text(encoding="utf-8")
            for junk in ("脚本文字", "color", "页面标题"):
                self.assertNotIn(junk, text)

    def test_footnote_marker_removed_body_kept(self):
        self.assertNotRegex(self.text("第一章 火鸡"), r"友善的。\s*\[1\]")
        self.assertIn("这是一个注释", self.text("第二章 天鹅"))

    def test_metadata(self):
        toc = (self.out / "toc.md").read_text(encoding="utf-8")
        for value in ("测试书", "某作者", "测试出版社"):
            self.assertIn(value, toc)


class ExtractEpub3NavTest(ExtractEpubTest):
    version = 3


class ExtractPdfTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "work"

    def tearDown(self):
        self.tmp.cleanup()

    def extract(self, **kwargs):
        book = self.dir / "测试书 - 某作者.pdf"
        build_pdf(book, **kwargs)
        return run("extract", book, self.out)

    def test_pages_and_outline(self):
        result = self.extract()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        pages = (self.out / "pages.txt").read_text(encoding="utf-8")
        for n in (1, 2, 3):
            self.assertIn(f"<!-- page {n} -->", pages)
        self.assertIn("火鸡被喂养了一千天", pages.split("<!-- page 2 -->")[1].split("<!-- page 3 -->")[0])
        self.assertEqual(
            [(r[2], r[3]) for r in toc_rows(self.out)],
            [("第一章 火鸡", "2–3"), ("第二章 天鹅", "3–3")],
        )

    def test_image_pages_list_only_page_numbers(self):
        result = self.extract(image_page=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = (self.out / "toc.md").read_text(encoding="utf-8").splitlines()
        self.assertIn("- 含图片的页：2", lines)

    def test_no_outline(self):
        result = self.extract(outline=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("没有书签", (self.out / "toc.md").read_text(encoding="utf-8"))
        self.assertTrue((self.out / "pages.txt").exists())

    def test_scanned(self):
        result = self.extract(blank=True)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("扫描", result.stdout + result.stderr)


class ExtractErrorTest(unittest.TestCase):
    def test_missing_and_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self.assertEqual(run("extract", tmp / "无.epub", tmp / "out").returncode, 2)
            other = tmp / "书.mobi"
            other.write_bytes(b"x")
            self.assertEqual(run("extract", other, tmp / "out").returncode, 2)


# ---------- check ----------

VALID = """\
---
title: 测试书
author: 某作者
category: 思维与认知
source: "./测试书 - 某作者.epub"
edition: 测试出版社 2020 年第 1 版
tags:
  - 全书提炼
  - 思维与认知
  - 某作者
created: 2026-11-30
status: 已完成
---
# 《测试书》完整观点提炼

## 全书总览

> [!abstract] 全书核心命题
> 经验无法保证未来。

```mermaid
flowchart TD
    Root["测试书主线"] --> P1["第一部分：起点"]
    P1 --> End["后记：回环"]
```

**目录**

| 部分 | 章节 | 关键词 |
| :--- | :--- | :--- |
| [[#第一部分 起点\\|第一部分]] | [[#第 1 章 火鸡\\|第 1 章 火鸡]] | 火鸡问题 |
|  | [[#第 2 章 天鹅\\|第 2 章 天鹅]] | 证伪 |
| 收尾 | [[#后记 回环\\|后记 回环]] | 回环 |

---

## 第一部分 起点

> [!note] 导语
> 这是第一部分的导语。

---

### 第 1 章 火鸡

> [!abstract] 核心命题
> 过去不能预告未来。

1. **一千天的信任**：火鸡越被喂养越安心，公式 $\\sigma$ 与 $2^{40}$ 照常书写，`$x` 和 \\$100 也可以。
   - 例：第一千零一天。
2. **两类随机性**：**平均斯坦**（Mediocristan）与极端斯坦。

**表 1-1 两类随机性**（原书对照）

| 平均斯坦 | 极端斯坦 |
| :--- | :--- |
| 温和 | 狂野 |

> [!tip] 原文速览
> - 温和与狂野。

> [!quote] 原文金句
> - 火鸡被喂养了一千天，每一天都让它更加确信人类是友善的。
> - 过去的经验不能告诉你未来会发生什么。

---

### 第 2 章 天鹅

> [!abstract] 核心命题
> 一个反例足以证伪。

1. **证伪**：一只黑天鹅推翻全部结论。

> [!quote] 原文金句
> - 一只黑天鹅就足以推翻所有白天鹅的结论。

---

## 后记 回环

> [!abstract] 核心命题
> 第二本书同样是黑天鹅。

1. **回环**：成功不可复制。

> [!quote] 原文金句
> - 第二本书也是黑天鹅。

---

## 核心概念速查词典

| 概念名称 | 英文对应 | 核心释义 | 核心出处 |
| :--- | :--- | :--- | :--- |
| 平均斯坦 | Mediocristan | 温和随机 | [[#第 1 章 火鸡\\|第 1 章]] |

---

## 测试行动原则清单

> [!tip] 1. 认知：先分领域
> - **分清领域**：先判断平均斯坦还是极端斯坦。

---

> [!note]- 版本边界与局限性提示
> 1. **版本边界**：基于测试出版社版本。
"""

PLAN = """\
# 计划

## 章节清单

- ## 第一部分 起点
- ### 第 1 章 火鸡
- ### 第 2 章 天鹅
- ## 后记 回环

## 分组

- 01：全部
"""

TEN_POINTS = "\n".join(f"{i}. **论点{i}**：说明。" for i in range(1, 11))


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.book = self.dir / "测试书 - 某作者.epub"
        build_epub(self.book)
        self.note = self.dir / "测试书 - 某作者.md"
        self.plan = self.dir / "plan.md"
        self.plan.write_text(PLAN, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, note, plan=True, book=None):
        self.note.write_text(note, encoding="utf-8")
        args = ["check", self.note, book or self.book]
        if plan:
            args += ["--plan", self.plan]
        return run(*args)

    def assert_problem(self, note, tag, *needles, plan=True):
        """check 报错（退出码 1），且有一行以 [tag] 开头并含有每个 needle。"""
        result = self.check(note, plan=plan)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, f"应当报错：\n{out}")
        lines = [line for line in out.splitlines() if f"[{tag}]" in line]
        self.assertTrue(lines, f"输出里没有 [{tag}]：\n{out}")
        for needle in needles:
            self.assertTrue(any(needle in line for line in lines), f"[{tag}] 行里缺少「{needle}」：\n{out}")

    def replace(self, old, new, count=1):
        self.assertIn(old, VALID)
        return VALID.replace(old, new, count)

    # 11
    def test_valid_passes(self):
        result = self.check(VALID)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("[", result.stdout.replace("[[", ""))

    def test_valid_without_plan(self):
        result = self.check(VALID, plan=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_prepare_library_paths_and_resume(self):
        root = self.dir / "Library/Mobile Documents/com~apple~CloudDocs/iCloud-Books"
        book = root / "分类/作者" / self.book.name
        book.parent.mkdir(parents=True)
        book.write_bytes(self.book.read_bytes())
        args = ("prepare", "book-full-digest", book)
        r = run(*args, home=self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        base = self.dir / "Projects/Tiga/Repos/iCloud-Books.tiga"
        work = base / "book-full-digest" / book.stem
        self.assertEqual(Path(info["work"]), work.resolve())
        self.assertEqual(info["category"], "分类")
        self.assertEqual(Path(info["library"]), root.resolve())
        self.assertFalse((root / ".tiga").exists())
        (work / "plan.md").write_text(PLAN)
        self.assertEqual(run(*args, home=self.dir).returncode, 0)
        book.write_bytes(b"other edition")
        r = run(*args, home=self.dir)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("来源", r.stderr)
        self.assertEqual((work / "plan.md").read_text(), PLAN)

    def test_prepare_unfiled_book(self):
        root = self.dir / "Library/Mobile Documents/com~apple~CloudDocs/iCloud-Books"
        root.mkdir(parents=True)
        book = root / self.book.name
        book.touch()
        r = run("prepare", "core-digest", book, home=self.dir)
        self.assertEqual(r.returncode, 2)
        self.assertIn("归类", r.stderr)
        self.assertFalse((root / ".tiga").exists())

    def test_prepare_same_stem_different_source_and_old_work(self):
        self.note.write_text(VALID)
        r = run("prepare", "core-digest", self.note)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        self.assertIsNone(info["library"])
        self.assertEqual(Path(info["work"]), self.dir.resolve() / ".tiga/core-digest" / self.note.stem)
        self.assertEqual(run("prepare", "core-digest", self.book).returncode, 2)
        old = self.dir / ".tiga/book-full-digest" / self.book.stem
        old.mkdir(parents=True)
        (old / "plan.md").write_text(PLAN)
        self.assertEqual(run("prepare", "book-full-digest", self.book).returncode, 2)
        self.assertEqual((old / "plan.md").read_text(), PLAN)

    def test_record_keeps_only_replayable_outline_and_result(self):
        self.note.write_text(VALID)
        record = self.dir / "记录"
        args = ("check", self.note, self.book, "--plan", self.plan, "--record", record)
        r = run(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({p.name for p in record.iterdir()}, {"chapters.md", "check.json"})
        outline = record / "chapters.md"
        self.assertNotIn("分组", outline.read_text())
        self.assertEqual(json.loads((record / "check.json").read_text())["problems"], 0)
        self.plan.unlink()
        self.assertEqual(run("check", self.note, self.book, "--plan", outline).returncode, 0)
        self.note.write_text(VALID.replace("第 1 章 火鸡", "第 1 章 改名"))
        self.assertEqual(run("check", self.note, self.book, "--plan", outline).returncode, 1)

    def test_failed_check_does_not_publish_record(self):
        record = self.dir / "未通过"
        self.note.write_text(VALID.replace("已完成", "待修改"))
        r = run("check", self.note, self.book, "--plan", self.plan, "--record", record)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(record.exists())
        self.assertEqual(run("check", self.note, self.book, "--record", record).returncode, 2)
        self.assertFalse(record.exists())

    # 12
    def test_frontmatter(self):
        self.assert_problem(self.replace("status: 已完成\n", ""), "属性", "status")
        self.assert_problem(
            self.replace("tags:\n  - 全书提炼\n  - 思维与认知\n  - 某作者\n", "tags: []\n"), "属性", "tags"
        )
        self.assert_problem(self.replace("  - 全书提炼\n", "  - 读书笔记\n"), "属性", "全书提炼")
        self.assert_problem(self.replace("created: 2026-11-30", "created: 2026/11/30"), "属性", "created")
        self.assert_problem(self.replace('source: "./测试书', 'source: "./别的书'), "属性", "source")
        self.assert_problem(self.replace("# 《测试书》", "# 《别的书》"), "标题")

    # 13
    def test_heading_levels_and_modules(self):
        self.assert_problem(self.replace("1. **证伪**", "#### 小节\n\n1. **证伪**"), "标题")
        self.assert_problem(self.replace("## 全书总览", "## 总览"), "标题", "全书总览")
        self.assert_problem(self.replace("## 核心概念速查词典", "## 词典"), "标题")

    def test_plan_mismatch(self):
        self.plan.write_text(PLAN.replace("- ## 后记 回环", "- ### 第 3 章 缺失\n- ## 后记 回环"), encoding="utf-8")
        self.assert_problem(VALID, "章节", "第 3 章 缺失")
        self.plan.write_text(
            PLAN.replace("- ### 第 1 章 火鸡\n- ### 第 2 章 天鹅", "- ### 第 2 章 天鹅\n- ### 第 1 章 火鸡"),
            encoding="utf-8",
        )
        self.assert_problem(VALID, "章节", "顺序")

    # 14
    def test_chapter_structure(self):
        self.assert_problem(
            self.replace("> [!abstract] 核心命题\n> 一个反例足以证伪。\n\n", ""), "结构", "第 2 章 天鹅", "核心命题"
        )
        self.assert_problem(
            self.replace("1. **证伪**：一只黑天鹅推翻全部结论。", TEN_POINTS + "\n   - 例：缩进不足。"),
            "结构",
            "第 2 章 天鹅",
            "缩进",
        )
        nine = "\n".join(["> - 一只黑天鹅就足以推翻所有白天鹅的结论。"] * 9)
        self.assert_problem(
            self.replace("> - 一只黑天鹅就足以推翻所有白天鹅的结论。", nine), "结构", "第 2 章 天鹅", "8"
        )
        self.assert_problem(
            self.replace("> [!quote] 原文金句\n> - 第二本书也是黑天鹅。\n\n", ""), "结构", "后记 回环", "金句"
        )
        self.assert_problem(
            self.replace("> [!tip] 原文速览\n> - 温和与狂野。\n", "> [!tip] 原文速览\n> - 温和与狂野。\n\n> [!tip] 再来\n> - 多余。\n"),
            "结构",
            "第 1 章 火鸡",
            "tip",
        )
        self.assert_problem(self.replace("**表 1-1 两类随机性**（原书对照）\n\n", ""), "结构", "图注")

    def test_ten_points_with_proper_indent_pass(self):
        note = self.replace("1. **证伪**：一只黑天鹅推翻全部结论。", TEN_POINTS + "\n    - 例：缩进足够。")
        result = self.check(note)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    # 15
    def test_links(self):
        self.assert_problem(self.replace("[[#第 1 章 火鸡\\|第 1 章]]", "[[#第 9 章 不存在\\|第 9 章]]"), "链接", "第 9 章 不存在")
        self.assert_problem(
            self.replace("|  | [[#第 2 章 天鹅\\|第 2 章 天鹅]] | 证伪 |\n", ""), "链接", "目录", "第 2 章 天鹅"
        )

    # 16
    def test_quotes_verbatim(self):
        self.assert_problem(
            self.replace("> - 第二本书也是黑天鹅。", "> - 第二本书也是白天鹅。"), "金句", "第二本书也是白天鹅"
        )

    def test_quote_whitespace_and_translation_tolerated(self):
        note = self.replace("> - 火鸡被喂养了一千天，每一天", "> - 火鸡被喂养了 一千天，每一天")
        note = note.replace(
            "> - 一只黑天鹅就足以推翻所有白天鹅的结论。",
            "> - 一只黑天鹅就足以推翻所有白天鹅的结论。\n>   - 译：A single black swan is enough.",
        )
        result = self.check(note)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_quotes_against_pdf(self):
        pdf = self.dir / "测试书 - 某作者.pdf"
        build_pdf(pdf)
        note = self.replace('source: "./测试书 - 某作者.epub"', 'source: "./测试书 - 某作者.pdf"')
        result = self.check(note, book=pdf)
        out = result.stdout + result.stderr
        quote_lines = [line for line in out.splitlines() if "[金句]" in line]
        self.assertTrue(any("过去的经验" in line for line in quote_lines), out)
        self.assertFalse(any("火鸡被喂养" in line or "一只黑天鹅" in line for line in quote_lines), out)

    # 17
    def test_table_from_image_only_warns(self):
        result = self.check(self.replace("| 温和 | 狂野 |", "| 温柔 | 狂暴 |"))
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(any("[表格]" in line and "表 1-1" in line for line in out.splitlines()), out)

    def test_repeated_bold_term_only_warns(self):
        result = self.check(self.replace("1. **证伪**：", "1. **证伪**：再说**平均斯坦**（Mediocristan），"))
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue(any("[加粗]" in line and "平均斯坦" in line for line in out.splitlines()), out)

    # 18
    def test_mermaid(self):
        self.assert_problem(self.replace('Root["测试书主线"]', 'Root["测试书<br>主线"]'), "Mermaid", "HTML")
        self.assert_problem(self.replace('P1["第一部分：起点"]', "P1[第一部分起点]"), "Mermaid", "引号")

    # 19
    def test_dollar(self):
        self.assert_problem(self.replace("1. **证伪**：", "1. **证伪**：花了 $100 买下，"), "$")
        self.assert_problem(self.replace("1. **证伪**：", "1. **证伪**：从 $100 涨到 $200，"), "$")

    # 20
    def test_callouts(self):
        self.assert_problem(self.replace("> [!tip] 原文速览", "> [!tip]- 原文速览"), "callout", "折叠")
        self.assert_problem(self.replace("> [!note]- 版本边界", "> [!note] 版本边界"), "callout", "版本边界")
        self.assert_problem(self.replace("> [!tip] 原文速览", "> [!warning] 原文速览"), "callout", "warning")

    # 21
    def test_separators(self):
        self.assert_problem(self.replace("---\n\n### 第 2 章 天鹅", "### 第 2 章 天鹅"), "分隔线", "第 2 章 天鹅")
        self.assert_problem(self.replace("---\n\n> [!note]- 版本边界", "> [!note]- 版本边界"), "分隔线")

    # 22
    def test_missing_files(self):
        self.note.write_text(VALID, encoding="utf-8")
        self.assertEqual(run("check", self.dir / "无.md", self.book).returncode, 2)
        self.assertEqual(run("check", self.note, self.dir / "无.epub").returncode, 2)
        self.assertEqual(run("check", self.note, self.book, "--plan", self.dir / "无.md").returncode, 2)


if __name__ == "__main__":
    unittest.main()
