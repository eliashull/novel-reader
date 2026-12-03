#!/usr/bin/env python3
"""
clean.py — Step 3: turn marker's raw Markdown into the book's master Markdown.

For each entry converted in Step 2 this applies the book's cleanup rules
(book.yaml, section `clean:`) and writes

    books/<book-id>/work/clean/<entry-id>/<entry-id>.md   master Markdown
    books/<book-id>/work/clean/<entry-id>/images/         images it uses
    books/<book-id>/work/clean/review.md                  what to check by hand
    books/<book-id>/work/clean/manifest.json              summary for Step 4

The cleanup is about structure as much as tidiness, because the reader must
meet WCAG 2.1 AA and most content accessibility comes from here:

  * headings get correct, consistent levels, with the chapter title as the only H1
  * paragraphs, captions and lists split by page breaks are rejoined
  * page breaks become page locators carrying the printed page number
  * images are grouped with their captions into figures and given alt text
  * tables get captions, header cells and print hyphenation removed
  * reference lists become numbered lists; chapter epigraphs become quotes

Then an accessibility check reports anything that still needs a person.

The master Markdown is what you review and edit by hand. Edits are protected
the same way as in Step 2: they're never overwritten unless you use --force,
and a backup is kept.

Usage:
    python pipeline/clean.py books/<book-id>/book.yaml                # clean everything converted
    python pipeline/clean.py books/<book-id>/book.yaml --only ch01
    python pipeline/clean.py books/<book-id>/book.yaml --check        # re-check after hand edits
    python pipeline/clean.py books/<book-id>/book.yaml --only ch01 --force

See docs/03-cleanup.md.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structure import Unit, resolve, print_report, to_roman  # noqa: E402
from convert import sha256_text  # noqa: E402

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

CLEANER_VERSION = 3

DEFAULT_RULES = {
    "chapter_title": "book_yaml",      # "book_yaml": H1 text from book.yaml; "first_heading": keep marker's text
    "headings": [],                    # list of {match|caps|from -> level|text}; first match wins
    "fix_level_jumps": True,
    "remove_lines": [
        r"^\d+[-–.]\d+[A-Za-z]{0,2}(?:\s*,?\s*\d+(?:[-–.]\d*)?[A-Za-z]{0,2})*$",   # figure labels: 1-7B, 2-12B 2-12C
        r"^[A-H]$",                    # single panel letters
    ],
    "figure_caption": r"^(?:\*\*)?(?:Figure|Fig\.)\s+(\d+[-–.]\d+)",
    "table_caption": r"^(?:\*\*)?Table\s+(\d+[-–.]\d+)",
    "references_heading": r"^(references|bibliography|suggested readings?|further reading)$",
    "epigraphs": True,
    "drop_blank_images": True,
    "table_cell_breaks": "space",      # "space" or "keep" for <br/> inside table cells
    "drop_sections": [],               # heading patterns whose section is removed (e.g. '^contents$')
    "join_column_breaks": True,        # rejoin words/sentences split by column breaks
    "panel_captions": True,            # merge "A: …" panel captions into their figure's caption
    "footnotes": False,                # turn page-bottom footnotes into linked Markdown footnotes
    "footnotes_at": "paragraph",       # where notes go: "paragraph" (after the one citing them) or "end"
    "portrait_captions": True,         # "Name 1857-1927" next to an image becomes its caption
    "simple_math": True,               # convert simple LaTeX ($10^{-4}$, $\\pm$) to text and <sup>/<sub>
    "merge_table_continuations": True, # join a table split across pages back into one table
    "drop_repeated_title": True,
    "join_reference_continuations": True,  # rejoin reference entries split by a column, page or plate       # remove a heading that repeats the chapter title ("CHAPTER 15 …")
}

IMAGE_LINE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
PAGE_LINE = re.compile(r"^\{(\d+)\}-{10,}\s*$")
HEADING_LINE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
LIST_LINE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
SENTENCE_END = re.compile(r"""[.!?:;"”’')\]]\s*(?:<sup>[^<]*</sup>)?\s*$""")


# ── Blocks ──────────────────────────────────────────────────────────────────

@dataclass
class Block:
    kind: str                  # text | heading | images | page | table | list | quote | figure
    text: str = ""             # text, heading text, raw table/list
    level: int = 0             # heading level
    raw_level: int = 0
    images: list = field(default_factory=list)     # [(alt, src)]
    page: int | None = None    # 0-based PDF page index for page blocks
    caption: str = ""          # figure caption
    fig_label: str = ""        # e.g. "1-7"
    inline_pages: list = field(default_factory=list)   # page markers merged into text
    labels: dict = field(default_factory=dict)         # image line index -> figure number printed beside it


def parse_blocks(md: str) -> list[Block]:
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[Block] = []
    for chunk in re.split(r"\n\s*\n", md):
        chunk = chunk.strip("\n")
        if not chunk.strip():
            continue
        lines = chunk.split("\n")
        first = lines[0].strip()
        if len(lines) == 1 and PAGE_LINE.match(first):
            blocks.append(Block("page", page=int(PAGE_LINE.match(first).group(1))))
        elif len(lines) == 1 and HEADING_LINE.match(first):
            m = HEADING_LINE.match(first)
            blocks.append(Block("heading", text=m.group(2), level=len(m.group(1)),
                                raw_level=len(m.group(1))))
        elif all(IMAGE_LINE.match(l.strip()) for l in lines):
            blocks.append(Block("images", images=[IMAGE_LINE.match(l.strip()).groups() for l in lines]))
        elif first.startswith("<table") or (first.startswith("|") and first.endswith("|")):
            blocks.append(Block("table", text=chunk))
        elif all(LIST_LINE.match(l) or l.startswith(("  ", "\t")) for l in lines):
            blocks.append(Block("list", text=chunk))
        elif first.startswith(">"):
            blocks.append(Block("quote", text=chunk))
        else:
            blocks.append(Block("text", text=chunk))
    return blocks


def words(text: str) -> int:
    return len(re.findall(r"[A-Za-zÀ-ÿ0-9]+", re.sub(r"<[^>]+>", " ", text)))


def is_caps(text: str) -> bool:
    letters = re.findall(r"[A-Za-zÀ-ÿ]", re.sub(r"<[^>]+>", "", text))
    return len(letters) >= 3 and all(c.isupper() for c in letters)


def strip_emphasis(text: str) -> str:
    t = text.strip()
    for mark in ("**", "__", "*", "_"):
        if t.startswith(mark) and t.endswith(mark) and len(t) > 2 * len(mark):
            t = t[len(mark):-len(mark)].strip()
    return t


def is_short_fragment(b: Block) -> bool:
    """Short line that isn't a sentence — typical of text read from inside a figure."""
    if b.kind == "heading":
        return words(b.text) <= 8 and (is_caps(b.text) or words(b.text) <= 3)
    if b.kind != "text" or "\n" in b.text.strip() and words(b.text) > 25:
        return False
    return words(b.text) <= 12 and not SENTENCE_END.search(b.text.strip())


# ── Page numbers ────────────────────────────────────────────────────────────

ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def from_roman(s: str) -> int | None:
    s = s.lower()
    if not s or any(c not in ROMAN for c in s):
        return None
    total = 0
    for i, c in enumerate(s):
        v = ROMAN[c]
        total += -v if i + 1 < len(s) and ROMAN[s[i + 1]] > v else v
    return total


def printed_label(unit: Unit, pdf_page: int) -> str | None:
    """Printed page number of a PDF page in this entry, from the entry's printed_page."""
    if not unit.printed_page or unit.pdf_start is None:
        return None
    delta = pdf_page - unit.pdf_start
    p = unit.printed_page.strip()
    if p.isdigit():
        return str(int(p) + delta)
    r = from_roman(p)
    if r is not None:
        out = to_roman(r + delta)
        return out.lower() if p.islower() else out
    return p if delta == 0 else None


def page_locator(unit: Unit, page_index: int, inline: bool) -> str:
    pdf_page = page_index + 1
    label = printed_label(unit, pdf_page)
    tag = "span" if inline else "div"
    if label:
        safe = re.sub(r"[^A-Za-z0-9-]", "-", label)
        return (f'<{tag} class="pagebreak" id="page-{safe}" role="doc-pagebreak" '
                f'aria-label="Page {label}" data-pdf-page="{pdf_page}"></{tag}>')
    return f'<{tag} class="pagebreak" data-pdf-page="{pdf_page}" aria-hidden="true"></{tag}>'


# ── Cleanup passes ──────────────────────────────────────────────────────────

class Notes:
    def __init__(self):
        self.items: list[str] = []

    def add(self, msg: str):
        self.items.append(msg)


# one or more printed figure numbers on a line: "2-22A", "2-12B 2-12C", "3-41A 3" (truncated)
FIG_LABEL = re.compile(r"^(\d+)[-–.](\d+)[A-Za-z]{0,2}(?:\s*,?\s*\d+(?:[-–.]\d*)?[A-Za-z]{0,2})*$")


def _label_text(b: Block) -> str | None:
    if b.kind not in ("text", "heading"):
        return None
    t = re.sub(r"[*_]", "", b.text).strip()
    m = FIG_LABEL.match(t)
    return f"{m.group(1)}-{m.group(2)}" if m else None


def pass_extract_labels(blocks, notes):
    """Remember the figure number printed beside each image ('2-22A' -> 2-22).
    marker usually puts it in the block right after the image."""
    used, n = set(), 0
    for i, b in enumerate(blocks):
        if b.kind != "images":
            continue
        for k in (i + 1, i - 1):
            if 0 <= k < len(blocks) and k not in used:
                lab = _label_text(blocks[k])
                if lab:
                    b.labels = {j: lab for j in range(len(b.images))}
                    used.add(k)
                    n += len(b.images)
                    break
    # images from an earlier build named by figure ("fig-20-1.webp", "fig-20-1-2.webp")
    named = 0
    for b in blocks:
        if b.kind != "images":
            continue
        for j, (_, src) in enumerate(b.images):
            m = FIG_FILE.search(src)
            if m and j not in b.labels:
                b.labels[j] = f"{m.group(1)}-{m.group(2)}"
                named += 1
    if n:
        notes.add(f"found printed figure numbers beside {n} image(s)")
    if named:
        notes.add(f"read the figure number of {named} image(s) from their file names")
    return blocks


FIG_FILE = re.compile(r"(?:^|/)fig-(\d+)-(\d+)(?:-\d+)?\.\w+$", re.I)


def pass_caption_headings(blocks, rules, notes):
    """Figure/table captions that marker read as headings go back to being text,
    and bold markers inside headings are removed."""
    cap = re.compile(rules["figure_caption"], re.I)
    tab = re.compile(rules["table_caption"], re.I)
    n = 0
    for b in blocks:
        if b.kind != "heading":
            continue
        b.text = re.sub(r"\*\*|__", "", b.text).strip()
        if cap.match(b.text) or tab.match(b.text):
            b.kind = "text"
            n += 1
    if n:
        notes.add(f"turned {n} caption(s) read as headings back into captions")
    return blocks


def pass_drop_sections(blocks, rules, notes):
    """Remove a heading and everything under it until the next heading, for
    headings matching clean.drop_sections (e.g. a chapter's own contents list)."""
    pats = [re.compile(p, re.I) for p in rules["drop_sections"]]
    if not pats:
        return blocks
    def contents_like(html):
        rows = [" ".join(re.sub(r"<[^>]+>", " ", r).split()) for r in re.findall(r"<tr\b.*?</tr>", html, re.S)]
        rows = [r for r in rows if r]
        # entries end in a page number or start with outline numbering ("5.", "(b)", "D.", "IV.")
        hits = sum(1 for r in rows if re.search(r"\b\d{1,4}$", r)
                   or re.match(r"^(\(?[a-z0-9]{1,3}\)|[A-Z]\.|[IVX]+\.|\d{1,2}\.)\s", r))
        return bool(rows) and hits >= 0.5 * len(rows)

    out, dropping, n = [], False, 0
    after_dropped_table = False
    for b in blocks:
        if b.kind == "table" and after_dropped_table and contents_like(b.text):
            n += 1
            continue                     # the same contents list, continued on the next page
        if b.kind != "page":
            after_dropped_table = False
        if b.kind == "table" and not dropping:
            m = re.search(r"<t[dh][^>]*>(.*?)</t[dh]>", b.text, re.S)
            first_cell = re.sub(r"<[^>]+>|[*_]", "", m.group(1)).strip() if m else ""
            if first_cell and any(p.search(first_cell) for p in pats):
                n += 1
                after_dropped_table = True
                continue
        if b.kind == "heading":
            text = re.sub(r"[*_]", "", b.text).strip()
            dropping = any(p.search(text) for p in pats)
            if dropping:
                n += 1
                continue
        if dropping and b.kind != "page":      # keep page locators
            continue
        out.append(b)
    if n:
        notes.add(f"removed {n} section(s) matching drop_sections")
    return out


def pass_join_column_breaks(blocks, rules, notes, caption_re):
    """Rejoin text split where a column (not a page) ended: a word hyphenated
    across the break, or a sentence continuing in lowercase. Figures, captions
    and images that marker placed in between are skipped over."""
    if not rules["join_column_breaks"]:
        return blocks
    panel = re.compile(r"^\**[A-H]\**\s*[:.]\**\s")
    joined, i = 0, 0
    while i < len(blocks):
        a = blocks[i]
        if a.kind != "text" or caption_re.match(a.text) or panel.match(a.text):
            i += 1
            continue
        k = i + 1
        while k < len(blocks) and (blocks[k].kind in ("images", "page", "figure") or
                                   (blocks[k].kind == "text" and
                                    (caption_re.match(blocks[k].text) or panel.match(blocks[k].text)))):
            k += 1
        if k >= len(blocks) or blocks[k].kind != "text":
            i += 1
            continue
        b = blocks[k]
        pa, nb = a.text.rstrip(), b.text.lstrip()
        # ignore citation marks after the last word: "et al.<sup>60</sup>", "et al. $^{60}$"
        core = re.sub(r"(\s*(\$\^\{[^}]*\}\$|<sup>[^<]*</sup>|\^\d+|\[\^\d+\]))+$", "", pa).rstrip()
        hyphen = bool(re.search(r"[a-z]-$", pa)) and bool(re.match(r"[a-z]", nb))
        sentence = (not SENTENCE_END.search(core) and bool(re.match(r"[a-z]", nb))
                    and words(pa) >= 6)
        if hyphen or sentence:
            if hyphen:
                a.text = pa[:-1] + nb
            else:
                a.text = pa + " " + nb
            a.inline_pages.extend(b.inline_pages and [(-1, pg) for _, pg in b.inline_pages] or [])
            del blocks[k]
            joined += 1
            continue                      # the same block may continue again
        i += 1
    if joined:
        notes.add(f"rejoined {joined} paragraph(s) split by column breaks")
    return blocks


def pass_panel_captions(blocks, rules, notes):
    """Fold panel captions ("A: …", "**B:** …") next to a figure into its caption,
    in letter order."""
    if not rules["panel_captions"]:
        return blocks
    panel = re.compile(r"^\**([A-H])\**\s*[:.]\**\s*(.*)$", re.S)
    out, merged = [], 0
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind == "figure":
            found, k = [], i + 1
            while k < len(blocks) and (blocks[k].kind == "page" or
                                       (blocks[k].kind == "text" and panel.match(blocks[k].text.strip()))):
                if blocks[k].kind == "text":
                    m = panel.match(blocks[k].text.strip())
                    found.append((m.group(1), m.group(2).strip()))
                k += 1
            if found:
                pages = [x for x in blocks[i + 1:k] if x.kind == "page"]
                found.sort(key=lambda x: x[0])
                b.caption = b.caption.rstrip() + "\n" + "\n".join(f"{l}: {t}" for l, t in found)
                merged += len(found)
                out.append(b)
                out.extend(pages)
                i = k
                continue
        out.append(b)
        i += 1
    if merged:
        notes.add(f"moved {merged} panel caption(s) into their figures")
    return out


FN_SUP_START = re.compile(r"^<sup>\s*(\d{1,3})\s*\.?\s*</sup>\s*(\S.*)$", re.S)
FN_LONE = re.compile(r"^(\d{1,3})\.\s+(\S.*)$", re.S)


def _numbered(b) -> bool:
    return b is not None and b.kind in ("list", "text") and bool(re.match(r"^\s*\d+[.)]\s", b.text))


def pass_footnotes(blocks, rules, notes, review):
    """Footnotes printed at page bottoms ("<sup>3.</sup> text" or a lone "3. text")
    interrupt the text they sit in. Take each one out of the text, turn its marker
    into "[^3]", and keep the note as a Markdown footnote ("[^3]: text"), which
    place_footnotes() puts back after the paragraph citing it (or at the end).
    Returns (blocks, {number: note text}, {number: blocks printed just before the note})."""
    if not rules["footnotes"]:
        return blocks, {}, {}
    found, last_n = [], 0
    for i, b in enumerate(blocks):
        if b.kind not in ("text", "list"):
            continue
        t = b.text.strip()
        m = FN_SUP_START.match(t)
        if m:
            n = int(m.group(1))
        else:
            m = FN_LONE.match(t) if "\n" not in t else None
            if not m:
                continue
            n = int(m.group(1))
            prev = next((x for x in reversed(blocks[:i]) if x.kind != "page"), None)
            nxt = next((x for x in blocks[i + 1:] if x.kind != "page"), None)
            # a real numbered list has neighbours; footnotes are numbered in order through the chapter
            if _numbered(prev) or _numbered(nxt) or n <= last_n or words(m.group(2)) < 5:
                continue
        if any(n == x[1] for x in found):
            review.append((t[:50], f"footnote {n} appears twice in this chapter — check which is right"))
            continue
        found.append((i, n, " ".join(m.group(2).split())))
        last_n = max(last_n, n)
    if not found:
        return blocks, {}, {}

    sup_pat = lambda n: re.compile(rf"<sup>\s*{n}\s*</sup>|\$\^\{{?{n}\}}?\$")  # noqa: E731
    # digits right after a word or sentence punctuation; not after ":" or "]" (page numbers in citations)
    plain_pat = lambda n: re.compile(rf"(?<=[a-z.,;)\"”’!?]){n}(?!\d)(?=[\s.,;:)\]]|$)")  # noqa: E731
    cap_re = re.compile(rules["figure_caption"], re.I)
    tab_re = re.compile(rules["table_caption"], re.I)
    floor = -1          # markers come in order: search after the previous one
    linked, lost = 0, []
    note_idx = {i for i, _, _ in found}
    for i, n, body in found:
        hit = None
        for j in range(i - 1, max(floor, i - 80), -1):
            b = blocks[j]
            if j in note_idx or b.kind not in ("text", "list", "quote"):
                continue
            if cap_re.match(b.text.strip()) or tab_re.match(b.text.strip()):
                continue                       # captions cite sources by volume and page
            for pat in (sup_pat(n), plain_pat(n)):
                ms = list(pat.finditer(b.text))
                if ms:
                    hit = (j, ms[-1])
                    break
            if hit:
                break
        if hit:
            j, mm = hit
            b = blocks[j]
            b.text = b.text[:mm.start()] + f"[^{n}]" + b.text[mm.end():]
            floor = j - 1
            linked += 1
        else:
            lost.append(n)                     # the checker lists these until a marker is added
    # where each note was printed: the blocks just before it, nearest first (a note whose
    # marker wasn't found stays here, so the reviewer finds it near its page)
    printed_after = {n: [blocks[k] for k in range(i - 1, max(-1, i - 12), -1)
                         if k not in note_idx and blocks[k].kind != "page"] for i, n, _ in found}
    blocks = [b for k, b in enumerate(blocks) if k not in note_idx]
    where = "to the end of the chapter" if rules["footnotes_at"] == "end" else "after the paragraph citing each"
    notes.add(f"moved {len(found)} footnote(s) {where}; linked {linked}"
              + (f", {len(lost)} marker(s) not found" if lost else ""))
    return blocks, {n: body for _, n, body in found}, printed_after


def place_footnotes(blocks, footnotes: dict, printed_after: dict, at: str) -> list:
    """Add the "[^N]: text" definitions: after the block that cites each note
    (footnotes_at: paragraph), or all at the end of the chapter (footnotes_at: end).
    A note whose marker wasn't found stays where it was printed."""
    defs = {n: Block("text", text=f"[^{n}]: {t}") for n, t in footnotes.items()}
    if at == "end":
        return blocks + [defs[n] for n in sorted(defs)]
    pos = {id(b): k for k, b in enumerate(blocks)}
    after: dict[int, list] = {}
    for n in sorted(defs):
        ref = re.compile(rf"\[\^{n}\](?!:)")
        k = next((k for k, b in enumerate(blocks)
                  if b.kind in ("text", "list", "quote", "table") and ref.search(b.text)), None)
        if k is None:
            k = next((pos[id(b)] for b in printed_after.get(n, []) if id(b) in pos), len(blocks) - 1)
        after.setdefault(k, []).append(defs[n])
    out = []
    for k, b in enumerate(blocks):
        out.append(b)
        out.extend(after.get(k, []))
    if not blocks:
        out.extend(after.get(-1, []))
    return out


PORTRAIT = re.compile(r"^(?P<title>\((?:Sir|Dame|Lord|Lady|Dr\.?|Prof\.?|Baron|Count)\)\s*)?"
                      r"(?P<name>[A-ZÀ-Þ][^\d\n<>|]{2,90}?)[\s,;(]+(?P<y1>\d{3,4})\s*[-–—]\s*"
                      r"(?P<y2>\d{3,4})\)?\.?$")


def dt_year() -> int:
    import datetime
    return datetime.date.today().year


def pass_portraits(blocks, rules, notes):
    """A portrait printed with a name and life dates ("William John Adie 1886-1935")
    next to it: use that line as the image's caption and alt text."""
    if not rules["portrait_captions"]:
        return blocks
    used, n = set(), 0
    for i, b in enumerate(blocks):
        if b.kind != "images" or len(b.images) != 1:
            continue
        for step in (1, -1):
            k = i + step
            while 0 <= k < len(blocks) and blocks[k].kind == "page":
                k += step
            if not (0 <= k < len(blocks)) or k in used:
                continue
            c = blocks[k]
            line = strip_emphasis(c.text.strip()) if c.kind in ("text", "heading") else ""
            m = PORTRAIT.match(line) if "\n" not in line else None
            if m and int(m.group("y1")) < int(m.group("y2")) <= dt_year():
                name = m.group("name").strip(" ,;(")
                if m.group("title"):
                    name = m.group("title").strip(" ()") + " " + name
                b.kind = "figure"
                b.images = [(f"Portrait of {name} ({m.group('y1')}–{m.group('y2')})", b.images[0][1])]
                b.caption = line
                used.add(k)
                n += 1
                break
    if n:
        notes.add(f"captioned {n} portrait(s) from their name and dates")
    return [b for k, b in enumerate(blocks) if k not in used]


# ── Reference lists: rejoin entries split by a column, page or plate ────────

REF_ITEM = re.compile(r"^(?:[-*+]|\d{1,4}[.)])\s+")


def _entry_start(text: str) -> bool:
    """Does this look like the start of a reference ("Smith,J (1950) …", "* Pak,C & …",
    "Hoyt WF, Beeston D. …") rather than the middle of one?"""
    if re.match(r"^\d{1,4}[.)]\s", text.strip()):
        return True                                   # a numbered reference: OCR doesn't invent numbers
    t = REF_ITEM.sub("", text.strip(), count=1)
    if re.search(r"\(\d{4}", t[:90]):
        return True
    if re.match(r"^[A-ZÀ-Þ][\w'’\-]+(?:\s[A-Za-zÀ-Þ][\w'’\-]+){0,2}\s[A-Z]{1,3}[.,;]", t):
        return True                                   # Vancouver style: "Brodsky MC. …", "Roessmann U. …"
    toks = t.split()
    if toks and len(toks[0]) <= 3 and "," not in toks[0]:
        toks = toks[1:]                               # a code in front: "*", "+V", "c/", "Ma/"
    return any(re.match(r"^[A-ZÀ-Þ\[][\w'’.\-\[\]]*,", tok) for tok in toks[:2])


def _reference_list(items: list[str]) -> bool:
    """A list that's mostly references (at least 8 items, 80% starting like one)."""
    return len(items) >= 8 and sum(map(_entry_start, items)) >= 0.8 * len(items)


def _items(text: str) -> list[str]:
    """Split a Markdown list into items (an item's wrapped lines stay with it)."""
    return re.split(r"\n(?=(?:[-*+]|\d{1,4}[.)])\s)", text.strip("\n"))


PAGE_SENTINEL = re.compile("\x00PG(\\d+)\x00")


def _sentinel(page: int) -> str:
    return f"\x00PG{page}\x00"


def _embed_pages(b) -> None:
    """Write a block's page locators into its text as markers, so text can be edited freely."""
    pre = "".join(_sentinel(pg) for pos, pg in b.inline_pages if pos == -1)
    text = b.text
    for pos, pg in sorted((p for p in b.inline_pages if p[0] >= 0), reverse=True):
        text = text[:pos] + _sentinel(pg) + text[pos:]
    b.text = text
    b.inline_pages = [(-1, int(m.group(1))) for m in PAGE_SENTINEL.finditer(pre)]


def _extract_pages(b) -> None:
    out, pages, last = [], [], 0
    for m in PAGE_SENTINEL.finditer(b.text):
        out.append(b.text[last:m.start()])
        pages.append((sum(map(len, out)), int(m.group(1))))
        last = m.end()
    out.append(b.text[last:])
    b.text = "".join(out)
    b.inline_pages = [p for p in b.inline_pages if p[0] == -1] + pages


def _glue(a: str, b: str) -> tuple[str, int]:
    """Join the end of one item to its continuation (page markers may sit between)."""
    a = a.rstrip()
    b = REF_ITEM.sub("", b.strip(), count=1)
    m = re.match(r"((?:\x00PG\d+\x00)*)(.*)$", b, re.S)
    pages, rest = m.group(1), m.group(2)
    if re.search(r"[a-zß-ÿ]-$", a) and re.match(r"[a-zß-ÿ]", rest):
        return a[:-1] + pages + rest, len(a) - 1      # "semper-" + "virens" -> "sempervirens"
    return a + " " + pages + rest, len(a) + 1


def pass_reference_continuations(blocks, rules, notes):
    """In a reference list, a column or page break (or a plate of illustrations) can
    split an entry: its second half becomes a new list item ("- electronic device
    for …") or a stray paragraph ("37:161-180. [20 cases …]"). Join it back to the
    entry it continues. Only for lists that are mostly references, and never after
    an entry that ends in "]" (a complete annotation)."""
    if not rules["join_reference_continuations"]:
        return blocks
    all_items = [it for b in blocks if b.kind == "list" for it in _items(b.text)]
    whole_entry = len(all_items) >= 20 and sum(map(_entry_start, all_items)) >= 0.8 * len(all_items)

    def is_refs(b) -> bool:                            # a reference list, or part of a bibliography
        items = _items(bare(b.text))
        if _reference_list(items):
            return True
        return whole_entry and sum(map(_entry_start, items)) >= 0.8 * len(items)

    def bare(t: str) -> str:
        return PAGE_SENTINEL.sub("", t)

    def complete(item: str) -> bool:
        """Ends like a whole reference: an annotation "…]", or a year or pages ("Mosby, 1994.")."""
        t = bare(item).rstrip(" *_")
        return t.endswith("]") or bool(re.search(r"(?:\b1[5-9]\d\d|\b20\d\d|\d+\s*[–-]\s*\d+)\.$", t))

    def open_bracket(item: str) -> bool:              # "[According to … in Rouen, 1588," continues
        return item.count("[") > item.count("]")

    def continues(prev: str, nxt: str) -> bool:
        prev, nxt = bare(prev), bare(nxt)
        if _entry_start(nxt):
            # an unclosed "[" means the annotation runs on ("Frankfurt, 1591, …"), unless
            # this is plainly a new entry with its year: OCR sometimes drops a "]"
            return open_bracket(prev) and not re.search(r"\(\d{4}", REF_ITEM.sub("", nxt.strip(), count=1)[:90])
        return not complete(prev)

    for b in blocks:
        if b.kind in ("list", "text"):
            _embed_pages(b)
    joined = 0
    # 1. inside one list
    for b in blocks:
        if b.kind != "list" or not is_refs(b):
            continue
        items = _items(b.text)
        out = []
        for it in items:
            if out and continues(out[-1], it):
                out[-1], _ = _glue(out[-1], it)
                joined += 1
            else:
                out.append(it)
        if len(out) < len(items):
            b.text = "\n".join(out)

    # 2. across a page break or plate: the next list (or a stray paragraph) starts mid-entry
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind != "list" or not is_refs(b):
            i += 1
            continue
        k = i + 1
        while k < len(blocks) and blocks[k].kind in ("page", "images", "figure"):
            k += 1
        if k >= len(blocks) or blocks[k].kind not in ("list", "text"):
            i += 1
            continue
        nxt = blocks[k]
        first = _items(nxt.text)[0] if nxt.kind == "list" else nxt.text.strip()
        first_bare = bare(first)
        items = _items(b.text)
        # a stray paragraph only counts after a page or plate, and only if it reads like
        # the end of a citation ("37:161-180. [20 cases …]"), not like ordinary text
        stray_ok = nxt.kind == "list" or ("\n" not in first_bare and words(first_bare) <= 80 and (
            re.match(r"[a-zß-ÿ]", first_bare) or open_bracket(items[-1])
            or (k > i + 1 and (re.match(r"[0-9\[(]", first_bare) or re.search(r"\d+\s*:\s*\d+", first_bare)))))
        if not continues(items[-1], first) or not stray_ok:
            i += 1
            continue
        head = "\n".join(items[:-1])
        pages = "".join(_sentinel(pg) for _, pg in nxt.inline_pages if _ == -1)
        pages = "".join(_sentinel(x.page) for x in blocks[i + 1:k] if x.kind == "page") + pages
        nxt.inline_pages = [p for p in nxt.inline_pages if p[0] != -1]
        glued, _pos = _glue(items[-1], pages + REF_ITEM.sub("", first.strip(), count=1))
        b.text = (head + "\n" if head else "") + glued
        rest = _items(nxt.text)[1:] if nxt.kind == "list" else []
        between = [x for x in blocks[i + 1:k] if x.kind != "page"]
        if rest:
            nxt.text = "\n".join(rest)
            blocks[i + 1:k + 1] = between + [nxt]
        else:
            blocks[i + 1:k + 1] = between
        joined += 1
        # stay on this list: the next block may continue it again
    for b in blocks:
        if b.kind in ("list", "text"):
            _extract_pages(b)
    if joined:
        notes.add(f"rejoined {joined} reference(s) split by a column, page or plate")
    return blocks


LATEX_SYMBOLS = {
    r"\pm": "±", r"\mp": "∓", r"\times": "×", r"\div": "÷", r"\cdot": "·", r"\mu": "μ", r"\alpha": "α",
    r"\beta": "β", r"\gamma": "γ", r"\delta": "δ", r"\Delta": "Δ", r"\epsilon": "ε", r"\theta": "θ",
    r"\lambda": "λ", r"\pi": "π", r"\sigma": "σ", r"\Sigma": "Σ", r"\tau": "τ", r"\phi": "φ", r"\omega": "ω",
    r"\Omega": "Ω", r"\leq": "≤", r"\le": "≤", r"\geq": "≥", r"\ge": "≥", r"\neq": "≠", r"\ne": "≠",
    r"\approx": "≈", r"\sim": "~", r"\infty": "∞", r"\leftrightarrow": "↔", r"\rightarrow": "→",
    r"\leftarrow": "←", r"\to": "→", r"\uparrow": "↑", r"\downarrow": "↓", r"\%": "%", r"\prime": "′",
    r"\,": " ", r"\;": " ", r"\:": " ", r"\ ": " ", r"\quad": " ", r"\cdots": "…", r"\ldots": "…",
}


def latex_to_html(src: str) -> str | None:
    """Simple LaTeX (what OCR writes for exponents and symbols) as text with
    <sup>/<sub>. Returns None for anything it can't convert faithfully."""
    s = src.strip()
    s = re.sub(r"\^\{?\\circ\}?", "°", s)
    s = re.sub(r"\\(?:mathrm|text|textrm|mathit|mathbf|operatorname)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"\1/\2", s)
    for k in sorted(LATEX_SYMBOLS, key=len, reverse=True):
        s = re.sub(re.escape(k) + r"(?![A-Za-z])", LATEX_SYMBOLS[k], s)
    sup = lambda m: "<sup>" + re.sub(r"^-", "−", m.group(1).strip()) + "</sup>"  # noqa: E731
    s = re.sub(r"\^\{([^{}]*)\}", sup, s)
    s = re.sub(r"\^([^\s{}^_])", sup, s)
    s = re.sub(r"_\{([^{}]*)\}", r"<sub>\1</sub>", s)
    s = re.sub(r"_([A-Za-z0-9])", r"<sub>\1</sub>", s)
    if re.search(r"[\\{}^_$]", s):
        return None
    return re.sub(r"\s+", " ", s).strip()


INLINE_MATH = re.compile(r"[ \t]*\$\s*([^$\n]{1,120}?)\s*\$[ \t]*")


def convert_simple_math(text: str) -> tuple[str, int]:
    n = [0]

    def repl(m):
        body = m.group(1)
        if not re.search(r"[\\^_]", body):        # "$5 and $10" is money, not math
            return m.group(0)
        out = latex_to_html(body)
        if out is None:
            return m.group(0)
        n[0] += 1
        whole, src = m.group(0), m.string
        after = src[m.end()] if m.end() < len(src) else ""
        lead = " " if whole[:1] in (" ", "\t") and m.start() > 0 and src[m.start() - 1] not in "(" else ""
        trail = " " if whole[-1:] in (" ", "\t") and after and after not in ".,;:)]" else ""
        return lead + out + trail
    text = INLINE_MATH.sub(repl, text)

    def mathtag(m):
        out = latex_to_html(m.group(1))
        if out is None:
            return m.group(0)
        n[0] += 1
        return out
    text = re.sub(r"<math[^>]*>(.*?)</math>", mathtag, text, flags=re.S)
    return text, n[0]


def pass_simple_math(blocks, rules, notes):
    if not rules["simple_math"]:
        return blocks
    total = 0
    for b in blocks:
        if b.kind in ("text", "list", "quote", "table", "heading"):
            b.text, n = convert_simple_math(b.text)
            total += n
        elif b.kind == "figure":
            b.caption, n = convert_simple_math(b.caption)
            total += n
    if total:
        notes.add(f"converted {total} simple math expression(s) to text")
    return blocks


def pass_remove_lines(blocks, rules, notes):
    pats = [re.compile(p) for p in rules["remove_lines"]]
    out, removed = [], 0
    for b in blocks:
        if b.kind in ("text", "heading"):
            src = b.text if b.kind == "text" else b.text
            kept = [l for l in src.split("\n") if not any(p.match(l.strip()) for p in pats)]
            removed += len(src.split("\n")) - len(kept)
            if not "".join(kept).strip():
                continue
            b.text = "\n".join(kept)
        out.append(b)
    if removed:
        notes.add(f"removed {removed} stray label line(s)")
    return out


FN_REF = re.compile(r"\[\^(\d+)\]")


def _continues(prev: Block, nxt: Block) -> bool:
    if prev.kind != "text" or nxt.kind != "text":
        return False
    p, n = FN_REF.sub("", prev.text).rstrip(), nxt.text.lstrip()
    if not p or not n:
        return False
    if p.endswith("-") and re.match(r"[a-z]", n):
        return True
    return not SENTENCE_END.search(p) and bool(re.match(r"[a-z(]", n))


def pass_join_page_breaks(blocks, rules, notes, caption_re):
    """Rejoin text and lists that a page break split, skipping images, figure
    captions and labels that marker placed in between."""
    joined = 0
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind != "page":
            i += 1
            continue
        # previous content block
        j = i - 1
        while j >= 0 and blocks[j].kind in ("images", "page"):
            j -= 1
        # next content block, skipping images / page markers / captions of other figures
        k = i + 1
        while k < len(blocks) and (blocks[k].kind in ("images", "page") or
                                   (blocks[k].kind == "text" and caption_re.match(blocks[k].text)
                                    and not caption_re.match(blocks[j].text if j >= 0 else ""))):
            k += 1
        if j < 0 or k >= len(blocks):
            i += 1
            continue
        prev, nxt = blocks[j], blocks[k]
        if _continues(prev, nxt):
            sep = "" if prev.text.rstrip().endswith("-") and re.match(r"[a-z]", nxt.text) else " "
            base = prev.text.rstrip()
            if sep == "":
                base = base[:-1]
            prev.inline_pages.append((len(base), b.page))
            prev.text = base + sep + nxt.text.lstrip()
            prev.inline_pages.extend((len(base) + len(sep) + pos, pg) for pos, pg in nxt.inline_pages)
            del blocks[k]
            del blocks[i]
            joined += 1
            continue
        if prev.kind == "list" and nxt.kind == "list":
            base = prev.text.rstrip("\n") + "\n"
            nxt_text = nxt.text.lstrip("\n")
            lead = len(nxt.text) - len(nxt_text)
            marker = re.match(r"\s*(?:[-*+]|\d+[.)])\s+", nxt_text) or re.match(r"\s*", nxt_text)
            at = len(base) + (marker.end() if marker else 0)
            prev.text = base + nxt_text
            # the locator goes where the new page starts: at the start of the next item's text
            prev.inline_pages.extend((at, pg) for pos, pg in nxt.inline_pages if pos == -1)
            prev.inline_pages.append((at, b.page))
            prev.inline_pages.extend((len(base) + pos - lead, pg) for pos, pg in nxt.inline_pages if pos >= 0)
            del blocks[k]
            del blocks[i]
            joined += 1
            continue
        i += 1
    if joined:
        notes.add(f"rejoined {joined} paragraph(s)/list(s) split by page breaks")
    return blocks


STOP_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "is", "of",
              "on", "or", "the", "to", "with", "vs", "via", "its", "are", "be", "do", "does"}


def heading_style(text: str) -> str:
    """'caps' (ALL CAPS), 'title' (Title Case) or 'sentence' (Sentence case)."""
    if is_caps(text):
        return "caps"
    ws = [w for w in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]*", re.sub(r"<[^>]+>|\([^)]*\)", " ", text))]
    rest = [w for w in ws[1:] if w.lower() not in STOP_WORDS and len(w) > 2]
    if not rest:
        return "title"
    capped = sum(1 for w in rest if w[0].isupper())
    return "title" if capped / len(rest) >= 0.5 else "sentence"


def heading_rule_level(rule_list, text, raw_level):
    for r in rule_list:
        if "match" in r and not re.search(r["match"], text, re.IGNORECASE):
            continue
        if "caps" in r and bool(r["caps"]) != is_caps(text):
            continue
        if "style" in r:
            want = r["style"] if isinstance(r["style"], list) else [r["style"]]
            if heading_style(text) not in want:
                continue
        if "from" in r:
            src = r["from"] if isinstance(r["from"], list) else [r["from"]]
            if raw_level not in src:
                continue
        return r.get("level")
    return None


OUTLINE_LINE = re.compile(r"^(#{2,6}|-|x)\s+(.*\S)\s*$")


def parse_outline(text: str):
    """Returns (entries [(mark, heading text)], errors)."""
    entries, errors = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        m = OUTLINE_LINE.match(line.rstrip())
        if not m:
            errors.append(f"line {n}: start the line with ##, ###, ####, - (not a heading) or x (delete): "
                          f"{line.strip()[:60]}")
            continue
        entries.append((m.group(1), m.group(2)))
    return entries, errors


def outline_text(unit: Unit, blocks, first, flagged: set) -> str:
    lines = [
        f"// Heading outline for {unit.id}: {unit.title}",
        "// Check each heading against the printed book and change the mark at the start of the line:",
        "//   ##    main section        ###   subsection        ####  sub-subsection",
        "//   -     not a heading: keep as ordinary text",
        "//   x     delete it (for example, words read from inside a figure)",
        "// You can also correct a heading's wording. Keep one line per heading and don't add or",
        "// remove lines. The chapter title (H1) comes from book.yaml and isn't listed.",
        "// Then run clean.py again. Lines starting with // are comments.",
        "",
    ]
    for b in blocks:
        if b.kind == "heading" and b is not first:
            if id(b) in flagged:
                lines.append("// ↓ may be words from inside a figure")
            lines.append("#" * b.level + " " + b.text.strip())
    return "\n".join(lines) + "\n"


def _figure_text_heading(blocks, i) -> bool:
    b = blocks[i]
    if not (is_caps(b.text) or words(b.text) <= 3):
        return False
    return any(0 <= k < len(blocks) and is_short_fragment(blocks[k]) and blocks[k].kind == "text"
               for k in (i - 1, i + 1))


def _norm_heading(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"<[^>]+>|[*_]", "", t).lower()).strip()


def align_outline(heads, entries):
    """Match outline lines to the chapter's headings.

    Same number of each: line N goes with heading N (the outline may reword any
    heading). Otherwise, match by text, so a heading added or removed since the
    outline was written (a reconversion, a new cleanup rule) doesn't stop the
    rest of the outline from applying. Returns (pairs, unmatched outline lines,
    headings with no outline line)."""
    import difflib
    if len(heads) == len(entries):
        return list(zip(heads, entries)), [], []
    a = [_norm_heading(b.text) for b in heads]
    o = [_norm_heading(t) for _, t in entries]
    sm = difflib.SequenceMatcher(None, a, o, autojunk=False)
    pairs, extra, new = [], [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            pairs += [(heads[i1 + k], entries[j1 + k]) for k in range(i2 - i1)]
            continue
        # replaced runs: pair in order where the wording is similar (a reworded heading)
        hi, oj = list(range(i1, i2)), list(range(j1, j2))
        while hi and oj:
            r = difflib.SequenceMatcher(None, a[hi[0]], o[oj[0]]).ratio()
            if r >= 0.5:
                pairs.append((heads[hi.pop(0)], entries[oj.pop(0)]))
            elif len(hi) > len(oj):
                new.append(heads[hi.pop(0)])
            else:
                extra.append(entries[oj.pop(0)])
        new += [heads[k] for k in hi]
        extra += [entries[k] for k in oj]
    return pairs, extra, new


def pass_headings(blocks, rules, notes, unit: Unit, outline: str | None = None, out: dict | None = None):
    first = next((b for b in blocks if b.kind == "heading"), None)
    if first is None:
        blocks.insert(0, Block("heading", text=unit.title, level=1, raw_level=0))
        first = blocks[0]
        notes.add("no heading found; added the title from book.yaml as H1")
    else:
        # Chapters, intros and back matter take their title from book.yaml (no OCR errors);
        # front matter keeps its own first heading (e.g. "Preface")
        if rules["chapter_title"] == "book_yaml" and unit.kind != "front_matter":
            first.text = unit.title
        else:
            first.text = strip_emphasis(first.text)
        first.level = 1

    if rules["drop_repeated_title"] and unit.kind != "front_matter":
        norm = lambda t: re.sub(r"[^a-z0-9]+", "", re.sub(r"<[^>]+>", "", t).lower())  # noqa: E731
        title_n = norm(unit.title)
        dropped_titles = 0
        kept = []
        for b in blocks:
            if b.kind == "heading" and b is not first:
                t = re.sub(r"^(chapter|part|section)\s+[\divxlc]+\.?\s*[:.—–-]?\s*", "",
                           strip_emphasis(b.text), flags=re.I)
                t = re.sub(r"^\d+\.?\s+", "", t)
                if title_n and norm(t) == title_n:
                    dropped_titles += 1
                    continue
            kept.append(b)
        if dropped_titles:
            blocks[:] = kept
            notes.add(f"removed {dropped_titles} heading(s) repeating the chapter title")

    changed = demoted = 0
    for b in blocks:
        if b.kind != "heading" or b is first:
            continue
        b.text = strip_emphasis(b.text)
        lvl = heading_rule_level(rules["headings"], b.text, b.raw_level)
        if lvl == "text":
            b.kind, demoted = "text", demoted + 1
            continue
        new = int(lvl) if lvl else max(2, b.raw_level)
        new = max(2, min(6, new))
        changed += new != b.level
        b.level = new

    if rules["fix_level_jumps"]:
        # When a heading skips a level (H2 -> H4), raise it together with the headings
        # that follow at its level or deeper, so siblings stay siblings.
        heads = [b for b in blocks if b.kind == "heading" and b is not first]
        fixed, prev = 0, 1
        i = 0
        while i < len(heads):
            b = heads[i]
            if b.level > prev + 1:
                delta, top = b.level - (prev + 1), b.level
                j = i
                while j < len(heads) and heads[j].level >= top:
                    heads[j].level -= delta
                    fixed += 1
                    j += 1
            prev = heads[i].level
            i += 1
        if fixed:
            notes.add(f"raised {fixed} heading(s) so none skips a level")
    if changed:
        notes.add(f"set the level of {changed} heading(s)")
    if demoted:
        notes.add(f"turned {demoted} heading(s) into plain text")

    heads = [b for b in blocks if b.kind == "heading" and b is not first]
    if outline is None:
        flagged = {id(blocks[i]) for i, b in enumerate(blocks)
                   if b.kind == "heading" and b is not first and _figure_text_heading(blocks, i)}
        if out is not None:
            out["proposal"] = outline_text(unit, blocks, first, flagged)
        return blocks

    entries, errors = parse_outline(outline)
    if errors:
        if out is not None:
            out["outline_errors"] = errors
            flagged = {id(blocks[i]) for i, b in enumerate(blocks)
                       if b.kind == "heading" and b is not first and _figure_text_heading(blocks, i)}
            out["proposal"] = outline_text(unit, blocks, first, flagged)
        notes.add("heading outline NOT applied (see review list)")
        return blocks
    pairs, extra_lines, new_heads = align_outline(heads, entries)
    if out is not None and (extra_lines or new_heads):
        warn = out.setdefault("outline_warnings", [])
        for mark, text in extra_lines:
            warn.append((None, f"outline line '{mark} {text}' no longer matches a heading in the chapter "
                               f"(ignored — delete it from the outline)"))
        for b in new_heads:
            warn.append((b.text[:50], f"heading '{b.text[:60]}' isn't in the outline; it was given level "
                                      f"{b.level} by the rules — add it to the outline to set it yourself"))
    drop = set()
    for b, (mark, text) in pairs:
        b.text = text
        if mark == "x":
            drop.add(id(b))
        elif mark == "-":
            b.kind = "text"
        else:
            b.level = len(mark)
    entries = [e for _, e in pairs]
    heads = [b for b, _ in pairs]
    notes.add(f"applied the heading outline ({len(drop)} deleted, "
              f"{sum(1 for _, (m, _) in zip(heads, entries) if m == '-')} made text"
              + (f"; {len(extra_lines)} outline line(s) and {len(new_heads)} heading(s) unmatched"
                 if extra_lines or new_heads else "") + ")")
    return [b for b in blocks if id(b) not in drop]


def _block_pages(blocks, start_index):
    """Page (0-based PDF index) at the start of each block, following page markers."""
    pages, cur = [], start_index
    for b in blocks:
        for pos, pg in b.inline_pages:
            if pos == -1:
                cur = pg
        if b.kind == "page":
            cur = b.page
        pages.append(cur)
        for pos, pg in b.inline_pages:
            if pos >= 0:
                cur = pg
    return pages


IMG_PAGE = re.compile(r"_page_(\d+)_")


def pass_figures(blocks, rules, notes, caption_re, unit: Unit, review: list):
    """Pair each 'Figure N-N.' caption with its images, page by page.

    marker names images after the page they're on (_page_21_Picture_2.jpeg), and
    captions sit on the same page as their figure in almost every book layout:
      - one caption on a page: it gets every image on that page
      - as many captions as images: paired in reading order
      - otherwise: paired in order, extra images to the last caption, and flagged
      - a caption with no image on its page takes the images of a neighbouring
        page that has no caption of its own (figure on the facing page)
    """
    pages = _block_pages(blocks, (unit.pdf_start or 1) - 1)
    caps = [i for i, b in enumerate(blocks) if b.kind == "text" and caption_re.match(b.text)]
    if not caps:
        return blocks
    # individual images: (block index, line index, page)
    imgs = []
    for i, b in enumerate(blocks):
        if b.kind == "images":
            for j, (alt, src) in enumerate(b.images):
                m = IMG_PAGE.search(src)
                imgs.append((i, j, int(m.group(1)) if m else pages[i]))
    by_page_caps, by_page_imgs = {}, {}
    for c in caps:
        by_page_caps.setdefault(pages[c], []).append(c)
    for im in imgs:
        by_page_imgs.setdefault(im[2], []).append(im)

    assign: dict[int, list] = {c: [] for c in caps}
    ambiguous = set()
    cap_label = {c: caption_re.match(blocks[c].text).group(1).replace("–", "-").replace(".", "-")
                 for c in caps}

    # 1. Images with their figure number printed beside them go to that figure's
    #    caption (the one on the nearest page, for continued figures)
    claimed = set()
    for i, j, pg in imgs:
        lab = blocks[i].labels.get(j)
        if not lab:
            continue
        cands = [c for c in caps if cap_label[c] == lab and abs(pages[c] - pg) <= 2]
        if cands:
            c = min(cands, key=lambda c: (abs(pages[c] - pg), pages[c] < pg))
            assign[c].append((i, j, pg))
            claimed.add((i, j))
    labelled = len(claimed)

    # 2. Remaining images, page by page
    for pg, cs in by_page_caps.items():
        ims = [im for im in by_page_imgs.get(pg, []) if (im[0], im[1]) not in claimed]
        if not ims:
            continue
        empty = [c for c in cs if not assign[c]]
        if len(cs) == 1:
            target = {id(im): cs[0] for im in ims}
        elif len(empty) == 1:
            target = {id(im): empty[0] for im in ims}     # the only caption still without images
        elif len(empty) == len(ims):
            target = {id(im): c for im, c in zip(ims, empty)}
        else:
            # genuinely unclear: nearest caption in reading order, flagged
            target = {id(im): min(cs, key=lambda c: abs(c - im[0])) for im in ims}
            ambiguous.update(target.values())
        for im in ims:
            assign[target[id(im)]].append(im)
            claimed.add((im[0], im[1]))
    facing = set()
    for c in caps:
        if assign[c]:
            continue
        for pg in (pages[c] + 1, pages[c] - 1):
            if by_page_caps.get(pg):
                continue
            free = [im for im in by_page_imgs.get(pg, []) if (im[0], im[1]) not in claimed]
            if free:
                assign[c] = free
                claimed.update((i, j) for i, j, _ in free)
                facing.add(c)
                break

    # Build figure blocks; a figure replaces its caption, images are removed from where they were
    remove = {}   # block index -> set of image line indexes to remove
    figures = {}
    labels_seen: dict[str, int] = {}
    for c in caps:
        if not assign[c]:
            continue
        cap = blocks[c].text.strip()
        label = caption_re.match(cap).group(1).replace("–", "-").replace(".", "-")
        labels_seen[label] = labels_seen.get(label, 0) + 1
        continued = labels_seen[label] > 1 or bool(re.match(r"^\S+\s+\S+\s+continued", cap, re.I))
        ims = sorted(assign[c])
        n = len(ims)
        fig_imgs = []
        for k, (i, j, _) in enumerate(ims, 1):
            name = f"Figure {label}" + (" (continued)" if continued else "")
            if n > 1:
                name += f", part {k} of {n}"
            fig_imgs.append((name, blocks[i].images[j][1]))
            remove.setdefault(i, set()).add(j)
        fig = Block("figure", images=fig_imgs, caption=cap, fig_label=label,
                    inline_pages=blocks[c].inline_pages)
        # place the figure where its first image or its caption came first in reading order
        figures[min([c] + [i for i, _, _ in ims])] = (c, fig)
        prefix = cap[:50]
        if c in ambiguous:
            review.append((prefix, f"Figure {label}: page {pages[c] + 1} has several figures and "
                                   f"some images had no printed figure number — check the images "
                                   f"belong to this caption"))
        if c in facing:
            review.append((prefix, f"Figure {label}: no image on the caption's page; used the "
                                   f"image(s) from the facing page — check"))

    out = []
    caption_pos = {c: pos for pos, (c, _) in figures.items()}
    for i, b in enumerate(blocks):
        if i in figures:
            c, fig = figures[i]
            # page markers the caption carried go in front of the figure, but only
            # when the figure sits where the caption was
            fig.inline_pages = [(-1, pg) for _, pg in blocks[c].inline_pages] if c == i else []
            out.append(fig)
        if i in caption_pos:
            if caption_pos[i] != i:
                # caption moved up to its images: leave its page markers where they were
                out.extend(Block("page", page=pg) for _, pg in b.inline_pages)
            continue
        if b.kind == "images" and i in remove:
            keep = [im for j, im in enumerate(b.images) if j not in remove[i]]
            if not keep:
                out.extend(Block("page", page=pg) for _, pg in b.inline_pages)
                continue
            b.images = keep
        out.append(b)
    paired = sum(1 for c in caps if assign[c])
    notes.add(f"paired {paired} of {len(caps)} caption(s) with images "
              f"({labelled} image(s) matched by their printed figure number)")
    if ambiguous or facing:
        notes.add(f"{len(ambiguous) + len(facing)} figure pairing(s) to check")
    return out


def pass_blank_images(blocks, rules, notes, img_dir: Path):
    if not rules["drop_blank_images"]:
        return blocks
    try:
        from PIL import Image, ImageStat
    except ImportError:
        return blocks
    dropped = 0

    def blank(src):
        p = img_dir / Path(src).name
        if not p.exists():
            return False
        try:
            with Image.open(p) as im:
                st = ImageStat.Stat(im.convert("L"))
                return st.stddev[0] < 4
        except Exception:  # noqa: BLE001
            return False

    for b in blocks:
        if b.kind in ("images", "figure"):
            keep = [(a, s) for a, s in b.images if not blank(s)]
            dropped += len(b.images) - len(keep)
            b.images = keep
    out = [b for b in blocks if not (b.kind == "images" and not b.images)]
    for b in out:
        if b.kind == "figure" and not b.images:
            b.kind, b.text = "text", b.caption     # caption with no image left: keep as text
    if dropped:
        notes.add(f"removed {dropped} blank image(s)")
    return out


def pass_uncaptioned_images(blocks, notes):
    n = 0
    for b in blocks:
        if b.kind == "images":
            b.images = [(alt if alt.strip() else "TODO: describe this image", src)
                        for alt, src in b.images]
            n += len(b.images)
    if n:
        notes.add(f"{n} image(s) without a caption need alt text (marked TODO)")
    return blocks


def _clean_cell(html: str, mode: str) -> str:
    html = re.sub(r"([a-z])-<br\s*/?>([a-z])", r"\1\2", html)          # print hyphenation
    html = repair_table_text(html)[0]
    if mode == "space":
        html = re.sub(r"\s*<br\s*/?>\s*", " ", html)
    return html


STRUCT_TAG = re.compile(r"(</?(?:table|thead|tbody|tfoot|tr|th|td|caption|colgroup|col)\b[^>]*>)", re.I)
CONTAINERS = ("table", "thead", "tbody", "tfoot", "tr", "colgroup")


def format_table_html(html: str) -> str:
    """Lay a table out one row and one cell per line, indented, so it can be read
    and edited by hand. Only whitespace between tags changes; cell contents stay
    exactly as they were (apart from line breaks inside a cell becoming spaces)."""
    out, depth, cell = [], 0, None
    for tok in STRUCT_TAG.split(html):
        m = re.match(r"<(/?)([a-zA-Z]+)", tok) if tok.startswith("<") else None
        name = m.group(2).lower() if m else None
        if cell is not None:                       # inside a th/td: keep everything on one line
            cell.append(tok)
            if m and m.group(1) and name in ("th", "td"):
                out.append("  " * depth + re.sub(r"\s*\n\s*", " ", "".join(cell)).strip())
                cell = None
            continue
        if not m or name not in ("table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col"):
            if tok.strip():                        # stray text between rows: keep it on its own line
                out.append("  " * depth + tok.strip())
            continue
        closing = bool(m.group(1))
        if name in ("th", "td", "caption") and not closing:
            cell = [tok]
            if name == "caption":
                cell = [tok]
            continue
        if closing and name in CONTAINERS:
            depth = max(0, depth - 1)
            out.append("  " * depth + tok)
        elif name in CONTAINERS:
            out.append("  " * depth + tok)
            depth += 1
        else:                                      # <col> and similar
            out.append("  " * depth + tok)
    if cell:                                       # unclosed cell: keep what we have
        out.append("  " * depth + "".join(cell).strip())
    return "\n".join(out)


# a hyphen before these words is a real one ("pre- and post-operative"), not a line-break split
KEEP_HYPHEN_BEFORE = r"(?:and|or|to|nor|versus|vs)\b"
HYPHEN_SPLIT = re.compile(r"([A-Za-z]{2,})-\s+(?!" + KEEP_HYPHEN_BEFORE + r")([a-z]{2,})")


def repair_table_text(html: str) -> tuple[str, int, int]:
    """Repair two OCR artifacts inside table cells: the literal characters \\n
    marker sometimes writes, and words split by a print hyphen ("hydro- cephalus").
    Returns (html, literal newlines fixed, hyphen splits joined)."""
    lit = len(re.findall(r"\\n", html))
    html = re.sub(r"\s*\\n\s*", " ", html)
    hy = len(HYPHEN_SPLIT.findall(html))
    html = HYPHEN_SPLIT.sub(r"\1\2", html)
    return html, lit, hy


def format_tables_in(text: str) -> tuple[str, int, int, int]:
    n, lit, hy = [0], [0], [0]

    def repl(m):
        n[0] += 1
        fixed, a, b = repair_table_text(m.group(0))
        lit[0] += a
        hy[0] += b
        return format_table_html(fixed)
    return re.sub(r"<table\b.*?</table>", repl, text, flags=re.S | re.I), n[0], lit[0], hy[0]


def _table_rows(html: str) -> list[str]:
    return re.findall(r"<tr\b.*?</tr>", html, re.S)


def _row_width(row: str) -> int:
    return sum(int(m.group(1) or 1) for m in re.finditer(r"<t[dh]\b[^>]*?(?:colspan=\"(\d+)\")?[^>]*>", row))


def _table_width(html: str) -> int:
    return max((_row_width(r) for r in _table_rows(html)), default=0)


def _row_text(row: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", row).split()).lower()


def merge_table_continuations(blocks, notes):
    """marker starts a new table on every page. A table that follows another with
    nothing but page breaks between them (and perhaps a short ALL-CAPS label such
    as "ADDITIONS"), with the same number of columns, is the same table: join them,
    drop a repeated header row, and turn the label into a row spanning the table."""
    out, merged = [], 0
    for b in blocks:
        if b.kind == "table" and b.text.lstrip().startswith("<table"):
            k = len(out) - 1
            pages, label = [], None
            while k >= 0 and out[k].kind == "page":
                pages.append(k)
                k -= 1
            if (k >= 0 and out[k].kind in ("text", "heading") and label is None and "\n" not in out[k].text
                    and is_caps(out[k].text) and words(out[k].text) <= 4):
                label, k = k, k - 1
                while k >= 0 and out[k].kind == "page":
                    pages.append(k)
                    k -= 1
            prev = out[k] if k >= 0 else None
            if (prev is not None and prev.kind == "table" and prev.text.lstrip().startswith("<table")
                    and _table_width(prev.text) == _table_width(b.text) > 0):
                width = _table_width(prev.text)
                rows_a, rows_b = _table_rows(prev.text), _table_rows(b.text)
                if rows_a and rows_b and _row_text(rows_b[0]) == _row_text(rows_a[0]):
                    rows_b = rows_b[1:]                         # repeated header
                elif rows_b:                                    # marker marks every piece's first row as headers
                    rows_b[0] = re.sub(r"<th\b[^>]*>", "<td>", rows_b[0]).replace("</th>", "</td>")
                if label is not None:
                    text = strip_emphasis(out[label].text.strip())
                    rows_b.insert(0, f'<tr><th colspan="{width}" scope="rowgroup">{text}</th></tr>')
                prev.text = "<table><tbody>" + "".join(rows_a + rows_b) + "</tbody></table>"
                moved = [out[x] for x in sorted(pages)]
                out = [x for idx, x in enumerate(out) if idx not in set(pages) and idx != label]
                out.extend(moved)                               # page locators follow the joined table
                merged += 1
                continue
        out.append(b)
    if merged:
        notes.add(f"joined {merged} table piece(s) continuing across pages")
    return out


def pass_tables(blocks, rules, notes, table_re, review):
    for b in blocks:
        if b.kind == "table" and b.text.lstrip().startswith("<table"):
            b.text = re.sub(r">\s+<", "><", b.text)
    if rules["merge_table_continuations"]:
        blocks = merge_table_continuations(blocks, notes)
    n_tables = moved = 0
    for i, b in enumerate(blocks):
        if b.kind != "table" or not b.text.lstrip().startswith("<table"):
            continue
        b.text = re.sub(r">\s+<", "><", b.text)   # start from a single line, whatever the input
        n_tables += 1
        html = b.text
        html = re.sub(r"(<t[dh]>)(.*?)(</t[dh]>)",
                      lambda m: m.group(1) + _clean_cell(m.group(2), rules["table_cell_breaks"]) + m.group(3),
                      html, flags=re.S)
        rows = re.findall(r"<tr>.*?</tr>", html, flags=re.S)
        if rows:
            first = rows[0]
            if "<th" in first:
                html = html.replace(first, first.replace("<th>", '<th scope="col">'), 1)
            ncols = len(re.findall(r"<t[dh][ >]", first))
            for r in rows[1:]:
                cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)
                plain = [re.sub(r"<[^>]+>", "", c).strip() for c in cells]
                if ncols >= 2 and len(cells) == ncols and plain[0] and all(not c for c in plain[1:]):
                    html = html.replace(r, f'<tr><th colspan="{ncols}" scope="rowgroup">'
                                           f'{cells[0].strip()}</th></tr>', 1)
                elif (len(cells) == ncols and ncols > 2 and plain[0]
                      and sum(1 for c in plain[1:] if c) <= 1
                      and all(len(c) <= 2 for c in plain[1:])):
                    review.append((plain[0][:40], f"table row '{plain[0]}' looks like a group heading "
                                                  f"spanning the table (stray text in its other cells?)"))
        b.text = format_table_html(html)
        # caption: nearest "Table N-N." paragraph just before (or after) the table
        for d in (-1, -2, -3, 1, 2):
            k = i + d
            if 0 <= k < len(blocks) and blocks[k].kind == "text" and table_re.match(blocks[k].text):
                b.caption = blocks[k].text.strip()
                blocks[k].kind = "drop"
                moved += 1
                break
    out = [b for b in blocks if b.kind != "drop"]
    if n_tables:
        notes.add(f"tidied {n_tables} table(s), attached {moved} caption(s)")
    return out


LIST_ITEM = re.compile(r"^(\s*)(?:([-*+])|(\d+)[.)])\s+(.*)$")


def pass_lists(blocks, rules, notes):
    """Normalise lists: numbered items that marker also bulleted ('- 1. text') become
    real numbered items, and an item split by a page break ('writ-' / '- ing of')
    is rejoined."""
    fixed = rejoined = 0
    for b in blocks:
        if b.kind != "list":
            continue
        new = []
        for l in b.text.split("\n"):
            m = re.match(r"^(\s*)[-*+]\s+(\d+)[.)]\s+(.*)$", l)
            if m:
                new.append(f"{m.group(1)}{m.group(2)}. {m.group(3)}")
                fixed += 1
            else:
                new.append(l)
        b.text = "\n".join(new)
    out = []
    for b in blocks:
        prev = next((x for x in reversed(out) if x.kind != "page"), None)
        if b.kind == "list" and prev is not None and prev.kind == "list":
            first = LIST_ITEM.match(b.text.split("\n")[0])
            if first and re.match(r"[a-z]", first.group(4)) and not _entry_start(first.group(4)):
                lines = b.text.split("\n")
                last = prev.text.rstrip()
                if last.endswith("-"):
                    prev.text = last[:-1] + first.group(4)
                else:
                    prev.text = last + " " + first.group(4)
                if len(lines) > 1:
                    prev.text += "\n" + "\n".join(lines[1:])
                # page markers between the two parts go before the list
                for x in out[out.index(prev) + 1:]:
                    if x.kind == "page":
                        prev.inline_pages.append((-1, x.page))
                out = [x for x in out[:out.index(prev) + 1]]
                rejoined += 1
                continue
        out.append(b)
    if fixed:
        notes.add(f"made {fixed} double-marked list item(s) numbered")
    if rejoined:
        notes.add(f"rejoined {rejoined} list item(s) split across pages")
    return out


def pass_references(blocks, rules, notes):
    ref_re = re.compile(rules["references_heading"], re.I)
    in_refs, n = False, 0
    for b in blocks:
        if b.kind == "heading":
            in_refs = bool(ref_re.match(b.text.strip()))
            if in_refs and b.level > 2:
                b.level = 2
            continue
        if in_refs and b.kind == "list":
            n += len(re.findall(r"^\d+\.\s", b.text, re.M))
    if n:
        notes.add(f"{n} numbered reference(s)")
    return blocks


def pass_epigraphs(blocks, rules, notes):
    if not rules["epigraphs"]:
        return blocks
    first_h = next((i for i, b in enumerate(blocks) if b.kind == "heading"), None)
    if first_h is None:
        return blocks
    end = next((i for i, b in enumerate(blocks) if i > first_h and b.kind == "heading"), len(blocks))
    n = 0
    i = first_h + 1
    while i < end - 1:
        q, a = blocks[i], blocks[i + 1]
        attribution = (a.kind == "text" and words(a.text) <= 8 and "\n" not in a.text.strip()
                       and re.match(r"^[A-Z][\w.'’-]+(\s+[A-Z][\w.'’-]+)+\s*(<sup>[^<]*</sup>)?\s*$",
                                    a.text.strip()))
        if q.kind == "text" and attribution and words(q.text) >= 8:
            q.kind = "quote"
            q.text = "> " + q.text.strip().replace("\n", "\n> ") + "\n>\n> — " + a.text.strip()
            a.kind = "drop"
            n += 1
            i += 2
        else:
            i += 1
    if n:
        notes.add(f"marked {n} epigraph(s) as quotations")
    return [b for b in blocks if b.kind != "drop"]


# ── Rendering ───────────────────────────────────────────────────────────────

def render(blocks, unit: Unit) -> str:
    out = []
    prev_kind = None
    for b in blocks:
        if b.kind == "quote" and prev_kind == "quote":
            out.append("<!-- -->")          # keeps two quotations from merging into one
        if b.kind != "page":
            prev_kind = b.kind
        pre = [page_locator(unit, pg, inline=False) for pos, pg in b.inline_pages if pos == -1]
        out.extend(pre)
        if b.kind == "page":
            out.append(page_locator(unit, b.page, inline=False))
        elif b.kind == "heading":
            out.append("#" * b.level + " " + b.text.strip())
        elif b.kind == "images":
            out.append("\n".join(f"![{alt}]({src})" for alt, src in b.images))
        elif b.kind == "figure":
            out.append("\n".join([f"![{alt}]({src})" for alt, src in b.images] + [b.caption]))
        elif b.kind == "table":
            out.append((b.caption + "\n\n" if b.caption else "") + b.text.strip())
        elif b.kind in ("text", "quote", "list"):
            text = b.text
            for pos, pg in sorted((p for p in b.inline_pages if p[0] >= 0), reverse=True):
                text = text[:pos] + page_locator(unit, pg, inline=True) + text[pos:]
            out.append(text.strip("\n"))
    return "\n\n".join(x for x in out if x.strip()) + "\n"


def clean_markdown(md: str, unit: Unit, rules: dict, img_dir: Path, outline: str | None = None,
                   extra: dict | None = None):
    """Returns (master markdown, notes, review items [(text prefix, message)]).
    `extra` receives an outline proposal and any outline errors."""
    notes = Notes()
    review: list = []
    caption_re = re.compile(rules["figure_caption"], re.I)
    table_re = re.compile(rules["table_caption"], re.I)
    blocks = parse_blocks(md)
    blocks = pass_extract_labels(blocks, notes)
    blocks = pass_caption_headings(blocks, rules, notes)
    blocks = pass_remove_lines(blocks, rules, notes)
    blocks, footnotes, printed_after = pass_footnotes(blocks, rules, notes, review)
    blocks = pass_join_page_breaks(blocks, rules, notes, caption_re)
    blocks = pass_drop_sections(blocks, rules, notes)
    blocks = pass_headings(blocks, rules, notes, unit, outline, extra)
    blocks = pass_figures(blocks, rules, notes, caption_re, unit, review)
    blocks = pass_panel_captions(blocks, rules, notes)
    blocks = pass_join_column_breaks(blocks, rules, notes, caption_re)
    blocks = pass_blank_images(blocks, rules, notes, img_dir)
    blocks = pass_portraits(blocks, rules, notes)
    blocks = pass_uncaptioned_images(blocks, notes)
    blocks = pass_reference_continuations(blocks, rules, notes)
    blocks = pass_tables(blocks, rules, notes, table_re, review)
    blocks = pass_lists(blocks, rules, notes)
    blocks = pass_references(blocks, rules, notes)
    blocks = pass_epigraphs(blocks, rules, notes)
    blocks = pass_simple_math(blocks, rules, notes)
    if rules["simple_math"]:
        footnotes = {n: convert_simple_math(t)[0] for n, t in footnotes.items()}
    blocks = place_footnotes(blocks, footnotes, printed_after, rules["footnotes_at"])
    if extra is not None and extra.get("outline_warnings"):
        review.extend((f or "", m) for f, m in extra["outline_warnings"])
    return render(blocks, unit), notes.items, review


# ── Accessibility check ─────────────────────────────────────────────────────

@dataclass
class Issue:
    level: str        # "fix" (likely WCAG failure) or "review"
    line: int
    message: str


# a run of 1–6 words repeated 6+ times in a row: OCR "loops" on hard pages
REPEAT_LOOP = re.compile(r"\b((?:\S+\s+){1,6}?)\1{5,}")


AS_PRINTED = re.compile(r"<!--\s*as printed\s*-->", re.I)


def check_markdown(md: str, rules: dict) -> list[Issue]:
    issues: list[Issue] = []
    caption_re = re.compile(rules["figure_caption"], re.I)
    table_re = re.compile(rules["table_caption"], re.I)
    lines = md.split("\n")

    # line number of each block start
    starts, blocks_txt, cur, start = [], [], [], None
    for n, line in enumerate(lines, 1):
        if line.strip():
            if start is None:
                start = n
            cur.append(line)
        elif cur:
            starts.append(start)
            blocks_txt.append("\n".join(cur))
            cur, start = [], None
    if cur:
        starts.append(start)
        blocks_txt.append("\n".join(cur))

    kinds = []
    for t in blocks_txt:
        ls = t.split("\n")
        if len(ls) == 1 and HEADING_LINE.match(ls[0]):
            kinds.append("heading")
        elif all(IMAGE_LINE.match(l.strip()) for l in ls[:-1]) and IMAGE_LINE.match(ls[0].strip()):
            kinds.append("figure" if not IMAGE_LINE.match(ls[-1].strip()) else "images")
        elif t.lstrip().startswith(("<div class=\"pagebreak", "<span class=\"pagebreak")) and len(ls) == 1:
            kinds.append("page")
        elif "<table" in t:
            kinds.append("table")
        else:
            kinds.append("text")

    def is_list_text(x):
        return all(LIST_LINE.match(l) for l in blocks_txt[x].split("\n"))

    def fragment(x):
        """Short non-sentence line that isn't a caption and doesn't introduce a list."""
        if kinds[x] != "text":
            return False
        t = blocks_txt[x].strip()
        if caption_re.match(t) or table_re.match(t) or is_list_text(x) or t.startswith((">", "<", "|")):
            return False
        if x + 1 < len(kinds) and kinds[x + 1] == "text" and is_list_text(x + 1):
            return False
        return words(t) <= 12 and "\n" not in t and not SENTENCE_END.search(t)

    h1 = 0
    prev_level = 0
    for idx, (t, k, ln) in enumerate(zip(blocks_txt, kinds, starts)):
        if k == "heading":
            m = HEADING_LINE.match(t)
            lvl, text = len(m.group(1)), m.group(2).strip()
            if not text:
                issues.append(Issue("fix", ln, "empty heading"))
            elif len(text.split()) > 25:
                issues.append(Issue("fix", ln, f"heading is {len(text.split())} words long: probably a table, list, "
                                               f"figure caption or diagram labels that became a heading — check the "
                                               f"printed page and turn it back into what it is"))
            if lvl == 1:
                h1 += 1
            elif prev_level and lvl > prev_level + 1:
                issues.append(Issue("fix", ln, f"heading skips a level (H{prev_level} → H{lvl}): '{text}'"))
            prev_level = lvl
            # text read from inside a figure? (short heading next to short non-sentence lines)
            frag = sum(1 for x in (idx - 1, idx + 1) if 0 <= x < len(kinds) and fragment(x))
            if lvl > 1 and (is_caps(text) or words(text) <= 3) and frag >= 1:
                issues.append(Issue("review", ln, f"heading may be text from inside a figure: '{text}'"))
        elif k in ("figure", "images"):
            for l in t.split("\n"):
                m = IMAGE_LINE.match(l.strip())
                if m and (not m.group(1).strip() or m.group(1).startswith("TODO")):
                    issues.append(Issue("fix", ln, f"image needs alt text: {m.group(2)}"))
        elif k == "table":
            # cells per row, leaving out a row that is only a group heading
            row_cells = [len(re.findall(r"<t[hd][\s>]", r)) for r in re.findall(r"<tr[\s>].*?</tr>", t, re.S)
                         if not re.fullmatch(r"\s*<th[^>]*scope=\"rowgroup\"[^>]*>.*?</th>\s*", r.split(">", 1)[1].rsplit("</tr", 1)[0], re.S)]
            if row_cells and max(row_cells) <= 1:
                issues.append(Issue("review", ln, "table has only one column: it's probably a list. If so, rewrite it "
                                                  "as a list (a first row that names the list becomes its title; keep "
                                                  "the \"Table N\" line so references to it still make sense)"))
            elif "<th" not in t:
                issues.append(Issue("fix", ln, "table has no header cells"))
            if re.search(r"\\n", t):
                issues.append(Issue("review", ln, "table contains the characters \\n (an OCR artifact; "
                                                  "--format-tables removes them)"))
            for m in HYPHEN_SPLIT.finditer(t):
                issues.append(Issue("review", ln, f"word split by a print hyphen in a table: '{m.group(0)}' "
                                                  f"(--format-tables joins these)"))
            prev_txt = blocks_txt[idx - 1].strip() if idx > 0 else ""
            k = idx - 1
            while k >= 0 and kinds[k] == "page":
                k -= 1
            if k >= 0 and kinds[k] != "table" and len(blocks_txt[k].split()) <= 4 and is_caps(blocks_txt[k]):
                k -= 1
                while k >= 0 and kinds[k] == "page":
                    k -= 1
            follows_table = k >= 0 and kinds[k] == "table"
            if follows_table and not table_re.match(prev_txt):
                issues.append(Issue("review", ln, "table follows another table with a different number of "
                                                  "columns — if it's a continuation, join the two by hand"))
            elif not (table_re.match(t.strip()) or table_re.match(prev_txt)):
                issues.append(Issue("review", ln, "table has no caption ('Table N-N. …' line before it)"))
        elif k == "text":
            if caption_re.match(t):
                issues.append(Issue("review", ln, f"figure caption not attached to an image: "
                                                  f"'{t.strip()[:60]}…'"))
            elif fragment(idx):
                near_fig = any(kinds[x] in ("figure", "images") or
                               (kinds[x] == "heading" and is_caps(blocks_txt[x]))
                               for x in range(max(0, idx - 3), min(len(kinds), idx + 4)) if x != idx)
                if near_fig:
                    issues.append(Issue("review", ln, f"short line near a figure — text from inside "
                                                      f"the figure? '{t.strip()[:50]}'"))
            if re.search(r"(?<![\w>\[])\^(?!\{)", t):
                issues.append(Issue("review", ln, "stray '^' (garbled reference mark?)"))
            if re.search(r"\$[^$\n]+\$", t):
                issues.append(Issue("review", ln, "LaTeX math in text (check it renders as intended)"))
        flat = re.sub(r"<[^>]+>", " ", t)
        loop = REPEAT_LOOP.search(flat)
        if loop:
            issues.append(Issue("review", ln, f"the same words repeat many times in a row — OCR garbage, or a "
                                              f"table cell copied across columns? "
                                              f"'{' '.join(loop.group(0).split())[:60]}…' "
                                              f"(compare with the printed page)"))
        if re.search(r"\{\d+\}-{10,}", t):
            issues.append(Issue("fix", ln, "unconverted page marker"))
        for m in re.finditer(r"\[\s*\]\([^)]+\)", t):
            if not t[max(0, m.start() - 1):m.start()] == "!":
                issues.append(Issue("fix", ln, "link with no text"))

    # reference list: every line should be a numbered reference, numbered 1, 2, 3 …
    ref_re = re.compile(rules["references_heading"], re.I)
    in_refs, expected = False, None
    for n, line in enumerate(lines, 1):
        hm = HEADING_LINE.match(line)
        if hm:
            in_refs = bool(ref_re.match(hm.group(2).strip()))
            expected = 1 if in_refs else None
            continue
        if not in_refs or not line.strip() or line.lstrip().startswith('<div class="pagebreak"'):
            continue
        line = re.sub(r'<span class="pagebreak"[^>]*></span>', "", line)   # a page marker inside a reference
        # "<!-- as printed -->" on a reference's line: its number (a duplicate, a gap) is the printed book's own
        as_printed = AS_PRINTED.search(line) is not None
        m = re.match(r"^(\d+)([a-z]?)\.\s", line)
        if m:
            num = int(m.group(1))
            if m.group(2):                              # a lettered reference ("241a.") follows 241
                if expected is not None and num != expected - 1 and not as_printed:
                    issues.append(Issue("review", n, f"reference {num}{m.group(2)} isn't right after "
                                                     f"reference {num}"))
                continue
            if expected is not None and num != expected and not as_printed:
                issues.append(Issue("fix", n, f"reference list numbering jumps from {expected - 1} to {num} "
                                              f"(a reference merged into another, or lost? If the printed "
                                              f"book has it too, add <!-- as printed --> to this line)"))
            expected = num + 1
        elif not as_printed:
            issues.append(Issue("fix", n, f"line in the reference list isn't a numbered reference — "
                                          f"part of the reference above? '{line.strip()[:50]}'"))

    # reference entries split in two by a page or column break
    seqs, seq, in_fig = [], [], False
    item_re = re.compile(r"^(?:[-*+]|\d{1,4}[.)])\s+")
    for n, line in enumerate(lines, 1):
        t = line.strip()
        bare_t = re.sub(r"<span class=\"pagebreak\"[^>]*></span>", "", t)
        if not t:
            in_fig = False
            continue
        if t.startswith('<div class="pagebreak"') or IMAGE_LINE.match(t):
            in_fig = IMAGE_LINE.match(t) is not None
            continue
        if in_fig:                                      # a figure's caption line
            continue
        if item_re.match(bare_t):
            seq.append([n, bare_t])
        elif seq and line[:1] in (" ", "\t") or (seq and lines[n - 2].strip() and item_re.match(lines[n - 2].strip())):
            seq[-1][1] += " " + bare_t                  # a wrapped line of the item above
        else:
            if seq:
                seqs.append(seq)
            seq = []
    if seq:
        seqs.append(seq)
    for seq in seqs:
        items = [t for _, t in seq]
        if not _reference_list(items):
            continue
        for (_, prev), (n, cur) in zip(seq, seq[1:]):
            if not _entry_start(cur) and not prev.rstrip(" *_").endswith("]"):
                issues.append(Issue("review", n, "this reference looks like the rest of the one above it, split "
                                                 "by a page or column break — if so, join the two"))

    defs = {m.group(1): n for n, line in enumerate(lines, 1) for m in [re.match(r"^\[\^(\w+)\]:", line)] if m}
    refs = {}
    for n, line in enumerate(lines, 1):
        if re.match(r"^\[\^\w+\]:", line):
            continue
        for m in re.finditer(r"\[\^(\w+)\]", line):
            refs.setdefault(m.group(1), n)
    for k, n in refs.items():
        if k not in defs:
            issues.append(Issue("fix", n, f"footnote reference [^{k}] has no note ('[^{k}]: …' after the paragraph)"))
    for k, n in defs.items():
        if k not in refs:
            issues.append(Issue("review", n, f"footnote {k} isn't referenced in the text — its marker was "
                                             f"probably lost in OCR; put [^{k}] where it belongs"))

    if h1 == 0:
        issues.append(Issue("fix", 1, "no H1 (chapter title)"))
    elif h1 > 1:
        issues.append(Issue("fix", 1, f"{h1} H1 headings; there should be exactly one"))

    # citations beyond the reference list
    refs = re.findall(r"^(\d+)\.\s", md, re.M)
    sups = [int(x) for x in re.findall(r"<sup>(\d+)</sup>", md)]
    if refs and sups and max(sups) > max(int(r) for r in refs):
        issues.append(Issue("review", 1, f"citation <sup>{max(sups)}</sup> but only "
                                         f"{max(int(r) for r in refs)} numbered references"))
    issues.sort(key=lambda x: (x.line, x.level))
    return issues


def entry_issues(md: str, rules: dict, done_file: Path) -> list[Issue]:
    """Checker issues plus review notes recorded during cleaning (located by text)."""
    issues = check_markdown(md, rules)
    if done_file.exists():
        try:
            done = json.loads(done_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            done = {}
        for err in done.get("outline_errors", []):
            issues.append(Issue("fix", 1, f"heading outline not applied: {err}"))
        lines = md.split("\n")
        for item in done.get("review", []):
            if not item["find"]:
                issues.append(Issue("review", 1, item["message"]))
                continue
            ln = next((n for n, l in enumerate(lines, 1) if item["find"] in l), None)
            if ln is not None:                 # gone = handled by hand
                issues.append(Issue("review", ln, item["message"]))
    issues.sort(key=lambda x: (x.line, x.level))
    return issues


# ── Per-entry processing with edit protection ───────────────────────────────

def load_rules(raw_yaml: dict) -> dict:
    rules = copy.deepcopy(DEFAULT_RULES)
    user = (raw_yaml.get("clean") or {})
    for k, v in user.items():
        if k not in rules:
            print(f"  [WARN] clean.{k}: unknown setting (ignored)")
            continue
        if v is None:
            continue
        rules[k] = v
    if rules["footnotes_at"] not in ("paragraph", "end"):
        print(f"  [WARN] clean.footnotes_at: '{rules['footnotes_at']}' isn't 'paragraph' or 'end' — using 'paragraph'")
        rules["footnotes_at"] = "paragraph"
    return rules


def entry_key(raw_md: str, rules: dict, unit: Unit, outline: str | None) -> dict:
    return {
        "raw_sha256": sha256_text(raw_md),
        "outline_sha256": sha256_text(outline) if outline is not None else None,
        "rules": rules,
        "title": unit.title,
        "printed_page": unit.printed_page,
        "pdf_start": unit.pdf_start,
        "cleaner_version": CLEANER_VERSION,
    }


def _same_key(old: dict, new: dict) -> bool:
    """Keys match, treating cleanup settings added in later versions (absent from
    an older record) as unchanged when they're at their default value."""
    if not isinstance(old, dict):
        return False
    o, n = dict(old), dict(new)
    orules, nrules = dict(o.pop("rules", {}) or {}), dict(n.pop("rules", {}) or {})
    for k in list(nrules):
        if k not in orules and nrules[k] == DEFAULT_RULES.get(k):
            nrules.pop(k)
    o.setdefault("outline_sha256", n.get("outline_sha256"))
    return o == n and orules == nrules


def status_of(out_dir: Path, unit: Unit, key: dict) -> str:
    done_f, md_f = out_dir / ".done.json", out_dir / f"{unit.id}.md"
    if not done_f.exists() or not md_f.exists():
        return "new"
    try:
        done = json.loads(done_f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return "new"
    edited = sha256_text(md_f.read_text(encoding="utf-8")) != done.get("md_sha256")
    if _same_key(done.get("key"), key):
        return "edited" if edited else "up-to-date"
    return "edited-changed" if edited else "changed"


def clean_entry(unit: Unit, raw_dir: Path, out_dir: Path, rules: dict, key: dict,
                edited: bool, outline_path: Path) -> dict:
    raw_md = (raw_dir / f"{unit.id}.md").read_text(encoding="utf-8")
    outline = outline_path.read_text(encoding="utf-8") if outline_path.exists() else None
    extra: dict = {}
    md, notes, review = clean_markdown(raw_md, unit, rules, raw_dir / "images", outline, extra)

    # First clean: save the proposed heading outline for review. It becomes an input
    # from now on, so record it in the key as if it had been there all along.
    if outline is None and "proposal" in extra:
        outline_path.parent.mkdir(parents=True, exist_ok=True)
        outline_path.write_text(extra["proposal"], encoding="utf-8")
        key = dict(key, outline_sha256=sha256_text(extra["proposal"]))
        notes.append(f"wrote a heading outline to review: {outline_path.name}")
    outline_errors = extra.get("outline_errors", [])
    if outline_errors and "proposal" in extra:
        proposed = outline_path.with_suffix(".proposed.txt")
        proposed.write_text(extra["proposal"], encoding="utf-8")
        notes.append(f"wrote the current headings to {proposed.name} for comparison")

    if out_dir.exists():
        old = out_dir / f"{unit.id}.md"
        if edited and old.exists():
            bdir = out_dir.parent / "_backups"
            bdir.mkdir(exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(old, bdir / f"{unit.id}-{stamp}.md")
            notes.append(f"backed up your edited version to _backups/{unit.id}-{stamp}.md")
        shutil.rmtree(out_dir)
    (out_dir / "images").mkdir(parents=True)

    used = set(re.findall(r"!\[[^\]]*\]\(images/([^)\s]+)\)", md))
    for name in used:
        src = raw_dir / "images" / name
        if src.exists():
            shutil.copy2(src, out_dir / "images" / name)
    (out_dir / f"{unit.id}.md").write_text(md, encoding="utf-8")
    done = {"id": unit.id, "key": key, "md_sha256": sha256_text(md), "notes": notes,
            "review": [{"find": f, "message": m} for f, m in review],
            "outline_errors": outline_errors,
            "cleaned_at": dt.datetime.now().isoformat(timespec="seconds")}
    (out_dir / ".done.json").write_text(json.dumps(done, indent=2, ensure_ascii=False), encoding="utf-8")
    return done


def write_review(clean_root: Path, results: dict[str, list[Issue]], titles: dict[str, str]) -> Path:
    lines = ["# Review list", "",
             "Generated by `pipeline/clean.py`. **Fix** items are likely accessibility failures; "
             "**Review** items need a human decision. Line numbers refer to each entry's master "
             "Markdown in `work/clean/<id>/<id>.md`. Re-run with `--check` after editing.", ""]
    total_fix = sum(1 for v in results.values() for i in v if i.level == "fix")
    total_rev = sum(1 for v in results.values() for i in v if i.level == "review")
    lines.append(f"**{total_fix} to fix, {total_rev} to review.**")
    lines.append("")
    for uid, issues in results.items():
        if not issues:
            continue
        lines.append(f"## {uid} — {titles.get(uid, '')}")
        lines.append("")
        for i in issues:
            tag = "Fix" if i.level == "fix" else "Review"
            lines.append(f"- [ ] line {i.line}: **{tag}** — {i.message}")
        lines.append("")
    p = clean_root / "review.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Step 3: clean raw Markdown into master Markdown")
    ap.add_argument("yaml", type=Path)
    ap.add_argument("--only", help="Comma-separated entry ids")
    ap.add_argument("--force", action="store_true",
                    help="Re-clean even if up to date or edited by hand (edits are backed up)")
    ap.add_argument("--check", action="store_true",
                    help="Only re-run the accessibility check on the current master Markdown")
    ap.add_argument("--format-tables", action="store_true",
                    help="Lay out the HTML tables in existing master Markdown one row and cell per line, "
                         "and repair stray \\n and hyphen-split words in cells (a backup is kept)")
    args = ap.parse_args(argv)

    if not args.yaml.exists():
        print(f"File not found: {args.yaml}", file=sys.stderr)
        print("Run this from the project folder that contains books\\, or give the full path to book.yaml.",
              file=sys.stderr)
        return 1
    st = resolve(args.yaml)
    if st.errors:
        print_report(st)
        print("\nbook.yaml has errors — fix them (Step 1) first.")
        return 1
    import yaml as _yaml
    raw_yaml = _yaml.safe_load(args.yaml.read_text(encoding="utf-8")) or {}
    rules = load_rules(raw_yaml)
    for k in ("figure_caption", "table_caption", "references_heading"):
        try:
            re.compile(rules[k])
        except re.error as e:
            print(f"clean.{k}: invalid pattern: {e}")
            return 1

    base = args.yaml.parent / "work"
    raw_root, clean_root = base / "md", base / "clean"
    clean_root.mkdir(parents=True, exist_ok=True)
    units = st.units
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        unknown = wanted - {u.id for u in units}
        if unknown:
            print(f"Unknown entry id(s): {', '.join(sorted(unknown))}")
            return 1
        units = [u for u in units if u.id in wanted]

    if args.format_tables:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        total = 0
        for u in units:
            md_f = clean_root / u.id / f"{u.id}.md"
            if not md_f.exists():
                continue
            text = md_f.read_text(encoding="utf-8")
            new, n, lit, hy = format_tables_in(text)
            if n and new != text:
                bdir = clean_root / "_backups"
                bdir.mkdir(exist_ok=True)
                shutil.copy2(md_f, bdir / f"{u.id}-{stamp}-before-format-tables.md")
                md_f.write_text(new, encoding="utf-8")
                total += n
                extra = []
                if lit:
                    extra.append(f"removed {lit} stray \\n")
                if hy:
                    extra.append(f"joined {hy} hyphen-split word(s)")
                print(f"{u.id:<12} reformatted {n} table(s)" + (f"; {', '.join(extra)}" if extra else ""))
        print(f"\n{total} table(s) reformatted. Backups are in {clean_root / '_backups'}.")
        return 0

    language = st.book.get("language") or "en"
    print(f"{st.book.get('title')}  [{st.book['id']}]  language: {language}\n")

    results: dict[str, list[Issue]] = {}
    for u in units:
        raw_dir, out_dir = raw_root / u.id, clean_root / u.id
        if not args.check and not (raw_dir / f"{u.id}.md").exists():
            print(f"{u.id:<12} not converted yet (Step 2) — skipped")
            continue
        if not args.check:
            raw_md = (raw_dir / f"{u.id}.md").read_text(encoding="utf-8")
            outline_path = args.yaml.parent / "outline" / f"{u.id}.txt"
            outline = outline_path.read_text(encoding="utf-8") if outline_path.exists() else None
            key = entry_key(raw_md, rules, u, outline)
            status = status_of(out_dir, u, key)
            if status == "edited-changed" and not args.force:
                print(f"{u.id:<12} SKIPPED — edited by hand, but the raw Markdown, rules or heading outline changed. "
                      f"Use --only {u.id} --force to re-clean (your edits are backed up).")
            elif args.force or status in ("new", "changed"):
                done = clean_entry(u, raw_dir, out_dir, rules, key,
                                   edited=status in ("edited", "edited-changed"),
                                   outline_path=outline_path)
                print(f"{u.id:<12} cleaned: " + "; ".join(done["notes"]))
            else:
                print(f"{u.id:<12} up to date" + (" (edited by hand)" if status == "edited" else ""))
        md_f = out_dir / f"{u.id}.md"
        if md_f.exists():
            issues = entry_issues(md_f.read_text(encoding="utf-8"), rules, out_dir / ".done.json")
            results[u.id] = issues
            nf = sum(1 for i in issues if i.level == "fix")
            nr = len(issues) - nf
            print(f"{'':<12} check: {nf} to fix, {nr} to review")

    # merge with previous results for entries not in this run
    prev_f = clean_root / "manifest.json"
    prev = {}
    if prev_f.exists():
        try:
            prev = {e["id"]: e for e in json.loads(prev_f.read_text(encoding="utf-8")).get("entries", [])}
        except Exception:  # noqa: BLE001
            prev = {}
    entries = []
    for u in st.units:
        md_f = clean_root / u.id / f"{u.id}.md"
        if u.id in results:
            iss = results[u.id]
            entries.append({"id": u.id, "kind": u.kind, "title": u.title, "section_id": u.section_id,
                            "authors": u.authors, "printed_page": u.printed_page,
                            "pdf_pages": [u.pdf_start, u.pdf_end],
                            "markdown": f"{u.id}/{u.id}.md",
                            "fix": sum(1 for i in iss if i.level == "fix"),
                            "review": sum(1 for i in iss if i.level == "review")})
        elif u.id in prev and md_f.exists():
            entries.append(prev[u.id])
    manifest = {"book": {**st.book, "language": language},
                "sections": [{"id": s.id, "num": s.num, "title": s.title, "intro_id": s.intro_id,
                              "chapter_ids": s.chapter_ids} for s in st.sections],
                "entries": entries,
                "written_at": dt.datetime.now().isoformat(timespec="seconds")}
    prev_f.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # review list covers every cleaned entry
    all_results = {}
    for u in st.units:
        md_f = clean_root / u.id / f"{u.id}.md"
        if u.id in results:
            all_results[u.id] = results[u.id]
        elif md_f.exists():
            all_results[u.id] = entry_issues(md_f.read_text(encoding="utf-8"), rules,
                                             clean_root / u.id / ".done.json")
    review = write_review(clean_root, all_results, {u.id: u.title for u in st.units})
    print(f"\nReview list: {review}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
