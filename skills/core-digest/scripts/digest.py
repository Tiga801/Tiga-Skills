# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pymupdf>=1.24",
#   "markdown-it-py>=3",
#   "pyyaml>=6",
# ]
# ///
"""核心观点成品的校验。

  uv run digest.py check <成品.md> <源文件>
  uv run digest.py check-linked <全书提炼.md>

check-linked：按同目录同主文件名找已有核心观点，仅复核以该全书提炼为来源的成品。
没有成品或来源为同名电子书时跳过，不读取电子书、不改成品、不补链接。

源文件是 .epub、文本型 .pdf 或 .md。电子书原文的抽取复用 book-full-digest 的 scripts/notes.py
（与本 skill 同级的 book-full-digest 目录），抽取命令也用它：uv run <notes.py> extract <电子书> <输出目录>。

check：按 SKILL 的格式规范校验成品，每个问题一行，以 [类别] 开头并带行号：
  属性 标题 结构 链接 金句 $ callout 分隔线
  一类警告不影响退出码：[字数] 正文超过 5000 字。
  退出码：0 没有问题（可能有警告）；1 有问题；2 文件不存在、格式不支持或无法读取。
"""

import argparse
import datetime
import importlib.util
import re
import sys
from pathlib import Path

NOTES = Path(__file__).resolve().parents[2] / "book-full-digest" / "scripts" / "notes.py"


def load_notes():
    spec = importlib.util.spec_from_file_location("notes", NOTES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notes = load_notes()
Fail, squash, oneline, LINK = notes.Fail, notes.squash, notes.oneline, notes.LINK

FRONT_KEYS = ("title", "author", "source", "tags", "created", "status")
FINAL_TITLE = "版本边界与局限性提示"
MIN_POINTS, MAX_POINTS, MAX_EXAMPLES, MAX_CHARS = 5, 12, 2, 5000
POINT_TITLE = re.compile(r"(\d+)\. (.+)")
EXAMPLE = re.compile(r"例：.+（[^（）]+）。?")


def source_text(path):
    """源文件的纯文本，供逐字比较。Markdown 去掉标记，只留文字。"""
    if path.suffix.lower() != ".md":
        return notes.book_text(path)
    from markdown_it import MarkdownIt

    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n.*?\n---\n", text, re.S)
    if m:
        text = text[m.end() :]
    parts = []
    for token in MarkdownIt("commonmark").enable("table").parse(text):
        if token.type == "inline":
            parts.append("".join(c.content for c in token.children if c.type in ("text", "code_inline")))
        elif token.type in ("fence", "code_block"):
            parts.append(token.content)
    return "\n".join(parts)


def char_count(text):
    """汉字和日文假名按字计，英文单词和数字按词计。"""
    return len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]", text)) + len(re.findall(r"[A-Za-z0-9]+", text))


def link_target(inner):
    return re.split(r"\\?\|", inner, maxsplit=1)[0].strip()


class Checker:
    # 与全书提炼相同的规则，直接借用 notes.py 的实现
    split_front = notes.Checker.split_front
    check_dollar = notes.Checker.check_dollar
    check_callouts = notes.Checker.check_callouts

    def __init__(self, note_path, source_path):
        self.note_path, self.source_path = note_path, source_path
        self.text = note_path.read_text(encoding="utf-8")
        self.problems, self.warnings = [], []
        self.points = []

    def problem(self, tag, line, message):
        self.problems.append((tag, line, message))

    def warn(self, tag, line, message):
        self.warnings.append((tag, line, message))

    def run(self):
        from markdown_it import MarkdownIt

        front, body, offset = self.split_front()
        self.check_front(front)
        md = MarkdownIt("commonmark").enable("table")
        blocks = notes.blocks_of(md.parse(body), offset)
        self.sectionize(blocks)
        self.check_headings(front)
        self.check_prelude()
        self.check_points()
        self.check_links()
        self.check_quotes()
        self.check_dollar(body, offset)
        self.check_callouts(blocks)
        n = char_count(body)
        if n > MAX_CHARS:
            self.warn("字数", 1, f"正文约 {n} 字，超过 {MAX_CHARS} 字")
        self.chars = n

    # 属性
    def check_front(self, front):
        if not front:
            return
        for key in FRONT_KEYS:
            if front.get(key) in (None, "", []):
                self.problem("属性", 1, f"缺少 {key} 或为空")
        if "category" in front and front.get("category") in (None, ""):
            self.problem("属性", 1, "category 为空：书库外不写这个字段")
        tags = front.get("tags")
        if tags and (not isinstance(tags, list) or "核心观点" not in tags):
            self.problem("属性", 1, "tags 应为列表，并包含「核心观点」")
        created = front.get("created")
        if created and not (
            isinstance(created, datetime.date) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(created))
        ):
            self.problem("属性", 1, f"created 应为 YYYY-MM-DD：{created}")
        source = front.get("source")
        if source and (self.note_path.parent / str(source)).resolve() != self.source_path.resolve():
            self.problem("属性", 1, f"source 没有指向 {self.source_path.name}：{source}")
        if front.get("status") and front.get("status") != "已完成":
            self.problem("属性", 1, f"status 应为「已完成」：{front.get('status')}")

    # 标题与分段
    def sectionize(self, blocks):
        self.h1, self.prelude, self.final = [], [], None
        current = None
        last = blocks[-1] if blocks else None
        if last is not None and last.callout and last.callout[2] == FINAL_TITLE:
            self.final = last
            self.before_final = blocks[-2] if len(blocks) >= 2 else None
            blocks = blocks[:-1]
        for b in blocks:
            if b.type == "heading":
                level = int(b.tokens[0].tag[1])
                if level == 1:
                    self.h1.append(b)
                    continue
                if level > 2:
                    self.problem("标题", b.line, f"只允许二级标题：{b.inline()}")
                    continue
                current = notes.Section(b)
                current.prev = self.points[-1].blocks[-1] if self.points and self.points[-1].blocks else (
                    self.prelude[-1] if self.prelude else None
                )
                self.points.append(current)
            elif current:
                current.blocks.append(b)
            elif self.h1:
                self.prelude.append(b)

    def check_headings(self, front):
        if len(self.h1) != 1:
            self.problem("标题", 1, f"一级标题应恰好一个，现有 {len(self.h1)} 个")
        elif front.get("title") and self.h1[0].inline().strip() != f"《{front['title']}》核心观点":
            self.problem("标题", self.h1[0].line, f"一级标题应为「《{front['title']}》核心观点」")
        n = len(self.points)
        if not MIN_POINTS <= n <= MAX_POINTS:
            self.problem("结构", self.points[0].line if self.points else 1, f"观点 {n} 个，应为 {MIN_POINTS}–{MAX_POINTS} 个")
        for i, s in enumerate(self.points, 1):
            m = POINT_TITLE.fullmatch(s.title)
            if not m or int(m.group(1)) != i:
                self.problem("标题", s.line, f"观点标题应写成「{i}. 短句」，编号从 1 连续：{s.title}")
            if s.prev is None or s.prev.type != "hr":
                self.problem("分隔线", s.line, f"标题前缺少分隔线 ---：{s.title}")

    def check_prelude(self):
        content = [b for b in self.prelude if b.type != "hr"]
        if not content or not (content[0].is_callout("abstract") and content[0].callout[2] == "一句话总结"):
            self.problem("结构", self.h1[0].line if self.h1 else 1, "一级标题下应先放 [!abstract] 一句话总结")
            return
        rest = content[1:]
        if len(rest) != 2 or rest[0].type != "paragraph" or rest[0].inline().strip() != "**观点目录**" or rest[1].type != "ordered_list":
            self.problem("结构", content[0].line, "一句话总结之后应是加粗的「**观点目录**」行和编号列表，别无他物")
            return
        targets = [link_target(m.group(1)[1:]) for m in LINK.finditer(self.block_text(rest[1]))]
        titles = [s.title for s in self.points]
        for t in titles:
            if t not in targets:
                self.problem("链接", rest[1].line, f"观点目录缺少：{t}")
        if sorted(targets) == sorted(titles) and targets != titles:
            self.problem("链接", rest[1].line, "观点目录的顺序与正文不一致")

    def block_text(self, block):
        return "\n".join(t.content for t in block.tokens if t.type == "inline")

    def check_points(self):
        for s in self.points:
            name = s.title
            content = s.content()
            if not content or not content[0].is_callout("abstract"):
                self.problem("结构", s.line, f"{name}：缺少开头的 [!abstract] 核心命题")
            else:
                content = content[1:]
            quotes = [b for b in content if b.is_callout("quote")]
            if len(quotes) > 1 or (quotes and content[-1] is not quotes[0]):
                self.problem("结构", quotes[0].line, f"{name}：[!quote] 原文最多一个，且放在最后")
            elif quotes and len(quotes[0].quote_items()) != 1:
                self.problem("结构", quotes[0].line, f"{name}：[!quote] 原文只放一句")
            body = [b for b in content if b not in quotes]
            paras = [b for b in body if b.type == "paragraph"]
            lists = [b for b in body if b.type == "bullet_list"]
            if not paras:
                self.problem("结构", s.line, f"{name}：缺少核心命题之后的展开段落")
            if not lists:
                self.problem("结构", s.line, f"{name}：缺少示例列表「- 例：……（出处）」")
            else:
                items = [text for _, text in lists[0].quote_items()]
                if len(lists) > 1 or not 1 <= len(items) <= MAX_EXAMPLES:
                    self.problem("结构", lists[0].line, f"{name}：示例应为 1–{MAX_EXAMPLES} 个，写在同一个列表里")
                for text in items:
                    first = text.split("\n")[0].strip()
                    if not first.startswith("例："):
                        self.problem("结构", lists[0].line, f"{name}：示例应以「例：」开头：{first[:30]}")
                    elif not EXAMPLE.fullmatch(oneline(text)):
                        self.problem("结构", lists[0].line, f"{name}：示例末尾应用全角括号注明出处：{first[:30]}")
            seen_list = False
            for b in body:
                if b.type == "paragraph":
                    if seen_list:
                        self.problem("结构", b.line, f"{name}：展开段落应在示例之前")
                elif b.type == "bullet_list":
                    seen_list = True
                else:
                    self.problem("结构", b.line, f"{name}：观点内不应出现这个块（{b.type}）")
        if self.final is None:
            self.problem("callout", self.points[-1].line if self.points else 1, f"末尾应为折叠的 [!note]- {FINAL_TITLE}")
        else:
            if self.final.callout[:2] != ("note", "-"):
                self.problem("callout", self.final.line, f"{FINAL_TITLE}应写成折叠的 [!note]-")
            if self.before_final is None or self.before_final.type != "hr":
                self.problem("分隔线", self.final.line, "末尾折叠框前缺少分隔线 ---")

    # 链接
    def check_links(self):
        titles = {s.title for s in self.points} | {b.inline().strip() for b in self.h1}
        for n, line in enumerate(self.text.split("\n"), 1):
            for m in LINK.finditer(line):
                inner = m.group(1)
                if inner.startswith("#"):
                    target = link_target(inner[1:])
                    if target not in titles:
                        self.problem("链接", n, f"找不到标题：{target}")
                else:
                    target = link_target(inner)
                    if not (self.note_path.parent / f"{target}.md").is_file():
                        self.problem("链接", n, f"同目录下没有这篇笔记：{target}.md")

    # 金句
    def check_quotes(self):
        try:
            source = squash(source_text(self.source_path))
        except Fail as e:
            self.problem("金句", 1, f"读不出源文件正文：{e}")
            return
        self.quotes = 0
        for s in self.points:
            for b in s.content():
                if not b.is_callout("quote"):
                    continue
                for line, text in b.quote_items():
                    self.quotes += 1
                    q = squash(text)
                    if q and q not in source:
                        n = 0
                        while n < len(q) and q[: n + 1] in source:
                            n += 1
                        line_no = b.line + line - (b.tokens[0].map[0] if b.tokens[0].map else 0)
                        self.problem("金句", line_no, f"不在原文中（前 {n}/{len(q)} 字吻合，分歧处「{q[n:n + 8]}」）：{oneline(text)}")

    def report(self):
        for tag, line, message in sorted(self.problems, key=lambda p: p[1]):
            print(f"[{tag}] L{line} {message}")
        for tag, line, message in self.warnings:
            print(f"[{tag}] L{line} 警告：{message}")
        print(
            f"\n观点 {len(self.points)} 个，金句 {getattr(self, 'quotes', 0)} 句，正文约 {getattr(self, 'chars', 0)} 字；"
            f"问题 {len(self.problems)} 个，警告 {len(self.warnings)} 个"
        )
        print("结果：" + ("通过" if not self.problems else "未通过"))
        return 1 if self.problems else 0


def cmd_check(args):
    note = Path(args.note)
    if not note.is_file():
        raise Fail(f"文件不存在：{note}")
    source = Path(args.source)
    if not source.is_file():
        raise Fail(f"文件不存在：{source}")
    if source.suffix.lower() not in (".epub", ".pdf", ".md"):
        raise Fail(f"只支持 .epub、.pdf 和 .md：{source}")
    checker = Checker(note, source)
    checker.run()
    return checker.report()


def check_linked(full):
    source = Path(full)
    if not source.is_file() or source.suffix.lower() != ".md":
        raise Fail(f"请指定已有的全书提炼 Markdown：{source}")
    note = source.with_name(source.stem + "（核心观点）.md")
    if not note.is_file():
        print("没有同名核心观点，跳过")
        return 0
    checker = Checker(note, source)
    front, _, _ = checker.split_front()
    origin = front.get("source")
    if origin in (f"./{source.stem}.epub", f"./{source.stem}.pdf"):
        print("核心观点直接来源于电子书，跳过 Markdown 关联校验")
        return 0
    if origin != "./" + source.name:
        print(f"[属性] {note.name} 的 source 缺失或不是同名来源，请核对")
        return 1
    checker.run()
    return checker.report()


def main():
    parser = argparse.ArgumentParser(description="核心观点成品的校验")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="校验成品")
    p.add_argument("note")
    p.add_argument("source")
    p = sub.add_parser("check-linked", help="重查以指定全书提炼为来源的核心观点")
    p.add_argument("full")
    args = parser.parse_args()
    try:
        if args.cmd == "check-linked":
            return check_linked(args.full)
        return cmd_check(args)
    except Fail as e:
        print(e, file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
