# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pymupdf>=1.24",
#   "markdown-it-py>=3",
#   "pyyaml>=6",
# ]
# ///
"""全书提炼的原文抽取与成品校验。

  uv run notes.py prepare {book-full-digest,core-digest} <源文件>
  uv run notes.py extract <电子书> <输出目录>
  uv run notes.py check <全书提炼.md> <电子书> [--plan <计划> [--record <存档目录>]]

prepare：只针对指定的源文件定位工作区，输出 JSON。首次记录来源绝对路径和 SHA-256，
续跑时核对两者。旧工作区缺少来源记录、来源变化或书库根目录下的文件未归类时保留现场，退出 2。

extract：把 epub 或文本型 pdf 抽成纯文本，写进输出目录：
  toc.md       元数据和目录表（序号、层级、标题、文件或页码、字数、图片数）
  text/NNN.txt epub 每个目录条目一份，000 是目录第一项之前的内容（版权页等）；
               标题写成 #，表格行写成 | a | b |，图片写成 [图片：images/x.png]，脚注序号已剥掉
  images/      epub 内嵌图片
  pages.txt    pdf 全文，每页前有 <!-- page N --> 标记；有书签时 toc.md 列出各条目的页码范围
  退出码：0 成功；2 文件不存在、格式不支持或无法读取；3 PDF 几乎没有文字层（扫描版）

check：按 SKILL 的格式规范校验笔记，每个问题一行，以 [类别] 开头并带行号：
  属性 标题 章节 结构 链接 金句 Mermaid $ callout 分隔线
  两类警告不影响退出码：[表格] 原书表格的单元格在电子书正文里找不到（可能是译表、重排或图片），请人工核对；
  [加粗] 同一术语多次写成「**术语**（English）」，只保留第一次。
  给了 --plan 时，正文的二、三级标题必须与 plan.md「## 章节清单」里的 `- ## 标题` / `- ### 标题` 逐项一致。
  同时给 --record 时，仅在校验通过后保留 chapters.md 和 check.json，前者可再次传给 --plan。
  退出码：0 没有问题（可能有警告）；1 有问题；2 文件不存在或无法读取。
"""

import argparse
import datetime
import hashlib
import json
import posixpath
import re
import shutil
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote


class Fail(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def nonspace(text):
    return len(re.sub(r"\s", "", text))


def squash(text):
    """去掉全部空白并做 NFC 规范化，用于逐字比较。"""
    return re.sub(r"\s", "", unicodedata.normalize("NFC", text))


def oneline(text):
    return re.sub(r"\s+", " ", text).strip()


# ---------- EPUB ----------

BLOCK_TAGS = {
    "p", "div", "section", "article", "blockquote", "ul", "ol", "dl", "dd", "dt", "pre",
    "figure", "figcaption", "header", "footer", "aside", "nav", "table", "tbody", "thead",
    "body", "hr", "center", "main",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SKIP_TAGS = {"head", "script", "style", "title"}
NOTE_REF = re.compile(r"[\[\(（【〔［]?\s*(\d{1,3}|[①-⑳㉑-㉟]|[*＊†‡]+|注\s*\d*)\s*[\]\)）】〕］]?")


class Page(HTMLParser):
    """把一个 XHTML 文件解析成块序列：(类型, 内容)。

    类型：p、li、h1–h6（内容为文字）；tr（内容为单元格列表）；img（内容为 zip 内路径）；
    anchor（内容为 id，只记录目录用到的锚点）。
    """

    def __init__(self, path, anchors):
        super().__init__(convert_charrefs=True)
        self.path, self.anchors = path, anchors
        self.blocks, self.buf, self.kind = [], [], "p"
        self.skip = 0
        self.inline = []  # [(标签, 文字片段)]：sup 和带 href 的 a，结束时判断是不是脚注序号
        self.row = self.cell = None

    def resolve(self, href):
        return posixpath.normpath(posixpath.join(posixpath.dirname(self.path), unquote(href.split("#")[0])))

    def target(self):
        if self.inline:
            return self.inline[-1][1]
        if self.cell is not None:
            return self.cell
        return self.buf

    def drain_inline(self):
        while self.inline:
            _, parts = self.inline.pop()
            self.target().extend(parts)

    def flush(self):
        self.drain_inline()
        if self.row is not None and self.cell is not None:
            return
        text = oneline("".join(self.buf))
        self.buf = []
        if text:
            self.blocks.append((self.kind, text))

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return
        a = dict(attrs)
        anchor = a.get("id") or (a.get("name") if tag == "a" else None)
        if anchor and anchor in self.anchors:
            self.flush()
            self.blocks.append(("anchor", anchor))
        if tag in HEADINGS:
            self.flush()
            self.kind = tag
        elif tag == "li":
            self.flush()
            self.kind = "li"
        elif tag == "tr":
            self.flush()
            self.row = []
        elif tag in ("td", "th"):
            self.drain_inline()
            self.cell = []
        elif tag == "br":
            self.target().append("\n" if self.cell is None else " ")
            if self.cell is None and not self.inline:
                self.flush()
        elif tag in ("img", "image"):
            src = a.get("src") or a.get("xlink:href") or a.get("href")
            if src and not src.startswith("data:"):
                self.flush()
                self.blocks.append(("img", self.resolve(src)))
        elif tag == "sup" or (tag == "a" and "href" in a) or (tag == "a" and "noteref" in a.get("epub:type", "")):
            self.inline.append((tag, []))
        elif tag in BLOCK_TAGS:
            self.flush()
            self.kind = "p"

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("sup", "a"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("sup", "a") and self.inline and self.inline[-1][0] == tag:
            _, parts = self.inline.pop()
            text = "".join(parts)
            if not (text.strip() and NOTE_REF.fullmatch(text.strip())):
                self.target().append(text)
        elif tag in ("td", "th"):
            self.drain_inline()
            if self.row is not None and self.cell is not None:
                self.row.append(oneline("".join(self.cell)))
            self.cell = None
        elif tag == "tr":
            if self.row is not None and any(self.row):
                self.blocks.append(("tr", self.row))
            self.row = self.cell = None
        elif tag in HEADINGS or tag == "li" or tag in BLOCK_TAGS:
            self.flush()
            self.kind = "p"

    def handle_data(self, data):
        if not self.skip:
            self.target().append(data)

    def close(self):
        super().close()
        self.flush()


def attrs_of(element):
    return {k.split("}")[-1]: v for k, v in element.attrib.items()}


class Epub:
    def __init__(self, path):
        try:
            self.zip = zipfile.ZipFile(path)
            container = ET.fromstring(self.zip.read("META-INF/container.xml"))
            self.opf_path = attrs_of(container.find(".//{*}rootfile"))["full-path"]
            opf = ET.fromstring(self.zip.read(self.opf_path))
        except (zipfile.BadZipFile, KeyError, ET.ParseError, TypeError) as e:
            raise Fail(f"无法读取 EPUB：{e}")
        base = posixpath.dirname(self.opf_path)
        self.items = {}
        for item in opf.iterfind(".//{*}manifest/{*}item"):
            a = attrs_of(item)
            href = posixpath.normpath(posixpath.join(base, unquote(a.get("href", ""))))
            self.items[a.get("id")] = (href, a.get("media-type", ""), a.get("properties", ""))
        spine = opf.find(".//{*}spine")
        if spine is None:
            raise Fail("EPUB 的 OPF 里没有 spine")
        self.spine = [self.items[attrs_of(r)["idref"]][0] for r in spine.iterfind("{*}itemref") if attrs_of(r).get("idref") in self.items]
        self.ncx_id = attrs_of(spine).get("toc")
        self.meta = {}
        for key in ("title", "creator", "publisher", "date", "language"):
            values = [oneline(e.text or "") for e in opf.iterfind(f".//{{*}}metadata/{{*}}{key}")]
            values = [v for v in values if v]
            if values:
                self.meta[key] = "、".join(values)

    def read(self, name):
        try:
            return self.zip.read(name).decode("utf-8", "replace")
        except KeyError:
            return None

    def toc(self):
        """返回目录条目 [(层级, 标题, 文件, 锚点或 None)]；优先 NCX，没有时用 EPUB3 nav。"""
        ncx = None
        if self.ncx_id in self.items:
            ncx = self.items[self.ncx_id][0]
        else:
            ncx = next((h for h, t, _ in self.items.values() if t == "application/x-dtbncx+xml"), None)
        if ncx and self.read(ncx):
            entries = []
            try:
                root = ET.fromstring(self.read(ncx).encode("utf-8"))
            except ET.ParseError as e:
                raise Fail(f"NCX 目录无法解析：{e}")

            def walk(parent, level):
                for point in parent.iterfind("{*}navPoint"):
                    label = point.find("{*}navLabel/{*}text")
                    content = point.find("{*}content")
                    if content is not None:
                        entries.append((level, oneline(label.text or "") if label is not None else "", ncx, attrs_of(content).get("src", "")))
                    walk(point, level + 1)

            nav_map = root.find("{*}navMap")
            if nav_map is not None:
                walk(nav_map, 1)
            if entries:
                return [self.split(e) for e in entries]
        nav = next((h for h, _, p in self.items.values() if "nav" in p.split()), None)
        if nav and self.read(nav):
            parser = Nav()
            parser.feed(self.read(nav))
            return [self.split((level, title, nav, href)) for level, title, href in parser.entries]
        raise Fail("EPUB 里没有目录（NCX 或 nav）")

    @staticmethod
    def split(entry):
        level, title, base, href = entry
        path, _, frag = href.partition("#")
        path = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(path)))
        return level, title, path, unquote(frag) or None


class Nav(HTMLParser):
    """EPUB3 nav 文档：优先 epub:type="toc" 的 nav，没有时用第一个 nav。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.navs = []  # [(是否为 toc, [(层级, 标题, href)])]
        self.current, self.depth, self.href, self.text = None, 0, None, []

    @property
    def entries(self):
        chosen = next((e for is_toc, e in self.navs if is_toc), None)
        return chosen if chosen is not None else (self.navs[0][1] if self.navs else [])

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav" and self.current is None:
            self.current = []
            self.navs.append(("toc" in a.get("epub:type", "").split() or a.get("role") == "doc-toc", self.current))
            self.depth = 0
        elif self.current is not None and tag == "ol":
            self.depth += 1
        elif self.current is not None and tag == "a" and "href" in a:
            self.href, self.text = a["href"], []

    def handle_endtag(self, tag):
        if tag == "nav":
            self.current = None
        elif self.current is not None and tag == "ol":
            self.depth -= 1
        elif self.current is not None and tag == "a" and self.href is not None:
            self.current.append((self.depth, oneline("".join(self.text)), self.href))
            self.href = None

    def handle_data(self, data):
        if self.href is not None:
            self.text.append(data)


def parse_epub(path):
    """返回 (Epub, 目录条目, 每个条目的块列表（下标 0 是目录之前）, 全书块列表, 备注)。"""
    book = Epub(path)
    entries = book.toc()
    anchors = {}
    for _, _, doc, frag in entries:
        if frag:
            anchors.setdefault(doc, set()).add(frag)
    pages = {}
    for doc in book.spine:
        html = book.read(doc)
        if html is None:
            continue
        parser = Page(doc, anchors.get(doc, set()))
        parser.feed(html)
        parser.close()
        pages[doc] = parser.blocks
    notes = {}
    starts, at_anchor = {}, {}
    for i, (_, _, doc, frag) in enumerate(entries, 1):
        if doc not in pages:
            notes[i] = "不在 spine 中，内容为空"
            continue
        found = frag and any(k == "anchor" and v == frag for k, v in pages[doc])
        if frag and not found:
            notes[i] = "锚点未找到，按文件开头切分"
        if found:
            at_anchor.setdefault((doc, frag), []).append(i)
        else:
            starts.setdefault(doc, []).append(i)
    buckets = [[] for _ in range(len(entries) + 1)]
    current, everything = 0, []
    for doc in book.spine:
        if doc not in pages:
            continue
        for i in starts.get(doc, []):
            current = i
        for kind, value in pages[doc]:
            if kind == "anchor":
                for i in at_anchor.get((doc, value), []):
                    current = i
                continue
            buckets[current].append((kind, value))
            everything.append((kind, value))
    return book, entries, buckets, everything, notes


def plain(blocks):
    parts = []
    for kind, value in blocks:
        if kind == "tr":
            parts.append(" ".join(value))
        elif kind != "img":
            parts.append(value)
    return "\n".join(parts)


def render(blocks, image_names):
    out, prev = [], None
    for kind, value in blocks:
        if kind == "tr":
            line = "| " + " | ".join(c.replace("|", "\\|") for c in value) + " |"
        elif kind == "img":
            line = f"[图片：images/{image_names[value]}]"
        elif kind in HEADINGS:
            line = "#" * int(kind[1]) + " " + value
        elif kind == "li":
            line = "- " + value
        else:
            line = value
        out.append(("\n" if prev == "tr" and kind == "tr" else "\n\n") + line if out else line)
        prev = kind
    return "".join(out) + ("\n" if out else "")


def extract_epub(path, out):
    book, entries, buckets, everything, notes = parse_epub(path)
    (out / "text").mkdir(parents=True, exist_ok=True)
    images = out / "images"
    names, used = {}, set()
    for kind, value in everything:
        if kind == "img" and value not in names:
            try:
                data = book.zip.read(value)
            except KeyError:
                continue
            name = posixpath.basename(value)
            n = 1
            while name in used:
                n += 1
                name = f"{n}-{posixpath.basename(value)}"
            used.add(name)
            names[value] = name
            images.mkdir(exist_ok=True)
            (images / name).write_bytes(data)
    width = max(3, len(str(len(entries))))
    rows = []
    titles = [(0, "（目录之前）")] + [(lv, t) for lv, t, _, _ in entries]
    for i, ((level, title), blocks) in enumerate(zip(titles, buckets)):
        blocks = [(k, v) for k, v in blocks if k != "img" or v in names]
        num = str(i).zfill(width)
        (out / "text" / f"{num}.txt").write_text(render(blocks, names), encoding="utf-8")
        chars = nonspace(plain(blocks))
        pics = sum(k == "img" for k, _ in blocks)
        title = title + (f"（{notes[i]}）" if i in notes else "")
        rows.append(f"| {num} | {level} | {title.replace('|', '／')} | text/{num}.txt | {chars} | {pics} |")
    total = nonspace(plain(everything))
    meta = "\n".join(f"- {k}：{v}" for k, v in book.meta.items())
    (out / "toc.md").write_text(
        f"# 目录\n\n- 电子书：{Path(path).name}\n- 格式：EPUB\n{meta}\n- 总字数：{total}\n- 图片：{len(names)} 张，在 images/\n\n"
        "| 序号 | 层级 | 标题 | 文件 | 字数 | 图片 |\n| --- | --- | --- | --- | --- | --- |\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    print(f"已抽取 {len(entries)} 个目录条目、{len(names)} 张图片到 {out}，总字数 {total}")


# ---------- PDF ----------


def open_pdf(path):
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as e:  # pymupdf 对损坏文件抛出多种异常
        raise Fail(f"无法读取 PDF：{e}")
    if doc.needs_pass:
        raise Fail("PDF 有密码保护")
    texts = [page.get_text() for page in doc]
    if sum(nonspace(t) for t in texts) < 10 * max(1, len(texts)):
        raise Fail("PDF 几乎没有文字层，疑似扫描版；请换成 epub 或文本型 PDF", code=3)
    return doc, texts


def extract_pdf(path, out):
    doc, texts = open_pdf(path)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pages.txt").write_text(
        "".join(f"<!-- page {i} -->\n{t.strip()}\n\n" for i, t in enumerate(texts, 1)), encoding="utf-8"
    )
    pics = [str(i) for i, page in enumerate(doc, 1) if page.get_images()]
    toc = [(lv, oneline(t), p) for lv, t, p in doc.get_toc(simple=True) if 1 <= p <= len(texts)]
    lines = [
        "# 目录",
        "",
        f"- 电子书：{Path(path).name}",
        "- 格式：PDF",
        *(f"- {k}：{oneline(v)}" for k, v in (doc.metadata or {}).items() if k in ("title", "author") and v),
        f"- 页数：{len(texts)}",
        f"- 总字数：{sum(nonspace(t) for t in texts)}",
        f"- 含图片的页：{'、'.join(pics) if pics else '无'}",
        "- 正文：pages.txt，每页前有 <!-- page N --> 标记",
        "",
    ]
    if not toc:
        lines.append("PDF 没有书签：请从目录页确定各章页码，写进 plan.md。")
    else:
        lines.append("页码范围的末页可能含下一条目的开头。")
        lines += ["", "| 序号 | 层级 | 标题 | 页码 | 字数 |", "| --- | --- | --- | --- | --- |"]
        width = max(3, len(str(len(toc))))
        for i, (level, title, start) in enumerate(toc):
            nxt = toc[i + 1][2] if i + 1 < len(toc) else len(texts) + 1
            end = len(texts) if i + 1 == len(toc) else max(start, nxt)
            chars = sum(nonspace(t) for t in texts[start - 1 : end])
            lines.append(f"| {str(i + 1).zfill(width)} | {level} | {title.replace('|', '／')} | {start}–{end} | {chars} |")
    (out / "toc.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已抽取 {len(texts)} 页到 {out}，书签 {len(toc)} 条")


def book_text(path):
    """电子书全文（去掉标记），供逐字比较。"""
    if path.suffix.lower() == ".epub":
        return plain(parse_epub(path)[3])
    return "\n".join(open_pdf(path)[1])


def check_book_path(path):
    path = Path(path)
    if not path.is_file():
        raise Fail(f"文件不存在：{path}")
    if path.suffix.lower() not in (".epub", ".pdf"):
        raise Fail(f"只支持 .epub 和 .pdf：{path}")
    return path


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def cmd_prepare(args):
    source = Path(args.source).resolve()
    if not source.is_file():
        raise Fail(f"文件不存在：{source}")
    if args.skill != "core-digest" or source.suffix.lower() != ".md":
        check_book_path(source)

    library = (Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/iCloud-Books").resolve()
    category = None
    if source.is_relative_to(library):
        rel = source.relative_to(library)
        if len(rel.parts) < 2 or rel.parts[0] == "scripts" or any(p.startswith(".") for p in rel.parts):
            raise Fail("请先按书库 README 命名并归类，再生成提炼")
        category = rel.parts[0]
        base = (Path.home() / "Projects/Tiga/Repos/iCloud-Books.tiga").resolve()
    else:
        library = None
        base = source.parent / ".tiga"
    work = base / args.skill / source.stem
    identity = json.dumps({"source": str(source), "sha256": sha256(source)}, ensure_ascii=False)
    work.mkdir(parents=True, exist_ok=True)
    stamp = work / "source.json"
    if stamp.is_file():
        if stamp.read_text(encoding="utf-8").strip() != identity:
            raise Fail(f"来源路径或版本已变，保留原工作区，请另存旧进度后重新准备：{work}")
    elif any(work.iterdir()):
        raise Fail(f"已有进度缺少来源记录，无法安全续跑：{work}")
    else:
        with stamp.open("x", encoding="utf-8") as f:
            f.write(identity + "\n")
    print(json.dumps({"library": library, "category": category, "base": base, "work": work},
                     default=str, ensure_ascii=False))


def cmd_extract(args):
    path = check_book_path(args.book)
    out = Path(args.out)
    for stale in ("text", "images"):
        if (out / stale).is_dir():
            shutil.rmtree(out / stale)
    if path.suffix.lower() == ".epub":
        extract_epub(path, out)
    else:
        extract_pdf(path, out)


# ---------- check ----------

CALLOUT = re.compile(r"\[!(\w+)\]([-+]?)[ \t]*(.*)")
CALLOUT_TYPES = {"abstract", "note", "quote", "tip"}
FINAL_TITLE = "版本边界与局限性提示"
FRONT_KEYS = ("title", "author", "category", "source", "edition", "tags", "created", "status")
LINK = re.compile(r"\[\[([^\]]*?)\]\]")
FORMULA = re.compile(r"(?<!\\)\$(?! )((?:\\\$|[^$])+?)(?<! )(?<!\\)\$")
MAX_QUOTES = 8
BOLD_TERM = re.compile(r"\*\*([^*]+)\*\*（[^）]*[A-Za-z][^）]*）")


class Block:
    def __init__(self, tokens, offset):
        self.tokens = tokens
        first = tokens[0]
        self.type = first.type.replace("_open", "")
        self.line = (first.map[0] if first.map else 0) + offset + 1
        self.callout = None
        if self.type == "blockquote":
            inline = next((t for t in tokens if t.type == "inline"), None)
            m = CALLOUT.match(inline.content.split("\n")[0]) if inline else None
            if m:
                self.callout = (m.group(1).lower(), m.group(2), m.group(3).strip())

    def inline(self):
        return next((t.content for t in self.tokens if t.type == "inline"), "")

    def is_callout(self, kind):
        return self.callout is not None and self.callout[0] == kind

    def table_cells(self):
        return [self.tokens[i + 1].content for i, t in enumerate(self.tokens) if t.type in ("th_open", "td_open")]

    def table_columns(self):
        cols, n = set(), 0
        for t in self.tokens:
            if t.type == "tr_open":
                n = 0
            elif t.type in ("th_open", "td_open"):
                n += 1
            elif t.type == "tr_close":
                cols.add(n)
        return cols

    def quote_items(self):
        """quote callout 里第一个列表的顶层条目（只取各条第一段），译文等子项不算。"""
        start = next((i for i, t in enumerate(self.tokens) if t.type in ("bullet_list_open", "ordered_list_open")), None)
        if start is None:
            return []
        level = self.tokens[start].level + 1
        items = []
        for i in range(start, len(self.tokens)):
            t = self.tokens[i]
            if t.type in ("bullet_list_close", "ordered_list_close") and t.level == level - 1:
                break
            if t.type == "list_item_open" and t.level == level:
                inline = next(x for x in self.tokens[i:] if x.type == "inline")
                items.append(((t.map[0] if t.map else 0), inline.content))
        return items


def blocks_of(tokens, offset):
    blocks, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        if t.nesting == 1:
            close, depth = i, 0
            for j in range(i, len(tokens)):
                depth += tokens[j].nesting
                if depth == 0:
                    close = j
                    break
            blocks.append(Block(tokens[i : close + 1], offset))
            i = close + 1
        else:
            if t.type != "inline":
                blocks.append(Block([t], offset))
            i += 1
    return blocks


class Section:
    def __init__(self, heading):
        self.heading = heading
        self.level = int(heading.tokens[0].tag[1])
        self.title = heading.inline().strip()
        self.line = heading.line
        self.blocks = []
        self.children = 0

    def content(self):
        """去掉末尾分隔线后的块。"""
        blocks = list(self.blocks)
        while blocks and blocks[-1].type == "hr":
            blocks.pop()
        return blocks


class Checker:
    def __init__(self, note_path, book_path, plan_path):
        self.note_path, self.book_path = note_path, book_path
        self.text = note_path.read_text(encoding="utf-8")
        self.plan = parse_plan(plan_path) if plan_path else None
        self.problems, self.warnings = [], []

    def problem(self, tag, line, message):
        self.problems.append((tag, line, message))

    def warn(self, tag, line, message):
        self.warnings.append((tag, line, message))

    def run(self):
        from markdown_it import MarkdownIt

        front, body, offset = self.split_front()
        self.check_front(front)
        self.lines = self.text.split("\n")
        md = MarkdownIt("commonmark").enable("table")
        blocks = blocks_of(md.parse(body), offset)
        self.sections = self.sectionize(blocks)
        self.check_headings(front)
        self.check_layout()
        self.check_links()
        self.check_quotes_and_tables()
        self.check_mermaid(blocks)
        self.check_dollar(body, offset)
        self.check_callouts(blocks)
        self.check_bold(offset)

    # 属性
    def split_front(self):
        m = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        if not m:
            self.problem("属性", 1, "开头没有 YAML frontmatter")
            return {}, self.text, 0
        import yaml

        try:
            front = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError as e:
            self.problem("属性", 1, f"frontmatter 无法解析：{oneline(str(e))}")
            front = {}
        if not isinstance(front, dict):
            self.problem("属性", 1, "frontmatter 不是键值对")
            front = {}
        return front, self.text[m.end() :], m.group(0).count("\n")

    def check_front(self, front):
        if not front:
            return
        for key in FRONT_KEYS:
            if front.get(key) in (None, "", []):
                self.problem("属性", 1, f"缺少 {key} 或为空")
        tags = front.get("tags")
        if tags and (not isinstance(tags, list) or "全书提炼" not in tags):
            self.problem("属性", 1, "tags 应为列表，并包含「全书提炼」")
        created = front.get("created")
        if created and not (
            isinstance(created, datetime.date) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(created))
        ):
            self.problem("属性", 1, f"created 应为 YYYY-MM-DD：{created}")
        source = front.get("source")
        if source and (self.note_path.parent / str(source)).resolve() != self.book_path.resolve():
            self.problem("属性", 1, f"source 没有指向 {self.book_path.name}：{source}")
        if front.get("status") and front.get("status") != "已完成":
            self.problem("属性", 1, f"status 应为「已完成」：{front.get('status')}")

    # 标题、章节、结构、分隔线
    def sectionize(self, blocks):
        sections, current = [], None
        self.h1 = []
        self.prelude = []
        for b in blocks:
            if b.type == "heading":
                level = int(b.tokens[0].tag[1])
                if level == 1:
                    self.h1.append(b)
                    current = None
                    continue
                if level > 3:
                    self.problem("标题", b.line, f"只允许二、三级标题：{b.inline()}")
                    if current:
                        current.blocks.append(b)
                    continue
                current = Section(b)
                current.prev = sections[-1].blocks[-1] if sections and sections[-1].blocks else None
                sections.append(current)
            elif current:
                current.blocks.append(b)
            else:
                self.prelude.append(b)
        return sections

    def check_headings(self, front):
        if len(self.h1) != 1:
            self.problem("标题", 1, f"一级标题应恰好一个，现有 {len(self.h1)} 个")
        elif front.get("title") and self.h1[0].inline().strip() != f"《{front['title']}》完整观点提炼":
            self.problem("标题", self.h1[0].line, f"一级标题应为「《{front['title']}》完整观点提炼」")
        if any(b.type != "heading" for b in self.prelude):
            self.problem("结构", self.prelude[0].line, "一级标题与「全书总览」之间不应有内容")
        seen = {}
        for s in self.sections:
            if s.title in seen:
                self.problem("标题", s.line, f"标题重复（链接会有歧义）：{s.title}")
            seen[s.title] = s
        h2 = [s for s in self.sections if s.level == 2]
        self.overview = h2[0] if h2 and h2[0].title == "全书总览" else None
        if not self.overview:
            self.problem("标题", h2[0].line if h2 else 1, "第一个二级标题应为「全书总览」")
        self.glossary = h2[-2] if len(h2) >= 2 and h2[-2].title == "核心概念速查词典" else None
        if not self.glossary:
            self.problem("标题", h2[-2].line if len(h2) >= 2 else 1, "倒数第二个二级标题应为「核心概念速查词典」")
        self.actions = h2[-1] if h2 and h2[-1].title.endswith("行动原则清单") else None
        if not self.actions:
            self.problem("标题", h2[-1].line if h2 else 1, "最后一个二级标题应以「行动原则清单」结尾")
        fixed = [s for s in (self.overview, self.glossary, self.actions) if s]
        self.body = [s for s in self.sections if s not in fixed]
        parent = None
        for s in self.sections:
            if s.level == 2:
                parent = s
            elif parent is None or parent in fixed:
                self.problem("标题", s.line, f"三级标题只能放在正文的部分标题下：{s.title}")
            else:
                parent.children += 1
        if self.plan is not None:
            actual = [(s.level, s.title) for s in self.body]
            missing = [p for p in self.plan if p not in actual]
            extra = [a for a in actual if a not in self.plan]
            for level, title in missing:
                self.problem("章节", 1, f"plan.md 里有、笔记里没有：{'#' * level} {title}")
            for level, title in extra:
                line = next(s.line for s in self.body if (s.level, s.title) == (level, title))
                self.problem("章节", line, f"笔记里有、plan.md 里没有：{'#' * level} {title}")
            if not missing and not extra and actual != self.plan:
                self.problem("章节", 1, "章节顺序与 plan.md 不一致")

    def check_layout(self):
        for s in self.sections:
            if s is not self.overview and (s.prev is None or s.prev.type != "hr"):
                self.problem("分隔线", s.line, f"标题前缺少分隔线 ---：{s.title}")
        if self.overview:
            self.check_overview(self.overview)
        for s in self.body:
            if s.level == 2 and s.children:
                content = s.content()
                if len(content) != 1 or not content[0].is_callout("note"):
                    self.problem("结构", s.line, f"{s.title}：部分标题下只放一个 [!note] 导语")
            else:
                self.check_chapter(s)
        if self.glossary:
            tables = [b for b in self.glossary.content() if b.type == "table"]
            if len(tables) != 1 or len(self.glossary.content()) != 1:
                self.problem("结构", self.glossary.line, "核心概念速查词典下只放一张表")
            elif tables[0].table_columns() != {4}:
                self.problem("结构", tables[0].line, "速查词典应为 4 列：概念名称、英文对应、核心释义、核心出处")
        if self.actions:
            self.check_actions(self.actions)

    def check_overview(self, s):
        content = s.content()
        if not content or not content[0].is_callout("abstract"):
            self.problem("结构", s.line, "全书总览应以 [!abstract] 全书核心命题开头")
        fences = [b for b in content if b.type == "fence" and b.tokens[0].info.strip() == "mermaid"]
        if len(fences) != 1:
            self.problem("结构", s.line, f"全书总览应有一张 Mermaid 图，现有 {len(fences)} 张")
        if not any(b.type == "table" for b in content):
            self.problem("结构", s.line, "全书总览缺少目录表")

    def check_chapter(self, s):
        content = s.content()
        name = s.title
        if not content or not content[0].is_callout("abstract"):
            self.problem("结构", s.line, f"{name}：缺少开头的 [!abstract] 核心命题")
        else:
            content = content[1:]
        lists = [b for b in content if b.type == "ordered_list"]
        bullets = [b for b in content if b.type == "bullet_list"]
        if bullets or len(lists) > 1:
            line = (bullets or lists[1:])[0].line
            self.problem("结构", line, f"{name}：论点被拆成了多个列表，子项缩进不足？编号 10 以后的子项要缩进 4 格")
        elif not lists:
            self.problem("结构", s.line, f"{name}：缺少编号论点")
        elif content and content[0] is not lists[0]:
            self.problem("结构", content[0].line, f"{name}：核心命题之后应紧跟编号论点")
        quotes = [b for b in content if b.is_callout("quote")]
        tips = [b for b in content if b.is_callout("tip")]
        if not quotes:
            self.problem("结构", s.line, f"{name}：缺少 [!quote] 原文金句")
        elif len(quotes) > 1 or content[-1] is not quotes[0]:
            self.problem("结构", quotes[0].line, f"{name}：[!quote] 原文金句应只有一个，且放在本章最后")
        else:
            n = len(quotes[0].quote_items())
            if not 1 <= n <= MAX_QUOTES:
                self.problem("结构", quotes[0].line, f"{name}：金句 {n} 句，应为 1–{MAX_QUOTES} 句")
        if len(tips) > 1:
            self.problem("结构", tips[1].line, f"{name}：[!tip] 最多一个")
        for i, b in enumerate(content):
            if b.type == "table":
                prev = content[i - 1] if i else None
                if not (prev and prev.type == "paragraph" and prev.inline().startswith("**")):
                    self.problem("结构", b.line, f"{name}：表格前缺少加粗图注行")
                if any(t is not None and content.index(t) < i for t in tips):
                    self.problem("结构", b.line, f"{name}：[!tip] 应在表格之后")
            elif b.type == "paragraph":
                nxt = content[i + 1] if i + 1 < len(content) else None
                if not (nxt and nxt.type == "table"):
                    self.problem("结构", b.line, f"{name}：论点之外的段落只能是表格的图注行")
            elif b.type in ("ordered_list", "bullet_list", "table") or b.callout and b.callout[0] in ("quote", "tip"):
                continue
            else:
                self.problem("结构", b.line, f"{name}：章内不应出现这个块（{b.type}）")

    def check_actions(self, s):
        blocks = list(s.blocks)
        final = blocks[-1] if blocks else None
        if final is None or not (final.callout and final.callout[:2] == ("note", "-") and final.callout[2] == FINAL_TITLE):
            self.problem("callout", final.line if final else s.line, f"末尾应为折叠的 [!note]- {FINAL_TITLE}")
            body = s.content()
        else:
            if len(blocks) < 2 or blocks[-2].type != "hr":
                self.problem("分隔线", final.line, "末尾折叠框前缺少分隔线 ---")
            body = blocks[:-1]
            while body and body[-1].type == "hr":
                body.pop()
        if not body or not all(b.is_callout("tip") for b in body):
            self.problem("结构", s.line, f"{s.title}：只放 [!tip] 分组，至少一组")

    # 链接
    def check_links(self):
        titles = {s.title for s in self.sections} | {b.inline().strip() for b in self.h1}
        for n, line in enumerate(self.lines, 1):
            for m in LINK.finditer(line):
                inner = m.group(1)
                if not inner.startswith("#"):
                    self.problem("链接", n, f"只允许文内链接 [[#标题]]：{m.group(0)}")
                    continue
                target = re.split(r"\\?\|", inner[1:], maxsplit=1)[0].strip()
                if target not in titles:
                    self.problem("链接", n, f"找不到标题：{target}")
        if self.overview:
            linked = set()
            for b in self.overview.content():
                if b.type == "table":
                    for cell in b.table_cells():
                        for m in LINK.finditer(cell):
                            linked.add(re.split(r"\\?\|", m.group(1)[1:], maxsplit=1)[0].strip())
            for s in self.body:
                if s.title not in linked:
                    self.problem("链接", self.overview.line, f"目录表缺少：{s.title}")

    # 金句、表格
    def check_quotes_and_tables(self):
        try:
            source = squash(book_text(self.book_path))
        except Fail as e:
            self.problem("金句", 1, f"读不出电子书正文：{e}")
            return
        for s in self.body:
            for b in s.content():
                if b.is_callout("quote"):
                    for line, text in b.quote_items():
                        q = squash(text)
                        if q and q not in source:
                            n = 0
                            while n < len(q) and q[: n + 1] in source:
                                n += 1
                            self.problem("金句", line + self.offset_of(b) + 1, f"不在原文中（前 {n}/{len(q)} 字吻合，分歧处「{q[n:n + 8]}」）：{oneline(text)}")
            content = s.content()
            for i, b in enumerate(content):
                if b.type != "table":
                    continue
                cells = [squash(c.replace("**", "").replace("\\|", "|")) for c in b.table_cells()]
                cells = [c for c in cells if c]
                miss = [c for c in cells if c not in source]
                if miss:
                    prev = content[i - 1] if i else None
                    caption = prev.inline() if prev and prev.type == "paragraph" else "（无图注）"
                    self.warn("表格", b.line, f"{s.title} {oneline(caption)}：{len(cells)} 个单元格中 {len(miss)} 个在正文里找不到，可能是译表、重排或图片，请人工核对")

    def offset_of(self, block):
        # quote_items 的行号来自 markdown-it 的 map（相对正文），换算成全文行号
        return block.line - 1 - (block.tokens[0].map[0] if block.tokens[0].map else 0)

    # Mermaid
    def check_mermaid(self, blocks):
        for b in blocks:
            if b.type != "fence" or b.tokens[0].info.strip() != "mermaid":
                continue
            for i, line in enumerate(b.tokens[0].content.split("\n")):
                n = b.line + 1 + i
                if re.search(r"<\s*/?\s*[A-Za-z][^>]*>", line):
                    self.problem("Mermaid", n, f"不要用 HTML 标签：{line.strip()}")
                bare = re.sub(r'"[^"]*"', '""', line)
                for m in re.finditer(r"(?<![\w-])([A-Za-z_][\w]*)\s*(\(\(|\[\[|\[\(|\(\[|\{\{|\[|\(|\{)(?!\")", bare):
                    if m.group(1) not in ("subgraph", "style", "classDef", "class", "click", "linkStyle"):
                        self.problem("Mermaid", n, f"节点文字要加引号：{line.strip()}")
                        break

    # $
    def check_dollar(self, body, offset):
        fenced = False
        for i, line in enumerate(body.split("\n")):
            if re.match(r"\s*(```|~~~)", line):
                fenced = not fenced
                continue
            if fenced:
                continue
            stripped = re.sub(r"`[^`]*`", "", line)
            stripped = FORMULA.sub(lambda m: "" if re.search(r"[\\^_{}]", m.group(1)) else m.group(0), stripped)
            if re.search(r"(?<!\\)\$", stripped):
                self.problem("$", offset + i + 1, f"未转义的 $ 会被当成公式，金额写成 \\$：{line.strip()[:60]}")

    # callout
    def check_callouts(self, blocks):
        last = blocks[-1] if blocks else None
        for b in blocks:
            if b.type != "blockquote":
                continue
            if b.callout is None:
                self.problem("callout", b.line, "引用块应写成 callout：> [!类型] 标题")
                continue
            kind, fold, _ = b.callout
            if kind not in CALLOUT_TYPES:
                self.problem("callout", b.line, f"不认识的类型 {kind}，只用 abstract、note、quote、tip")
            if fold and b is not last:
                self.problem("callout", b.line, f"只有末尾的版本边界默认折叠，这里不要折叠：[!{kind}]{fold}")

    # 加粗
    def check_bold(self, offset):
        seen = {}
        for n, line in enumerate(self.lines[offset:], offset + 1):
            for m in BOLD_TERM.finditer(line):
                seen.setdefault(m.group(1), []).append(n)
        for term, lines in seen.items():
            if len(lines) > 1:
                where = "、".join(f"L{n}" for n in lines)
                self.warn("加粗", lines[1], f"「{term}」加粗附英文出现 {len(lines)} 次（{where}），只保留第一次")

    def report(self):
        for tag, line, message in sorted(self.problems, key=lambda p: p[1]):
            print(f"[{tag}] L{line} {message}")
        for tag, line, message in self.warnings:
            print(f"[{tag}] L{line} 警告：{message}")
        chapters = sum(1 for s in getattr(self, "body", []) if not (s.level == 2 and s.children))
        print(f"\n章节 {chapters} 个；问题 {len(self.problems)} 个，警告 {len(self.warnings)} 个")
        print("结果：" + ("通过" if not self.problems else "未通过"))
        return 1 if self.problems else 0


def parse_plan(path):
    path = Path(path)
    if not path.is_file():
        raise Fail(f"文件不存在：{path}")
    entries, inside = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## 章节清单"
            continue
        m = re.match(r"- (#{2,3}) (.+?)\s*$", line)
        if inside and m:
            entries.append((len(m.group(1)), m.group(2)))
    if not entries:
        raise Fail(f"plan.md 里没有「## 章节清单」或清单为空：{path}")
    return entries


def cmd_check(args):
    if args.record and not args.plan:
        raise Fail("--record 必须与 --plan 同用")
    note = Path(args.note)
    if not note.is_file():
        raise Fail(f"文件不存在：{note}")
    book = check_book_path(args.book)
    checker = Checker(note, book, args.plan)
    checker.run()
    code = checker.report()
    if not code and args.record:
        record = Path(args.record)
        record.mkdir(parents=True, exist_ok=True)
        headings = [f"- {'#' * level} {title}" for level, title in checker.plan]
        (record / "chapters.md").write_text("## 章节清单\n\n" + "\n".join(headings) + "\n", encoding="utf-8")
        result = {
            "checked": datetime.date.today().isoformat(),
            "source": book.name, "source_sha256": sha256(book), "note_sha256": sha256(note),
            "problems": len(checker.problems),
            "warnings": [{"type": tag, "line": line} for tag, line, _ in checker.warnings],
        }
        (record / "check.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return code


def main():
    parser = argparse.ArgumentParser(description="全书提炼的原文抽取与成品校验")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="定位工作区并核对本次提炼的来源")
    p.add_argument("skill", choices=("book-full-digest", "core-digest"))
    p.add_argument("source")
    p = sub.add_parser("extract", help="把电子书抽成纯文本")
    p.add_argument("book")
    p.add_argument("out")
    p = sub.add_parser("check", help="校验笔记")
    p.add_argument("note")
    p.add_argument("book")
    p.add_argument("--plan")
    p.add_argument("--record", help="通过后保留章节清单和校验结果，须同时提供 --plan")
    args = parser.parse_args()
    try:
        if args.cmd == "prepare":
            cmd_prepare(args)
            return 0
        if args.cmd == "extract":
            cmd_extract(args)
            return 0
        return cmd_check(args)
    except Fail as e:
        print(e, file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
