#!/usr/bin/env python3
"""
build.py — Step 4: build a book for the web reader from its master Markdown.

Reads the book's structure (book.yaml) and each entry's reviewed master Markdown
(work/clean/<id>/<id>.md, Step 3) and writes a self-contained folder the reader
loads:

    site/books/<book-id>/
        book.json                   book details, navigation and headings
        search-index.json           one record per section, for search
        chapters/<id>/content.html  the entry as accessible HTML
        chapters/<id>/images/       images converted to WebP

What the build does to make the content accessible (WCAG 2.1 AA):
  * figures become <figure> with the images and a <figcaption>
  * tables get a <caption>, header cells, and a scrollable, keyboard-focusable
    wrapper so wide tables don't break the page at 320px (1.4.10)
  * citations like <sup>12</sup> link to the numbered reference with an
    accessible name ("Reference 12")
  * every heading gets an id for deep links and navigation
  * decorative images get empty alt text; others keep their alt text
  * the result is checked: missing alt text, heading jumps, tables without
    headers and duplicate ids are reported

Usage:
    python pipeline/build.py books/<book-id>/book.yaml
    python pipeline/build.py books/<book-id>/book.yaml --out site
    python pipeline/build.py books/<book-id>/book.yaml --only ch01

See docs/04-build.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structure import Unit, load_structure, fill_and_check, print_report  # noqa: E402
from clean import load_rules, check_markdown, printed_label  # noqa: E402
import export as retrieval  # noqa: E402

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

try:
    import markdown as md_lib
except ImportError:  # pragma: no cover
    sys.exit("The 'markdown' package is required: pip install markdown")

BUILD_VERSION = 1
WEBP_QUALITY = 82
MAX_IMAGE_WIDTH = 1600

IMAGE_LINE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")


# ── Markdown → HTML ─────────────────────────────────────────────────────────

def _blocks(text: str) -> list[str]:
    """Split on blank lines, keeping an HTML table together even if it contains
    blank lines."""
    raw = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    out, buf = [], None
    for b in raw:
        if buf is not None:
            buf += "\n\n" + b
            if "</table>" in b:
                out.append(buf)
                buf = None
            continue
        if "<table" in b and "</table>" not in b:
            buf = b
            continue
        out.append(b)
    if buf is not None:
        out.append(buf)
    return [b.strip("\n") for b in out if b.strip()]


def slugify(value: str, separator: str = "-") -> str:
    """Heading ids for links: lowercase ASCII words joined by hyphens.
    Dashes and slashes separate words ("Ready—Preparing" -> "ready-preparing")."""
    import unicodedata
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"[‐-―−/]", " ", value)
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"[^\w\s-]", "", value).strip().lower()
    return re.sub(r"[\s_-]+", separator, value).strip("-")


def _inline(md: str) -> str:
    """Markdown for a single paragraph, without the surrounding <p>."""
    h = md_lib.markdown(md, extensions=["extra"]).strip()
    m = re.fullmatch(r"<p>(.*)</p>", h, re.S)
    return m.group(1) if m else h


# ── Lists: make sure every list in the master Markdown becomes an HTML list ────

LIST_ITEM_LINE = re.compile(r"^( *)(?:[-*+]|\d{1,4}[.)])\s+\S")
BULLET_CHAR = re.compile(r"^( *)[•▪●■◦]\s+")                 # bullets from the PDF -> "- "
DASH_BULLET = re.compile(r"^( *)[–—]\s+")                    # "– item": a list only when 2+ lines in a row


def normalize_lists(text: str) -> str:
    """Fix the ways a list in the master Markdown fails to become an HTML list:
    bullet characters (•) instead of "-"; a list written right under a sentence with no
    blank line between; a list indented 4+ spaces with no list above it (Markdown would
    make it a code block, shown in a grey box with the dashes); and sub-items indented
    by only 2-3 spaces (Markdown would flatten them). Also un-indents any other text
    indented like a code block: these books have no code."""
    # a fenced ``` block: these books have no code, so it's lines of text (an outline or a few
    # rows of figures): one item per line, nested by indent
    def unfence(m):
        body = [ln.expandtabs(4) for ln in m.group(1).split("\n") if ln.strip()]
        if not body:
            return ""
        ind = sorted({len(ln) - len(ln.lstrip(" ")) for ln in body})
        return "\n".join("    " * ind.index(len(ln) - len(ln.lstrip(" "))) + "- " + ln.strip() for ln in body)
    text = re.sub(r"(?m)^[ \t]*```[^\n]*\n(.*?)\n[ \t]*```[ \t]*$", unfence, text, flags=re.S)
    blocks = re.split(r"\n[ \t]*\n", text)
    out: list[str] = []
    for b in blocks:
        lines = b.split("\n")
        if lines and lines[0].lstrip().startswith("<"):      # HTML: tables, page markers, figures' raw HTML
            out.append(b)
            continue
        # bullet characters
        lines = [BULLET_CHAR.sub(r"\1- ", ln) for ln in lines]
        dash = [bool(DASH_BULLET.match(ln)) for ln in lines]
        lines = [DASH_BULLET.sub(r"\1- ", ln) if dash[i] and ((i > 0 and dash[i - 1]) or (i + 1 < len(lines) and dash[i + 1]))
                 else ln for i, ln in enumerate(lines)]
        # a list right under a sentence: give it its own block
        first_item = next((i for i, ln in enumerate(lines) if re.match(r"^ {0,3}[-+]\s+\S", ln)), None)
        if (first_item and not LIST_ITEM_LINE.match(lines[0]) and not lines[0].startswith(("#", "!", "|", " "))
                and all(LIST_ITEM_LINE.match(ln) or ln.startswith(" ") or not ln.strip() for ln in lines[first_item:])):
            out.append("\n".join(lines[:first_item]))
            lines = lines[first_item:]
        # an item split by a page or column break: its second half starts in lowercase, less
        # indented than the item before it, which doesn't end a sentence ("- and venous …")
        joined: list[str] = []
        shallowest = None                           # the least-indented item so far in this block
        for ln in lines:
            m = re.match(r"^( *)[-+*]\s+(\S.*)$", ln.expandtabs(4))
            pm = LIST_ITEM_LINE.match(joined[-1].expandtabs(4)) if joined else None
            if pm and (shallowest is None or len(pm.group(1)) < shallowest):
                shallowest = len(pm.group(1))
            if (m and pm and shallowest is not None and len(m.group(1)) < shallowest and re.match(r"[a-z]", m.group(2))
                    and not re.match(r"[a-z]{1,4}[.)]\s", m.group(2))
                    and not re.search(r"[.!?:;)\]]\s*$", joined[-1])):
                joined[-1] = joined[-1].rstrip() + " " + m.group(2)
            else:
                joined.append(ln)
        lines = joined
        # starts indented like a code block, with no list above it
        prev_is_list = bool(out) and bool(LIST_ITEM_LINE.match(out[-1].split("\n")[0]))
        if lines and lines[0].expandtabs(4).startswith("    ") and not prev_is_list:
            lines = [ln.expandtabs(4) for ln in lines]
            nonblank = [ln for ln in lines if ln.strip()]
            if LIST_ITEM_LINE.match(lines[0]) or len(nonblank) == 1:
                # a list (or one line): un-indent by its first line, keeping the nesting inside it
                cut = len(lines[0]) - len(lines[0].lstrip(" "))
                lines = [ln[min(cut, len(ln) - len(ln.lstrip(" "))):] for ln in lines]
            else:
                # several indented lines of text: an outline, one line per item, nested by indent
                ind = sorted({len(ln) - len(ln.lstrip(" ")) for ln in nonblank})
                lines = ["    " * ind.index(len(ln) - len(ln.lstrip(" "))) + "- " + ln.strip() for ln in nonblank]

        # sub-items indented 1-3 spaces deeper than their parent: one level = 4 spaces
        indents = sorted({len(m.group(1)) for ln in lines for m in [LIST_ITEM_LINE.match(ln)] if m})
        if len(indents) > 1 and any(b2 - a2 < 4 for a2, b2 in zip(indents, indents[1:])):
            level = {ind: 4 * k for k, ind in enumerate(indents)}
            lines = [(" " * level[len(m.group(1))] + ln.lstrip(" ")) if (m := LIST_ITEM_LINE.match(ln)) else ln
                     for ln in lines]
        out.append("\n".join(lines))
    return "\n\n".join(out)


class Converter:
    def __init__(self, unit: Unit, rules: dict, images_out: dict):
        self.unit = unit
        self.cap_re = re.compile(rules["figure_caption"], re.I)
        self.tab_re = re.compile(rules["table_caption"], re.I)
        self.ref_re = re.compile(rules["references_heading"], re.I)
        self.images_out = images_out          # source name -> (webp name, w, h)
        self.placeholders: dict[str, str] = {}
        self.fig_ids: dict[str, int] = {}
        self.counts = {"figures": 0, "tables": 0, "images": 0}
        self.footnotes_at = rules.get("footnotes_at", "paragraph")

    def _ph(self, html_text: str) -> str:
        key = f"NOVELPH{len(self.placeholders)}X"
        self.placeholders[key] = html_text
        return f'<div data-ph="{key}"></div>'

    def _img(self, alt: str, src: str) -> str:
        name = Path(src).name
        webp, w, h = self.images_out.get(name, (name, None, None))
        self.counts["images"] += 1
        size = f' width="{w}" height="{h}"' if w and h else ""
        if alt.strip().lower() == "decorative":
            return f'<img src="images/{html.escape(webp)}" alt="" role="presentation"{size} loading="lazy" decoding="async">'
        return (f'<img src="images/{html.escape(webp)}" alt="{html.escape(alt.strip(), quote=True)}"'
                f'{size} loading="lazy" decoding="async">')

    def figure(self, lines: list[str]) -> str:
        imgs = [IMAGE_LINE.match(l.strip()).groups() for l in lines if IMAGE_LINE.match(l.strip())]
        caption_lines = [l.strip() for l in lines if l.strip() and not IMAGE_LINE.match(l.strip())]
        id_attr, cap_html = "", ""
        if caption_lines:
            m = self.cap_re.match(caption_lines[0])
            if m:
                label = m.group(1).replace("–", "-").replace(".", "-")
                self.fig_ids[label] = self.fig_ids.get(label, 0) + 1
                fid = f"fig-{label}" + (f"-{self.fig_ids[label]}" if self.fig_ids[label] > 1 else "")
                id_attr = f' id="{fid}"'
            paras = []
            for i, l in enumerate(caption_lines):
                body = _inline(l)
                if i == 0 and m:
                    body = re.sub(r"^((?:<strong>)?(?:Figure|Fig\.)\s+[\d.\-–]+\.?(?:</strong>)?)",
                                  r'<span class="figure-label">\1</span>', body)
                paras.append(f"<p>{body}</p>")
            cap_html = "<figcaption>" + "".join(paras) + "</figcaption>"
        self.counts["figures"] += 1
        cls = "figure" + (" figure-multi" if len(imgs) > 1 else "") + ("" if caption_lines else " figure-uncaptioned")
        return (f'<figure class="{cls}"{id_attr}><div class="figure-images">'
                + "".join(self._img(a, s) for a, s in imgs) + "</div>" + cap_html + "</figure>")

    def table(self, block: str, caption: str | None) -> str:
        i, j = block.find("<table"), block.rfind("</table>") + len("</table>")
        before, tbl, after = block[:i].strip(), block[i:j], block[j:].strip()
        if before and self.tab_re.match(before) and not caption:
            caption, before = before, ""
        self.counts["tables"] += 1
        n = self.counts["tables"]
        cap_id = f"{self.unit.id}-table-{n}"
        if caption:
            tbl = re.sub(r"(<table[^>]*>)", lambda m: m.group(1) + f'<caption id="{cap_id}">{_inline(caption)}</caption>',
                         tbl, count=1)
            region = f'role="region" aria-labelledby="{cap_id}"'
        else:
            region = f'role="region" aria-label="Table {n}"'
        tbl = re.sub(r"<th>", '<th scope="col">', tbl)
        tbl = tbl.replace("<table>", '<table class="data-table">', 1)
        out = ""
        if before:
            out += md_lib.markdown(before, extensions=["extra"])
        out += f'<div class="table-wrap" {region} tabindex="0">{tbl}</div>'
        if after:
            out += f'<div class="table-note">{md_lib.markdown(after, extensions=["extra"])}</div>'
        return out

    def anchor_references(self, body: str) -> str:
        """Give each numbered reference an anchor named by its printed number
        ("12. Smith…" -> id="ref-12"), so a citation always reaches the right
        reference even if an item was merged or lost."""
        out, in_refs, used = [], False, set()
        for line in body.split("\n"):
            hm = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
            if hm:
                in_refs = bool(self.ref_re.match(hm.group(1).strip()))
            elif in_refs:
                m = re.match(r"^(\d+)([a-z]?)\.\s+(.*)$", line)
                if m:
                    num, letter, rest = m.groups()
                    # a number the book prints twice keeps it, with an id of its own ("ref-2-2");
                    # citations reach the first one
                    rid, k = f"ref-{num}{letter}", 2
                    while rid in used:
                        rid, k = f"ref-{num}{letter}-{k}", k + 1
                    used.add(rid)
                    # "241a." is written as item 241 so Markdown keeps it a separate reference;
                    # number_references() then shows its own label
                    line = f'{num}. <span class="ref-anchor" id="{rid}"></span>{rest}'
            out.append(line)
        return "\n".join(out)

    def footnotes(self, text: str) -> tuple[str, str]:
        """Markdown footnotes: [^3] in the text becomes a linked superscript, and each
        "[^3]: note" becomes a note with a link back to the text. With footnotes_at:
        paragraph (the default) a note is shown where it sits in the Markdown, as a
        note block after the paragraph citing it; with footnotes_at: end, all notes
        are collected in a Notes section at the end. Notes whose marker is missing are
        still shown. Returns (text, html to add at the end)."""
        at_end = self.footnotes_at == "end"
        defs: dict[str, str] = {}
        kept = []
        for block in re.split(r"\n\s*\n", text):
            m = re.match(r"^\s*\[\^(\w+)\]:\s*(.*)$", block, re.S)
            if m:
                defs[m.group(1)] = " ".join(m.group(2).split())
                if not at_end:
                    kept.append(("note", m.group(1)))
            else:
                kept.append(("text", block))
        if not defs:
            return text, ""
        seen: dict[str, int] = {}

        def ref(m):
            k = m.group(1)
            if k not in defs:
                return m.group(0)
            seen[k] = seen.get(k, 0) + 1
            rid = f"fnref-{k}" + (f"-{seen[k]}" if seen[k] > 1 else "")
            return (f'<sup class="fn-ref"><a href="#fn-{k}" id="{rid}" aria-label="Note {k}">'
                    f'{html.escape(k)}</a></sup>')
        kept = [(kind, re.sub(r"\[\^(\w+)\](?!:)", ref, v) if kind == "text" else v) for kind, v in kept]

        def back(k):
            return (f' <a href="#fnref-{k}" class="footnote-back" aria-label="Back to note {k} in the text">↩</a>'
                    if k in seen else "")
        if not at_end:
            parts = []
            for kind, v in kept:
                if kind == "text":
                    parts.append(v)
                else:
                    parts.append(self._ph(
                        f'<div class="footnote" role="note" id="fn-{v}" aria-labelledby="fn-{v}-label">'
                        f'<p><span class="footnote-label" id="fn-{v}-label" data-note="{html.escape(v)}">'
                        f'Note {html.escape(v)}</span> {_inline(defs[v])}{back(v)}</p></div>'))
            return "\n\n".join(parts), ""
        order = sorted(defs, key=lambda k: (0, int(k)) if k.isdigit() else (1, k))
        items = []
        for k in order:
            value = f' value="{k}"' if k.isdigit() else ""
            items.append(f'<li id="fn-{k}"{value}><p>{_inline(defs[k])}{back(k)}</p></li>')
        section = (f'<section class="footnotes" aria-labelledby="footnotes">'
                   f'<h2 id="footnotes">Notes</h2><ol class="footnote-list">{"".join(items)}</ol></section>')
        return "\n\n".join(v for _, v in kept), section

    def convert(self, text: str) -> str:
        text, notes_section = self.footnotes(text)
        text = normalize_lists(text)
        blocks = _blocks(text)
        out: list[str] = []
        skip = set()
        for k, b in enumerate(blocks):
            if k in skip:
                continue
            lines = b.split("\n")
            first = lines[0].strip()
            if IMAGE_LINE.match(first):
                out.append(self._ph(self.figure(lines)))
            elif "<table" in b:
                cap = None
                if out and k > 0 and self.tab_re.match(blocks[k - 1].strip()) and "<table" not in blocks[k - 1]:
                    cap = blocks[k - 1].strip()
                    out.pop()                     # the caption paragraph becomes the <caption>
                out.append(self._ph(self.table(b, cap)))
            elif (k + 1 < len(blocks) and self.tab_re.match(first) and "<table" in blocks[k + 1]
                  and "\n" not in b.strip()):
                out.append(b)                     # caption; consumed by the table that follows
            else:
                out.append(b)
        body = "\n\n".join(out)
        body = self.anchor_references(body)
        # $^{12}$ written by OCR for a reference number -> <sup>12</sup>
        body = re.sub(r"\$\^\{([\d,\s–-]+)\}\$", r"<sup>\1</sup>", body)
        h = md_lib.markdown(body, extensions=["extra", "toc", "sane_lists"],
                            extension_configs={"toc": {"permalink": False, "slugify": slugify}})
        for key, val in self.placeholders.items():
            h = h.replace(f'<div data-ph="{key}"></div>', val)
            h = h.replace(f'<p><div data-ph="{key}"></div></p>', val)
        return h + notes_section


def merge_split_lists(h: str) -> str:
    """A page locator between two parts of one list splits it into two lists.
    Rejoin them and keep the locator, as an inline marker, in the next item."""
    pat = re.compile(r'</(ol|ul)>\s*((?:<div class="pagebreak"[^>]*></div>\s*)+)<\1(?: start="\d+")?>\s*<li>')

    def repl(m):
        spans = re.sub(r"<div ", "<span ", m.group(2).strip())
        spans = re.sub(r"</div>", "</span>", spans)
        spans = re.sub(r">\s+<", "><", spans)
        return f"<li>{spans}"
    prev = None
    while prev != h:
        prev, h = h, pat.sub(repl, h)
    return h


def strip_page_markers(h: str) -> str:
    """Remove the printed-page markers (kept in the master Markdown) from the reader's HTML."""
    h = re.sub(r'\s*<div class="pagebreak"[^>]*></div>\s*', "\n", h)
    h = re.sub(r'<span class="pagebreak"[^>]*></span>', "", h)
    h = re.sub(r"<p>\s*</p>", "", h)
    return h


REF_ITEM_HTML = re.compile(r'<li>(\s*(?:<p>)?\s*)<span class="ref-anchor" id="ref-(\d+)([a-z]?)(-\d+)?"></span>')


def number_references(h: str) -> str:
    """Show each reference's printed number, not the list's own count, so a gap in the
    numbering (a reference the source lost) can't shift every number after it.
    A lettered reference ("241a") shows its label in place of a list number."""
    def repl(m):
        lead, num, letter, dup = m.groups()
        rid = f"ref-{num}{letter}{dup or ''}"
        if letter:
            return (f'<li class="ref-lettered" value="{num}">{lead}<span class="ref-anchor" id="{rid}">'
                    f'</span><span class="ref-label">{num}{letter}.</span> ')
        return f'<li value="{num}">{lead}<span class="ref-anchor" id="{rid}"></span>'
    return REF_ITEM_HTML.sub(repl, h)


def link_citations(h: str, ref_heading_re: re.Pattern) -> tuple[str, int]:
    """Link <sup>N</sup> citations in the text to the reference anchored as ref-N."""
    ref_ids = {int(x) for x in re.findall(r'id="ref-(\d+)"', h)}
    if not ref_ids:
        return h, 0
    first_ref = h.find('class="ref-anchor"')
    refs_heading = max((m.start() for m in re.finditer(r"<h[1-6][^>]*>", h[:first_ref])), default=first_ref)
    head, tail = h[:refs_heading], h[refs_heading:]
    linked = [0]

    def sup(sm):
        inner = sm.group(1)
        if re.search(r"<a\b", inner):
            return sm.group(0)
        nums = re.findall(r"\d+", inner)
        if not nums or any(int(x) not in ref_ids for x in nums):
            return sm.group(0)
        out = []
        for part in re.split(r"(\d+)", inner):
            if part.isdigit():
                out.append(f'<a href="#ref-{part}" class="cite" aria-label="Reference {part}">{part}</a>')
                linked[0] += 1
            else:
                out.append(part)
        return f"<sup>{''.join(out)}</sup>"
    head = re.sub(r"<sup>(.*?)</sup>", sup, head, flags=re.S)
    return head + tail, linked[0]


# ── Checking the HTML ───────────────────────────────────────────────────────

class _Checker(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.issues: list[str] = []
        self.ids: dict[str, int] = {}
        self.headings: list[tuple[int, str]] = []
        self._h = None
        self._htext = []
        self._table_th = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids[a["id"]] = self.ids.get(a["id"], 0) + 1
        if tag == "img":
            if "alt" not in a:
                self.issues.append(f"image without alt attribute: {a.get('src')}")
            elif not a["alt"].strip() and a.get("role") != "presentation":
                self.issues.append(f"image with empty alt text: {a.get('src')}")
            elif a["alt"].startswith("TODO"):
                self.issues.append(f"image alt text still TODO: {a.get('src')}")
        if re.fullmatch(r"h[1-6]", tag):
            self._h, self._htext = int(tag[1]), []
        if tag == "table":
            self._table_th.append(False)
        if tag == "th" and self._table_th:
            self._table_th[-1] = True

    def handle_endtag(self, tag):
        if re.fullmatch(r"h[1-6]", tag) and self._h:
            self.headings.append((self._h, "".join(self._htext).strip()))
            self._h = None
        if tag == "table" and self._table_th:
            if not self._table_th.pop():
                self.issues.append("table without header cells")

    def handle_data(self, data):
        if self._h:
            self._htext.append(data)


def check_html(h: str) -> list[str]:
    c = _Checker()
    c.feed(h)
    issues = list(c.issues)
    dup = [i for i, n in c.ids.items() if n > 1]
    if dup:
        issues.append(f"duplicate ids: {', '.join(dup[:5])}")
    h1 = sum(1 for lvl, _ in c.headings if lvl == 1)
    if h1 != 1:
        issues.append(f"{h1} H1 headings (should be exactly 1)")
    prev = 0
    for lvl, text in c.headings:
        if prev and lvl > prev + 1:
            issues.append(f"heading skips a level (H{prev} → H{lvl}): '{text[:50]}'")
        prev = lvl
    return issues


# ── Navigation and search ───────────────────────────────────────────────────

def headings_of(h: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<h([1-6]) id="([^"]+)"[^>]*>(.*?)</h\1>', h, re.S):
        text = html.unescape(re.sub(r"<[^>]+>", "", m.group(3))).strip()
        out.append({"level": int(m.group(1)), "id": m.group(2), "text": text})
    return out


def search_records(h: str, book: dict, unit: Unit, entry_title: str) -> list[dict]:
    """One record per heading section, with the printed page where it starts."""
    parts = re.split(r'(<h[1-6] id="[^"]+"[^>]*>.*?</h[1-6]>)', h, flags=re.S)
    records, head_id, head_text = [], None, entry_title
    page = unit.printed_page
    for part in parts:
        hm = re.match(r'<h[1-6] id="([^"]+)"[^>]*>(.*?)</h[1-6]>', part, re.S)
        if hm:
            head_id = hm.group(1)
            head_text = html.unescape(re.sub(r"<[^>]+>", "", hm.group(2))).strip()
            continue
        start_page = page
        for pm in re.finditer(r'aria-label="Page ([^"]+)"', part):
            page = pm.group(1)
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", part, flags=re.S)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 20:
            continue
        rid = f"{book['id']}--{unit.id}--{head_id or 'top'}"
        records.append({
            "id": re.sub(r"[^A-Za-z0-9_-]", "_", rid),
            "book": book["id"],
            "bookTitle": book.get("title", ""),
            "entry": unit.id,
            "entryTitle": entry_title,
            "headingId": head_id,
            "headingText": head_text,
            "page": start_page,
            "text": text,
        })
    return records


# ── Images ──────────────────────────────────────────────────────────────────

def convert_images(src_dir: Path, dst_dir: Path, names: set[str]) -> dict:
    """Convert the images an entry uses to WebP (skipping ones already up to date)."""
    from PIL import Image
    dst_dir.mkdir(parents=True, exist_ok=True)
    result, wanted = {}, set()
    for name in sorted(names):
        src = src_dir / name
        if not src.exists():
            continue
        out = dst_dir / (Path(name).stem + ".webp")
        wanted.add(out.name)
        if not (out.exists() and out.stat().st_mtime >= src.stat().st_mtime):
            with Image.open(src) as im:
                if im.mode not in ("RGB", "RGBA", "L"):
                    im = im.convert("RGBA" if "A" in im.mode else "RGB")
                if im.width > MAX_IMAGE_WIDTH:
                    im = im.resize((MAX_IMAGE_WIDTH, round(im.height * MAX_IMAGE_WIDTH / im.width)))
                im.save(out, "WEBP", quality=WEBP_QUALITY, method=4)
        with Image.open(out) as im:
            result[name] = (out.name, im.width, im.height)
    for f in dst_dir.glob("*.webp"):
        if f.name not in wanted:
            f.unlink()
    return result


COVER_MAX = (320, 480)       # thumbnail size in pixels (shown at about 100 px wide: sharp on high-DPI screens)


def make_cover(spec, yaml_dir: Path, st, out_dir: Path) -> tuple[dict | None, str | None]:
    """book.cover in book.yaml -> out_dir/cover.webp. Returns ({src, width, height}, problem).

    spec: an image file ("source/cover.jpg"), a page of the book's PDF (1 = the
    first page of source.pdf, or of the first entry's PDF if the book is split),
    or {pdf: file, page: n} for a page of another PDF."""
    if spec in (None, "", False):
        (out_dir / "cover.webp").unlink(missing_ok=True)
        return None, None
    from PIL import Image
    pdf, page, image = None, None, None
    if isinstance(spec, bool):
        return None, "book.cover: give an image file or a PDF page number"
    book_pdf = st.source_pdf or (st.units[0].pdf if st.units else None)   # split book: the first entry's file
    if isinstance(spec, int):
        pdf, page = book_pdf, spec
    elif isinstance(spec, dict):
        pdf, page = spec.get("pdf") or book_pdf, int(spec.get("page") or 1)
        image = spec.get("image")
    elif str(spec).lower().endswith(".pdf"):
        pdf, page = str(spec), 1
    else:
        image = str(spec)
    try:
        if image:
            path = (yaml_dir / image) if not Path(image).is_absolute() else Path(image)
            if not path.exists():
                return None, f"book.cover: file not found: {path}"
            im = Image.open(path)
            im.load()
        else:
            if not pdf:
                return None, "book.cover: no PDF to take the cover page from"
            path = (yaml_dir / pdf) if not Path(str(pdf)).is_absolute() else Path(pdf)
            if not path.exists():
                return None, f"book.cover: PDF not found: {path}"
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(str(path))
            try:
                if not 1 <= page <= len(doc):
                    return None, f"book.cover: page {page} is outside {path.name} (1–{len(doc)})"
                pg = doc[page - 1]
                w, h = pg.get_size()
                scale = max(COVER_MAX[0] / w, COVER_MAX[1] / h) * 1.5
                im = pg.render(scale=scale).to_pil()
                pg.close()
            finally:
                doc.close()
    except Exception as err:  # noqa: BLE001
        return None, f"book.cover: couldn't make the cover ({err})"
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    im.thumbnail(COVER_MAX, Image.LANCZOS)
    out_dir.mkdir(parents=True, exist_ok=True)
    im.save(out_dir / "cover.webp", "WEBP", quality=85, method=4)
    return {"src": "cover.webp", "width": im.width, "height": im.height}, None


def install_reader(site: Path) -> None:
    """Copy the reader into the site, keeping a config.js made for the server."""
    src = Path(__file__).resolve().parent.parent / "reader"
    if not src.exists():
        return
    dst = site / "reader"
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file() and f.name != "config.js":
            shutil.copy2(f, dst / f.name)
        elif f.is_dir():                                   # images: logo and icons
            shutil.copytree(f, dst / f.name, dirs_exist_ok=True)


# ── Main ────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Step 4: build a book for the web reader")
    ap.add_argument("yaml", type=Path)
    ap.add_argument("--out", type=Path, help="Site folder (default: <project>/site)")
    ap.add_argument("--only", help="Comma-separated entry ids to rebuild")
    ap.add_argument("--exports", type=Path, help="Folder for the retrieval export (default: <project>/exports)")
    ap.add_argument("--lock-ids", action="store_true",
                    help="Lock this book's section ids from now on (books/<id>/section-ids.json)")
    args = ap.parse_args(argv)

    if not args.yaml.exists():
        print(f"File not found: {args.yaml}", file=sys.stderr)
        return 1
    st = load_structure(args.yaml)
    pdf_ok = not st.source_pdf or Path(st.source_pdf).exists()
    fill_and_check(st, use_pdf=pdf_ok)
    if st.errors:
        print_report(st)
        print("\nbook.yaml has errors — fix them (Step 1) first.")
        return 1
    import yaml as _yaml
    raw_yaml = _yaml.safe_load(args.yaml.read_text(encoding="utf-8")) or {}
    rules = load_rules(raw_yaml)
    ref_re = re.compile(rules["references_heading"], re.I)
    build_cfg = raw_yaml.get("build") or {}
    keep_page_markers = bool(build_cfg.get("page_markers", False))
    export_cfg = raw_yaml.get("export") or {}
    reader_url = export_cfg.get("reader_url") or retrieval.DEFAULT_READER_URL
    lock = retrieval.IdLock(args.yaml.parent / "section-ids.json", st.book["id"])
    lock_inputs: dict[str, list] = {}          # entry -> its sections, for --lock-ids
    missing: list[str] = []
    section_labels = {s.id: (f"Section {s.num}: {s.title}" if s.num else s.title) for s in st.sections}
    export_entries = []

    book = dict(st.book)
    book.setdefault("language", "en")
    project = args.yaml.resolve().parent.parent.parent
    site = (args.out or project / "site").resolve()
    out_root = site / "books" / book["id"]
    clean_root = args.yaml.parent / "work" / "clean"
    only = {x.strip() for x in args.only.split(",")} if args.only else None

    print(f"{book.get('title')}  [{book['id']}]")
    print(f"Output: {out_root}\n")

    entries, all_records, problems = [], [], 0
    fix_total = 0
    prev_manifest = {}
    if (out_root / "book.json").exists() and only:
        try:
            prev_manifest = {e["id"]: e for e in json.loads((out_root / "book.json").read_text(encoding="utf-8"))["entries"]}
        except Exception:  # noqa: BLE001
            prev_manifest = {}

    for u in st.units:
        md_file = clean_root / u.id / f"{u.id}.md"
        if not md_file.exists():
            print(f"{u.id:<12} no master Markdown yet (Step 3) — skipped")
            missing.append(u.id)
            continue
        if only and u.id not in only:
            if u.id in prev_manifest:
                entries.append(prev_manifest[u.id])
                try:
                    all_records.extend(r for r in json.loads((out_root / "search-index.json").read_text(encoding="utf-8"))
                                       if r["entry"] == u.id)
                except Exception:  # noqa: BLE001
                    pass
            continue
        text = md_file.read_text(encoding="utf-8")
        fixes = [i for i in check_markdown(text, rules) if i.level == "fix"]
        fix_total += len(fixes)

        used = set(Path(s).name for _, s in re.findall(r"!\[([^\]]*)\]\(([^)\s]+)\)", text))
        ch_dir = out_root / "chapters" / u.id
        images = convert_images(clean_root / u.id / "images", ch_dir / "images", used)

        conv = Converter(u, rules, images)
        h = conv.convert(text)
        h = merge_split_lists(h)
        h = number_references(h)
        h, cites = link_citations(h, ref_re)
        # chapter byline after the H1
        if u.authors:
            byline = '<p class="byline">' + html.escape(", ".join(u.authors)) + "</p>"
            h = re.sub(r"(</h1>)", r"\1" + byline, h, count=1)
        # retrieval export: sections read from this same HTML, with its page markers;
        # locked ids give reworded headings their published anchors back
        secs = retrieval.entry_sections(book, u, section_labels.get(u.section_id), h, reader_url, ref_re)
        lock_inputs[u.id] = [(s["anchor"], s["heading"], s["level"]) for s in secs if s["anchor"]]
        mapping = lock.apply(u.id, lock_inputs[u.id])
        h = retrieval.rewrite_anchors(h, mapping)
        for s in secs:
            if s["anchor"]:
                s["anchor"] = mapping.get(s["anchor"], s["anchor"])
        export_entries.append(secs)
        recs = search_records(h, book, u, u.title)     # reads printed pages from the markers
        if not keep_page_markers:
            h = strip_page_markers(h)
        lang = book.get("language", "en")
        content = f'<article class="entry entry-{u.kind}" lang="{html.escape(lang)}">\n{h}\n</article>\n'
        (ch_dir).mkdir(parents=True, exist_ok=True)
        (ch_dir / "content.html").write_text(content, encoding="utf-8")

        issues = check_html(content)
        problems += len(issues)
        heads = headings_of(h)
        start_label = u.printed_page
        end_label = printed_label(u, u.pdf_end) if u.pdf_end else None
        entries.append({
            "id": u.id, "kind": u.kind, "num": u.num, "title": u.title,
            "authors": u.authors, "section_id": u.section_id,
            "printed_pages": [start_label, end_label],
            "file": f"chapters/{u.id}/content.html",
            "headings": [x for x in heads if x["level"] in (2, 3, 4)],
            "figures": conv.counts["figures"], "tables": conv.counts["tables"],
            "images": conv.counts["images"], "citations_linked": cites,
        })
        all_records.extend(recs)
        status = "OK" if not issues and not fixes else f"{len(fixes)} to fix, {len(issues)} HTML issue(s)"
        print(f"{u.id:<12} {conv.counts['figures']:>3} figures, {conv.counts['tables']:>2} tables, "
              f"{cites:>3} citations linked, {len(recs):>3} search records — {status}")
        for i in issues[:5]:
            print(f"{'':<14}- {i}")

    if not entries:
        print("Nothing to build.")
        return 1

    # remove output for entries no longer in the book
    chapters_dir = out_root / "chapters"
    if chapters_dir.exists() and not only:
        keep = {e["id"] for e in entries}
        for d in chapters_dir.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d)

    cover, problem = make_cover(st.book.get("cover"), args.yaml.parent, st, out_root)
    book.pop("cover", None)
    if cover:
        book["cover"] = cover
    if problem:
        print(f"[WARN] {problem}")
    manifest = {
        "book": book,
        "sections": [{"id": s.id, "num": s.num, "title": s.title, "intro_id": s.intro_id,
                      "chapter_ids": s.chapter_ids} for s in st.sections],
        "entries": entries,
        "built_at": dt.datetime.now().isoformat(timespec="seconds"),
        "generator": f"novel-pipeline build {BUILD_VERSION}",
    }
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "book.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_root / "search-index.json").write_text(json.dumps(all_records, ensure_ascii=False), encoding="utf-8")

    install_reader(site)
    print(f"\n{len(entries)} entries, {len(all_records)} search records → {out_root}")

    # retrieval export (whole book only, so it's never partial)
    exports_dir = (args.exports or project / "exports").resolve() / book["id"]
    if lock.locked and not only:
        lock.retire_entries({u.id for u in st.units})
    newly_locked = False
    if args.lock_ids and lock.locked:
        print(f"Section ids are already locked ({lock.path}); --lock-ids has nothing to do.")
    elif args.lock_ids:
        # lock only a finished book: the ids are permanent once anything links to them
        why = []
        if only:
            why.append("this was a partial build (--only)")
        if missing:
            why.append(f"{len(missing)} entr{'y has' if len(missing) == 1 else 'ies have'} no master Markdown yet "
                       f"({', '.join(missing[:5])}{'…' if len(missing) > 5 else ''})")
        if fix_total or problems:
            why.append(f"the book isn't ready to publish ({fix_total} Fix item(s), {problems} HTML issue(s))")
        if why:
            print("Section ids NOT locked: " + "; ".join(why) + ". Lock them once the book is finished.")
        else:
            lock.create()
            for entry, current in lock_inputs.items():
                lock.apply(entry, current)
            lock.changes = []
            newly_locked = True
    lock.save()
    if only:
        print("Retrieval export not updated (it covers the whole book: run without --only).")
    else:
        tags_file = args.yaml.parent / "curriculum-tags.json"
        tags = retrieval.load_tags(tags_file)
        sec_rows, pas_rows = retrieval.build_records(book, export_entries, tags)
        known = {r["section_id"] for r in sec_rows}
        orphans = sorted(k for k in tags if k not in known)
        m = retrieval.write_export(exports_dir, book, sec_rows, pas_rows, lock.locked, lock.changes, orphans)
        print(f"Retrieval export: {m['section_count']} sections, {m['passage_count']} passages → {exports_dir}")
        if newly_locked:
            print(f"  Section ids locked: {m['section_count']} sections → {lock.path}")
        elif not lock.locked:
            print("  Section ids are not locked yet. Once this book is finished, run with --lock-ids.")
        for c in lock.changes[:25]:
            print(f"  {c}")
        if len(lock.changes) > 25:
            print(f"  … and {len(lock.changes) - 25} more (see {exports_dir / 'manifest.json'})")
        if orphans:
            print(f"  {len(orphans)} curriculum tag(s) point at sections that no longer exist — "
                  f"see curriculum_tags_without_section in the export manifest")
    print(f"Reader: {site / 'reader'}  (open reader/index.html?book={book['id']} through a web server)")
    # Step 5: the library lists every book in the site, so refresh it after each build
    try:
        import library
        library.build_library(site)
    except Exception as err:  # noqa: BLE001 — the book itself built fine
        print(f"Library page not updated: {err}. Run: python pipeline/library.py --site {site}")
    if fix_total or problems:
        print(f"NOT READY TO PUBLISH: {fix_total} Fix item(s) from Step 3 and {problems} HTML issue(s). "
              f"Run clean.py --check and fix them before deploying.")
        return 2
    print("Ready to publish: no Fix items and no HTML issues.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
