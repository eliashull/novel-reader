#!/usr/bin/env python3
"""
import_html.py — bring a book in from an earlier HTML build instead of converting its PDF.

For books whose text already exists as clean HTML (Walsh & Hoyt, from the old
novel-reader build), this replaces Step 2: it writes the same raw Markdown that
marker would, to books/<id>/work/md/<entry>/, so Steps 3–5 run unchanged.

What it does, per entry in book.yaml:
  1. reads <html>/<entry id>/content.html (front, section-01, ch01 …) and turns it
     into Markdown: headings, paragraphs, lists, tables, figures with their captions,
     references, math. The byline (authors come from book.yaml) and the chapter's
     printed outline (the reader has its own contents) are left out.
  2. copies the entry's images.
  3. places printed page markers: page_text.py's file holds the text of every PDF
     page; each page's start is found in the entry's text by matching letters and
     digits only (so line-end hyphens and words the PDF runs together don't matter).
     A page that starts mid-paragraph gets an inline marker at that word.

    python pipeline/import_html.py books/walsh-hoyt-6e/book.yaml
    python pipeline/import_html.py books/walsh-hoyt-6e/book.yaml --only ch20 --force

Settings, in book.yaml:

    import:
      html: source/old-build/chapters        # folder with front/, section-01/, ch01/ … (each content.html + images/)
      pages: source/wh-pages.json.gz         # from page_text.py
      drop_paragraphs: ['^Chapter Outline$'] # paragraphs to leave out (with the list that follows them)

Entries already imported are skipped unless --force. An imported entry is marked
as such, so convert.py (Step 2) leaves it alone.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html
import json
import re
import shutil
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structure import resolve, Unit  # noqa: E402
from clean import page_locator  # noqa: E402

IMPORT_VERSION = 1
VOID = {"img", "br", "hr", "meta", "link", "input", "col", "area", "source", "wbr"}
SHINGLE = 20            # characters per matching window
RUNNING_HEAD = re.compile(r"^\s*(\d{1,4}\s+\S.*|.*\S\s+\d{1,4})\s*$")
DEFAULT_DROP = [r"^Chapter Outline$"]


# ── A tiny DOM from the standard library's parser ──────────────────────────

class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent = tag, dict(attrs or {}), [], parent

    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(text: str) -> Node:
    b = _Builder()
    b.feed(text)
    b.close()
    body = _find(b.root, "body")
    return body or b.root


def _find(n: Node, tag: str):
    for c in n.children:
        if isinstance(c, Node):
            if c.tag == tag:
                return c
            f = _find(c, tag)
            if f:
                return f
    return None


def serialize(n) -> str:
    if isinstance(n, str):
        return html.escape(n, quote=False)
    attrs = "".join(f' {k}="{html.escape(v or "", quote=True)}"' for k, v in n.attrs.items())
    if n.tag in VOID:
        return f"<{n.tag}{attrs}>"
    return f"<{n.tag}{attrs}>" + "".join(serialize(c) for c in n.children) + f"</{n.tag}>"


# ── HTML → Markdown blocks ─────────────────────────────────────────────────

SPACING_MARKS = {"\u00b4": "\u0301", "`": "\u0300", "\u00a8": "\u0308", "\u02c6": "\u0302",
                 "\u02dc": "\u0303", "\u00b8": "\u0327", "\u02c7": "\u030c", "\u02da": "\u030a"}
_MARK_TAKES = {"\u00b4": "aeiouycnszlrgAEIOUYCNSZLRG", "`": "aeiouAEIOU", "\u00a8": "aeiouyAEIOUY",
               "\u02c6": "aeiouAEIOU", "\u02dc": "anoANO", "\u00b8": "cstCST", "\u02c7": "cszrnedCSZRNED",
               "\u02da": "auAU"}
_MARK_AFTER_LETTER = re.compile("|".join(f"([{letters}]){re.escape(mark)}" for mark, letters in _MARK_TAKES.items()))


def fix_accents(text: str) -> str:
    """OCR wrote accents as separate marks after the letter ("nucle´aire", "Mu¨ri", "A`"):
    put them back on the letter ("nucléaire", "Müri", "À")."""
    if not any(m in text for m in SPACING_MARKS):
        return text
    def put_on(m):
        letter = next(g for g in m.groups() if g)
        return letter + SPACING_MARKS[m.group(0)[-1]]
    return unicodedata.normalize("NFC", _MARK_AFTER_LETTER.sub(put_on, text))


def _esc(text: str) -> str:
    text = fix_accents(text)
    text = text.replace("\\", "\\\\").replace("*", "\\*").replace("<", "&lt;")
    return re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", text)


def inline(n) -> str:
    if isinstance(n, str):
        return _esc(n)
    t = n.tag
    inner = lambda: "".join(inline(c) for c in n.children)  # noqa: E731
    if t in ("em", "i"):
        s = inner()
        return f"*{s.strip()}*" if s.strip() else s
    if t in ("strong", "b"):
        s = inner()
        return f"**{s.strip()}**" if s.strip() else s
    if t in ("sup", "sub"):
        return f"<{t}>{inner()}</{t}>"
    if t == "br":
        return "<br>"
    if t == "math":
        return serialize(n)
    if t == "img":
        return ""
    if t == "code":
        return "`" + n.text() + "`"
    return inner()


def _clean_ws(s: str) -> str:
    s = re.sub(r"[ \t\r\n]+", " ", s).strip()
    # italics on a letter or two inside a word ("Palsy *w*ith") are leftovers, not emphasis
    return re.sub(r"(?<=\w)\*([^\s*]{1,2})\*|\*([^\s*]{1,2})\*(?=\w)", lambda m: m.group(1) or m.group(2), s)


class Converter:
    """Old HTML body → list of (kind, markdown). kind: heading, para, image, list, table, quote."""

    def __init__(self, drop_paragraphs: list[str]):
        self.drop = [re.compile(p, re.I) for p in drop_paragraphs]
        self.blocks: list[tuple[str, str]] = []
        self.skip_next_list = False
        self.dropped: list[str] = []

    def run(self, body: Node, images: dict[str, str]) -> list[tuple[str, str]]:
        self.images = images
        self._children(body)
        return self.blocks

    def _children(self, n: Node):
        for c in n.children:
            if isinstance(c, str):
                if c.strip():
                    self.blocks.append(("para", _esc(_clean_ws(c))))
            else:
                self._block(c)

    def _block(self, n: Node):
        t = n.tag
        if t in ("head", "title", "meta", "script", "style"):
            return
        if re.fullmatch(r"h[1-6]", t):
            self.skip_next_list = False
            text = _clean_ws(inline(n))
            if text:
                self.blocks.append(("heading", "#" * int(t[1]) + " " + text))
            if t == "h1":
                self.after_h1 = True
                return
        elif t == "p":
            imgs = [c for c in n.children if isinstance(c, Node) and c.tag == "img"]
            text = _clean_ws(inline(n))
            if imgs and not text:
                for im in imgs:
                    self.blocks.append(("image", f"![]({self._img(im.attrs.get('src', ''))})"))
                return
            if not text or re.fullmatch(r"[-–—•·*\\]+", text):   # empty, or a lone dash left over
                return
            plain = _clean_ws(n.text())
            # the byline right after the title: authors come from book.yaml
            if getattr(self, "after_h1", False) and re.fullmatch(r"\*[^*]+\*", text):
                self.dropped.append("byline: " + plain)
                self.after_h1 = False
                return
            self.after_h1 = False
            if any(p.search(plain) for p in self.drop):
                self.dropped.append("paragraph: " + plain)
                self.skip_next_list = True
                return
            for im in imgs:
                self.blocks.append(("image", f"![]({self._img(im.attrs.get('src', ''))})"))
            self.blocks.append(("para", text))
        elif t in ("ul", "ol"):
            if self.skip_next_list:
                self.skip_next_list = False
                self.dropped.append(f"list after the dropped paragraph ({len(self._lis(n))} items)")
                return
            lines = self._list(n, 0)
            if lines:
                self.blocks.append(("list", "\n".join(lines)))
        elif t == "table":
            self.blocks.append(("table", self._table(n)))
        elif t == "blockquote":
            inner = Converter([])
            inner.images = self.images
            inner._children(n)
            text = "\n>\n".join("> " + b for k, b in inner.blocks if k != "image")
            if text:
                self.blocks.append(("quote", text))
        elif t == "pre":
            self.blocks.append(("para", "```\n" + n.text().strip("\n") + "\n```"))
        elif t == "img":
            self.blocks.append(("image", f"![]({self._img(n.attrs.get('src', ''))})"))
        elif t in ("div", "section", "article", "span", "body", "figure"):
            self._children(n)
        else:
            text = _clean_ws(inline(n))
            if text:
                self.blocks.append(("para", text))
        self.skip_next_list = self.skip_next_list and t not in ("p",)

    def _lis(self, n: Node):
        return [c for c in n.children if isinstance(c, Node) and c.tag == "li"]

    def _list(self, n: Node, depth: int) -> list[str]:
        out = []
        start = int(n.attrs.get("start") or 1) if n.tag == "ol" and str(n.attrs.get("start") or "1").isdigit() else 1
        for k, li in enumerate(self._lis(n)):
            marker = f"{start + k}." if n.tag == "ol" else "-"
            own = Node("li")
            own.children = [c for c in li.children if not (isinstance(c, Node) and c.tag in ("ul", "ol"))]
            text = _clean_ws(inline(own))
            if text:                                     # an item that only holds a nested list adds no
                out.append("    " * depth + f"{marker} {text}")   # line: a bare "-" reads as a heading underline
            for sub in li.children:
                if isinstance(sub, Node) and sub.tag in ("ul", "ol"):
                    out += self._list(sub, depth + 1)
        return out

    def _table(self, n: Node) -> str:
        rows = []
        for tr in _all(n, "tr"):
            cells = []
            for c in tr.children:
                if isinstance(c, Node) and c.tag in ("td", "th"):
                    span = "".join(f' {a}="{html.escape(c.attrs[a])}"' for a in ("colspan", "rowspan") if c.attrs.get(a))
                    cells.append(f"<{c.tag}{span}>{_clean_ws(_cell(c))}</{c.tag}>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return "<table>\n" + "\n".join(rows) + "\n</table>"

    def _img(self, src: str) -> str:
        name = Path(src).name
        self.images[name] = src
        return f"images/{name}"


def _cell(c: Node) -> str:
    parts = []
    for x in c.children:
        if isinstance(x, str):
            parts.append(html.escape(fix_accents(x), quote=False))
        elif x.tag in ("em", "i"):
            parts.append("<em>" + _cell(x) + "</em>")
        elif x.tag in ("strong", "b"):
            parts.append("<strong>" + _cell(x) + "</strong>")
        elif x.tag in ("sup", "sub"):
            parts.append(f"<{x.tag}>" + _cell(x) + f"</{x.tag}>")
        elif x.tag == "br":
            parts.append("<br>")
        elif x.tag == "math":
            parts.append(serialize(x))
        elif x.tag in ("p", "li"):
            parts.append(_cell(x) + " ")
        else:
            parts.append(_cell(x))
    return "".join(parts)


def _all(n: Node, tag: str):
    for c in n.children:
        if isinstance(c, Node):
            if c.tag == tag:
                yield c
            yield from _all(c, tag)


# ── Page matching ──────────────────────────────────────────────────────────

_NORM_CACHE: dict[str, str] = {}


def _norm_char(ch: str) -> str:
    """Letters and digits only, lowercase, accents removed (so "é", "e´" and "e" all match)."""
    r = _NORM_CACHE.get(ch)
    if r is None:
        d = unicodedata.normalize("NFKD", ch).casefold()
        r = "".join(x for x in d if x.isalnum() and not unicodedata.combining(x))
        _NORM_CACHE[ch] = r
    return r


def alnum_map(text: str) -> tuple[str, list[int]]:
    """Letters and digits of text, lowercased, with each one's index in text."""
    out, pos = [], []
    for i, ch in enumerate(text):
        for x in _norm_char(ch):
            out.append(x)
            pos.append(i)
    return "".join(out), pos


def searchable(kind: str, md: str) -> str:
    """The text of a block as it would read on the page (markup removed, same length positions kept)."""
    if kind == "image":
        return ""
    s = re.sub(r"<math\b.*?</math>", lambda m: " " * len(m.group(0)), md, flags=re.S)
    s = re.sub(r"<[^>]+>", lambda m: " " * len(m.group(0)), s)
    return s


def page_body(text: str) -> str:
    lines = [l for l in text.replace("\x02", "").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and RUNNING_HEAD.match(lines[0]) and sum(ch.isupper() for ch in lines[0]) >= 4:
        lines.pop(0)                                   # "4 CLINICAL NEURO-OPHTHALMOLOGY" / "PAPILLEDEMA 239"
    return "\n".join(lines)


def find_page_starts(blocks, pages: list[tuple[int, str]]) -> tuple[list[int | None], dict]:
    """For each page after the first, the position in the entry's letters-and-digits
    stream where it starts (or None). Returns (starts, stats)."""
    stream, owner = [], []                              # owner[i] = (block index, index in block md)
    for bi, (kind, md) in enumerate(blocks):
        s, pos = alnum_map(searchable(kind, md))
        stream.append(s)
        owner += [(bi, p) for p in pos]
    T = "".join(stream)
    index: dict[str, list[int]] = {}
    for j in range(0, max(0, len(T) - SHINGLE + 1)):
        lst = index.setdefault(T[j:j + SHINGLE], [])
        if len(lst) < 4:
            lst.append(j)
    # 1. each page on its own: candidate start positions, best first
    per_page: list[list[int]] = []
    for pg, text in pages[1:]:
        B, _ = alnum_map(page_body(text))
        cands = []
        for i in range(0, max(0, len(B) - SHINGLE + 1), 4):
            hits = index.get(B[i:i + SHINGLE])
            if hits and len(hits) <= 2:
                cands += [(i, j - i) for j in hits]
        ranked: list[int] = []
        if cands:
            import bisect
            offs = sorted(d for _, d in cands)
            med = offs[len(offs) // 2]
            tol = max(800, len(B) // 2)
            seen = set()
            for i, d in sorted(cands):
                if abs(d - med) > tol or d in seen:
                    continue
                seen.add(d)
                support = bisect.bisect_right(offs, d + 40) - bisect.bisect_left(offs, d - 40)
                if support >= 2 or i == 0:
                    ranked.append(max(d, 0))
                    if len(ranked) >= 6:
                        break
        per_page.append(ranked)
    # 2. keep the longest run of first choices that only moves forward (drops the odd wrong match)
    firsts = [(k, r[0]) for k, r in enumerate(per_page) if r]
    keep = set(k for k, _ in _longest_increasing(firsts))
    starts: list[int | None] = [per_page[k][0] if k in keep else None for k in range(len(per_page))]
    # 3. the rest: their best choice that fits between the neighbours
    for k, ranked in enumerate(per_page):
        if starts[k] is not None or not ranked:
            continue
        lo = next((starts[j] for j in range(k - 1, -1, -1) if starts[j] is not None), 0)
        hi = next((starts[j] for j in range(k + 1, len(starts)) if starts[j] is not None), len(T))
        starts[k] = next((d for d in ranked if lo <= d <= hi), None)
    exact = matched = 0
    for (pg, text), st_ in zip(pages[1:], starts):
        if st_ is None:
            continue
        matched += 1
        B, _ = alnum_map(page_body(text))
        if T[st_:st_ + 30] == B[:30]:
            exact += 1
    return starts, {"T": T, "owner": owner, "matched": matched, "exact": exact}


def _longest_increasing(items: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Longest subsequence whose values never decrease (patience sorting)."""
    import bisect
    tails, tails_idx, prev = [], [], [-1] * len(items)
    for n, (_, v) in enumerate(items):
        p = bisect.bisect_right(tails, v)
        if p == len(tails):
            tails.append(v)
            tails_idx.append(n)
        else:
            tails[p] = v
            tails_idx[p] = n
        prev[n] = tails_idx[p - 1] if p > 0 else -1
    out, n = [], tails_idx[-1] if tails_idx else -1
    while n >= 0:
        out.append(items[n])
        n = prev[n]
    return out[::-1]


def place_markers(blocks, unit: Unit, pages: list[tuple[int, str]], starts, owner, T) -> tuple[list[tuple[str, str]], dict]:
    """Insert page markers: a separator line between blocks, or an inline marker mid-paragraph."""
    n = len(pages)
    # pages without a match go right before the next page that has one (or at the end)
    filled: list[int | None] = list(starts)
    nxt = len(T)
    for k in range(len(filled) - 1, -1, -1):
        if filled[k] is None:
            filled[k] = nxt
        else:
            nxt = filled[k]
    before: dict[int, list[int]] = {}                   # block index -> pages starting before it
    inline_at: dict[int, list[tuple[int, int]]] = {}    # block index -> [(md index, page)]
    at_end: list[int] = []
    for k, start in enumerate(filled):
        pdf_page = pages[k + 1][0]
        if start >= len(T):
            at_end.append(pdf_page)
            continue
        bi, ci = owner[start]
        kind, md = blocks[bi]
        block_start = start == 0 or owner[start - 1][0] != bi
        if block_start or kind not in ("para", "list", "quote"):
            if kind in ("table",) and not block_start:
                # mid-table: put the marker after the table if past its middle
                b_chars = [i for i, (b2, _) in enumerate(owner) if b2 == bi]
                if start - b_chars[0] > (b_chars[-1] - b_chars[0]) / 2:
                    before.setdefault(bi + 1, []).append(pdf_page)
                    continue
            before.setdefault(bi, []).append(pdf_page)
        else:
            k2 = ci
            while k2 > 0 and not md[k2 - 1].isspace() and md[k2 - 1] not in "(\"“'‘[":
                k2 -= 1                                 # start of the word
            line_start = md.rfind("\n", 0, k2) + 1
            if kind == "list" and re.match(r"\s*(?:[-*+]|\d+[.)])\s+", md[line_start:]) and \
                    k2 <= line_start + re.match(r"\s*(?:[-*+]|\d+[.)])\s+", md[line_start:]).end():
                k2 = line_start + re.match(r"\s*(?:[-*+]|\d+[.)])\s+", md[line_start:]).end()
            inline_at.setdefault(bi, []).append((k2, pdf_page))
    out: list[tuple[str, str]] = [("page", sep(pages[0][0]))]
    for bi, (kind, md) in enumerate(blocks):
        for pg in before.get(bi, []):
            out.append(("page", sep(pg)))
        for k2, pg in sorted(inline_at.get(bi, []), reverse=True):
            md = md[:k2] + page_locator(unit, pg - 1, inline=True) + md[k2:]
        out.append((kind, md))
    for pg in before.get(len(blocks), []) + at_end:
        out.append(("page", sep(pg)))
    return out, {"between": sum(len(v) for v in before.values()) + len(at_end),
                 "inline": sum(len(v) for v in inline_at.values()), "pages": n}


def sep(pdf_page: int) -> str:
    return "{%d}" % (pdf_page - 1) + "-" * 48


# ── References: numbered as printed ────────────────────────────────────────

REF_START = re.compile(r"^\s*(\d{1,4}[a-z]?)\.(?:\s+(\S.{8,})|([A-Z\u00c0-\u024f].{8,}))$")   # "12. Smith" or "458.Wiersinga"
REFS_HEADING = re.compile(r"^#{1,6}\s+(references|bibliography|suggested readings?|further reading)\s*$", re.I)
EMBEDDED_NUM = re.compile(r"(?<=[.\])])\s+\d{1,4}[a-z]?\.\s*$")   # "…217–222. 68." (not "211–216.")


def pdf_references(pages: list[tuple[int, str]]) -> list[tuple[str, str]]:
    """(printed label, letters-and-digits of its first words) for each reference the
    PDF prints in this entry, in order: lines starting "12. " or "241a. " after the
    REFERENCES heading."""
    started, out, last = False, [], 0
    for _, text in pages:
        for line in text.replace("\x02", "").split("\n"):
            if not started:
                started = re.sub(r"[^A-Z]", "", line.upper()) in ("REFERENCES", "BIBLIOGRAPHY") and len(line.strip()) < 20
                continue
            m = REF_START.match(line)
            if not m:
                continue
            label = m.group(1)
            n = int(re.match(r"\d+", label).group(0))
            if n < last or n > last + 30:              # page numbers, list items in a caption …
                continue
            key, _ = alnum_map(m.group(2) or m.group(3))
            if len(key) >= 12:
                out.append((label, key[:24]))
                last = n
    return out


def rebuild_references(blocks, pages) -> tuple[list[tuple[str, str]], dict]:
    """Re-cut the reference list at the PDF's reference starts, so each item carries
    the number printed in the book: references the old build merged are separated,
    pieces it split off are joined back, and lettered ones (241a) are kept."""
    stats = {"pdf": 0, "found": 0, "old_items": 0}
    hi = next((i for i, (k, md) in enumerate(blocks) if k == "heading" and REFS_HEADING.match(md)), None)
    if hi is None:
        return blocks, stats
    end = hi + 1
    while end < len(blocks) and blocks[end][0] in ("list", "para"):
        end += 1
    items = []
    for k, md in blocks[hi + 1:end]:
        if k == "list":
            items += [re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line) for line in md.split("\n") if line.strip()]
        else:
            items.append(md)
    stats["old_items"] = len(items)
    refs = pdf_references(pages)
    stats["pdf"] = len(refs)
    if len(refs) < 5 or not items:
        return blocks, stats
    S = " ".join(items)
    item_starts, at = [], 0
    for it in items:
        item_starts.append(at)
        at += len(it) + 1
    A, pos = alnum_map(S)
    cuts, cur = [], 0
    for label, key in refs:
        j = A.find(key, cur)
        if j < 0 or j - cur > 6000:
            continue
        c = pos[j]
        while c > 0 and not S[c - 1].isspace():
            c -= 1                                     # back to the start of the word
        cuts.append((label, c))
        cur = j + 1
    stats["found"] = len(cuts)
    if len(cuts) < 0.8 * len(refs):
        return blocks, stats                           # doesn't line up: leave the list as it was
    # numbers the PDF's text layer garbled ("225 Anderson", "3. Tokuno" for 83): if the old
    # list has exactly as many item breaks in the gap as numbers are missing, use them
    filled = []
    for (la, ca), (lb, cb) in zip(cuts, cuts[1:] + [("", len(S))]):
        filled.append((la, ca))
        if not lb or not la.isdigit() or not lb.isdigit():
            continue
        missing = int(lb) - int(la) - 1
        inside = [p for p in item_starts if ca < p < cb]
        if missing > 0 and len(inside) == missing:
            filled += [(str(int(la) + k + 1), p) for k, p in enumerate(inside)]
            stats["found"] += missing
    cuts = filled
    lines = []
    head = S[:cuts[0][1]].strip()                      # a note before the first reference
    for k, (label, c) in enumerate(cuts):
        stop = cuts[k + 1][1] if k + 1 < len(cuts) else len(S)
        text = S[c:stop].strip()
        text = re.sub(r"^\d{1,4}[a-z]?\.\s*", "", text)   # "458.Wiersinga" kept its number on the front
        text = EMBEDDED_NUM.sub("", text)              # "…217–222. 68." -> the "68." belongs to the next one
        lines.append(f"{label}. {text}")
    new = blocks[:hi + 1] + ([("para", head)] if head else []) + [("list", "\n".join(lines))] + blocks[end:]
    return new, stats


# ── Figures recovered from the PDF (figures_from_pdf.py) ───────────────────

CAPTION_PARA = re.compile(r"^\*\*Figure\s+(\d+)\.(\d+)\.?\*\*")


def add_recovered_figures(blocks, folder: Path, images: dict) -> tuple[list, int]:
    """Put an image saved by figures_from_pdf.py before its caption, where the old build had none."""
    if not folder.exists():
        return blocks, 0
    out, n = [], 0
    for kind, md in blocks:
        m = CAPTION_PARA.match(md) if kind == "para" else None
        if m and not (out and out[-1][0] == "image"):
            for f in sorted(folder.glob(f"fig-{m.group(1)}-{m.group(2)}.*")) + \
                    sorted(folder.glob(f"fig-{m.group(1)}-{m.group(2)}-*.*")):
                images[f.name] = str(f)
                out.append(("image", f"![](images/{f.name})"))
                n += 1
        out.append((kind, md))
    return out, n


# ── Main ────────────────────────────────────────────────────────────────────

def damage(raw_html: str) -> int:
    """Characters of text the earlier build damaged: long runs with no spaces, or tags
    turned into text ("&lt;p&gt;"), as when a conversion read prose as math."""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    runs = sum(len(m.group(0)) for m in re.finditer(r"[^\s<>]{80,}", text)
               if not m.group(0).startswith(("http", "fig-")))
    return runs + 40 * raw_html.count("&lt;p&gt;")


def import_entry(unit: Unit, html_dir: Path, pages_by_num: dict, out_dir: Path, drop: list[str]) -> dict:
    src = html_dir / unit.id / "content.html"
    raw_html = src.read_text(encoding="utf-8")
    body = parse_html(raw_html)
    conv = Converter(drop)
    images: dict[str, str] = {}
    blocks = conv.run(body, images)
    pages = [(p, pages_by_num.get(p, "")) for p in range(unit.pdf_start, unit.pdf_end + 1)]
    blocks, refstats = rebuild_references(blocks, pages)
    blocks, recovered = add_recovered_figures(blocks, out_dir.parent.parent / "figures-from-pdf" / unit.id, images)
    starts, info = find_page_starts(blocks, pages)
    marked, placed = place_markers(blocks, unit, pages, starts, info["owner"], info["T"])
    md = "\n\n".join(b for _, b in marked) + "\n"

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{unit.id}.md").write_text(md, encoding="utf-8")
    img_out = out_dir / "images"
    missing = []
    if images:
        img_out.mkdir(exist_ok=True)
        for name, src in images.items():
            f = Path(src) if Path(src).exists() else html_dir / unit.id / "images" / name   # recovered, or the old build's
            if f.exists():
                shutil.copy2(f, img_out / name)
            else:
                missing.append(name)
    unplaced = sum(1 for s in starts if s is None)
    report = {
        "pages": len(pages), "matched": info["matched"], "exact_start": info["exact"],
        "unmatched": unplaced, "inline_markers": placed["inline"], "separators": placed["between"],
        "images": len(images), "missing_images": missing, "dropped": conv.dropped,
        "references": refstats, "recovered_figures": recovered, "damaged_chars": damage(raw_html),
    }
    done = {"imported": {"from": str(src), "version": IMPORT_VERSION,
                         "at": dt.datetime.now().isoformat(timespec="seconds"), "report": report}}
    (out_dir / ".done.json").write_text(json.dumps(done, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def load_pages(path: Path) -> dict[int, str]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        data = json.load(fh)
    if len(data.get("files", [])) > 1:
        print("Note: the page text covers several PDF files; pages are numbered through all of them in order.")
    return {i + 1: p["text"] for i, p in enumerate(data["pages"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Import a book from an earlier HTML build (replaces Step 2)")
    ap.add_argument("yaml", type=Path)
    ap.add_argument("--html", type=Path, help="Folder of the old build's entries (default: import.html in book.yaml)")
    ap.add_argument("--pages", type=Path, help="page_text.py's file (default: import.pages in book.yaml)")
    ap.add_argument("--only", help="Comma-separated entry ids")
    ap.add_argument("--force", action="store_true", help="Import again even if already imported")
    args = ap.parse_args(argv)

    if not args.yaml.exists():
        print(f"File not found: {args.yaml}", file=sys.stderr)
        return 1
    st = resolve(args.yaml, use_pdf=False)          # the text comes from the old build: no PDF needed
    if [e for e in st.errors if "PDF not found" not in e]:
        for e in st.errors:
            print("  - " + e)
        print("\nbook.yaml has errors — fix them (Step 1) first.")
        return 1
    import yaml
    raw = yaml.safe_load(args.yaml.read_text(encoding="utf-8")) or {}
    cfg = raw.get("import") or {}
    base = args.yaml.parent
    html_dir = args.html or (base / cfg["html"] if cfg.get("html") else None)
    pages_f = args.pages or (base / cfg["pages"] if cfg.get("pages") else None)
    if not html_dir or not html_dir.exists():
        print(f"Old build not found: {html_dir} — give it with --html or import: html: in book.yaml", file=sys.stderr)
        return 1
    if not pages_f or not pages_f.exists():
        print(f"Page text not found: {pages_f} — make it with page_text.py, then give it with --pages "
              f"or import: pages: in book.yaml", file=sys.stderr)
        return 1
    drop = cfg.get("drop_paragraphs") or DEFAULT_DROP
    convert_instead = {str(x) for x in (cfg.get("convert") or [])}
    pages = load_pages(pages_f)
    only = {x.strip() for x in args.only.split(",")} if args.only else None
    md_root = base / "work" / "md"

    print(f"{st.book.get('title')}  [{st.book['id']}]  importing from {html_dir}\n")
    totals = {"pages": 0, "matched": 0, "exact_start": 0, "breaks": 0}
    problems = 0
    for u in st.units:
        if only and u.id not in only:
            continue
        if u.id in convert_instead:
            print(f"{u.id:<12} converted from the PDF instead (import: convert in book.yaml) — run Step 2 for it")
            continue
        if not (html_dir / u.id / "content.html").exists():
            print(f"{u.id:<12} no {u.id}/content.html in the old build — skipped")
            problems += 1
            continue
        out = md_root / u.id
        done_f = out / ".done.json"
        if done_f.exists() and not args.force:
            try:
                if json.loads(done_f.read_text(encoding="utf-8")).get("imported"):
                    print(f"{u.id:<12} already imported (use --force to import again)")
                    continue
            except ValueError:
                pass
        r = import_entry(u, html_dir, pages, out, drop)
        for k in ("pages", "matched", "exact_start"):
            totals[k] += r[k]
        totals["breaks"] += r["pages"] - 1
        msg = (f"{u.id:<12} {r['pages']:>3} pages: {r['matched']:>3} found ({r['exact_start']} exactly), "
               f"{r['unmatched']} without text to match; {r['images']} images")
        rs = r["references"]
        if rs["pdf"]:
            msg += f"; references {rs['found']}/{rs['pdf']} numbered as printed (old list: {rs['old_items']} items)"
        if r["missing_images"]:
            msg += f", {len(r['missing_images'])} MISSING"
            problems += 1
        print(msg)
        if r["damaged_chars"] > 2000:
            print(f"{'':<12} WARNING: about {r['damaged_chars']:,} characters of the earlier build's text look damaged "
                  f"(words run together, tags shown as text). Consider converting this entry from the PDF "
                  f"instead: add it to import: convert: in book.yaml (docs/07-import.md).")
    if totals["pages"]:
        print(f"\nPage breaks found: {totals['matched']} of {totals['breaks']} "
              f"({totals['exact_start']} at the exact first words of the page).")
    print("Next: Step 3, python pipeline/clean.py " + str(args.yaml))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
