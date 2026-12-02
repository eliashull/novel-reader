#!/usr/bin/env python3
"""
structure.py — load, resolve, and validate a book's structure file (book.yaml).

The structure file is written by hand (see docs/01-book-structure.md). Each
entry gives its first page as a PDF page number (as shown in a PDF viewer's
page box) and, optionally, the page number printed in the book. This module
turns the file into an exact, ordered list of units (front matter, section
intros, chapters, back matter), each with a 1-based PDF page range, and checks
it against the PDF.

Usage:
    python pipeline/structure.py books/<book-id>/book.yaml
    python pipeline/structure.py books/<book-id>/book.yaml --json resolved.json
    python pipeline/structure.py books/<book-id>/book.yaml --no-pdf   # syntax/logic only

Exit code is 0 when there are no errors (warnings are allowed), 1 otherwise.

Requirements: PyYAML, and pypdfium2 (or pypdf) for the PDF checks.
pypdfium2 is already installed alongside marker-pdf.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
UNIT_KINDS = ("front_matter", "section_intro", "chapter", "back_matter")
ITEM_KEYS = {"id", "num", "title", "authors", "pdf_pages", "printed_page", "pdf", "notes", "out_of_order"}
SECTION_KEYS = {"id", "num", "title", "intro", "chapters", "notes"}
REMOVED_KEYS = {
    "pages": "'pages' was replaced by 'pdf_pages' (PDF page numbers) plus an optional "
             "'printed_page' (the number printed in the book)",
    "page_offset": "'page_offset' is no longer used; give each entry's PDF page in 'pdf_pages'",
}
BOOK_LIST_FIELDS = ("authors", "editors")


# ── Data ────────────────────────────────────────────────────────────────────

@dataclass
class Unit:
    kind: str                      # one of UNIT_KINDS
    id: str
    title: str
    pdf: str                       # path to the PDF this unit comes from
    pdf_start: int | None          # 1-based, inclusive
    pdf_end: int | None            # 1-based, inclusive
    num: int | str | None = None
    section_id: str | None = None
    authors: list[str] = field(default_factory=list)
    printed_page: str | None = None    # page number as printed in the book (text)
    pdf_label: str | None = None       # page label embedded in the PDF, if any
    where: str = ""                # location in the YAML, for messages
    check: str = ""                # result of the title check
    end_was_filled: bool = False
    whole_file: bool = False       # entry is a whole separate PDF (no pdf_pages)
    out_of_order: bool = False     # its pages are bound in the wrong place in the PDF

    @property
    def page_count(self) -> int:
        if self.pdf_start is None or self.pdf_end is None:
            return 0
        return self.pdf_end - self.pdf_start + 1


@dataclass
class Section:
    id: str
    num: str
    title: str
    intro_id: str | None
    chapter_ids: list[str]


@dataclass
class Structure:
    book: dict
    source_pdf: str
    units: list[Unit]
    sections: list[Section]
    excludes: list[tuple[int, int]]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    imported: bool = False         # text imported from an earlier build (import: in book.yaml)

    def to_dict(self) -> dict:
        return {
            "book": self.book,
            "source_pdf": self.source_pdf,
            "sections": [asdict(s) for s in self.sections],
            "units": [asdict(u) for u in self.units],
            "excludes": [list(r) for r in self.excludes],
        }


# ── Helpers ─────────────────────────────────────────────────────────────────

def to_roman(n: int) -> str:
    vals = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
            (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    out = ""
    for v, s in vals:
        while n >= v:
            out += s
            n -= v
    return out


def parse_range(value, where: str, errors: list[str]) -> tuple[int | None, int | None] | None:
    """Accept `12`, `[12, 40]` or `[12]`. Returns (start, end-or-None)."""
    if isinstance(value, bool):
        errors.append(f"{where}: page value must be a number, got {value!r}")
        return None
    if isinstance(value, int):
        return value, None
    if isinstance(value, list) and 1 <= len(value) <= 2 and all(
            isinstance(v, int) and not isinstance(v, bool) for v in value):
        return value[0], (value[1] if len(value) == 2 else None)
    errors.append(f"{where}: pages must be a number or [start, end], got {value!r}")
    return None


def normalize_words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", text.lower())


STOPWORDS = {"the", "and", "of", "in", "to", "a", "an", "for", "on", "with", "its", "or", "by"}


def title_score(title: str, page_text: str) -> float:
    """Fraction of the title's significant words found near the top of the page.
    Tolerant of OCR damage: words match if they are close spellings."""
    words = [w for w in normalize_words(title) if w not in STOPWORDS and len(w) > 1]
    if not words:
        return 1.0
    top = normalize_words(page_text[:2500])
    if not top:
        return 0.0
    top_set = set(top)
    hits = 0
    for w in words:
        if w in top_set:
            hits += 1
        elif len(w) >= 5 and difflib.get_close_matches(w, top_set, n=1, cutoff=0.8):
            hits += 1
    return hits / len(words)


class PdfText:
    """Lazy page-count and page-text access, using pypdfium2 or pypdf."""

    def __init__(self, path: Path):
        self.path = path
        self._doc = None
        self._backend = None
        self._cache: dict[int, str] = {}
        try:
            import pypdfium2 as pdfium
            self._doc = pdfium.PdfDocument(str(path))
            self._backend = "pdfium"
        except ImportError:
            from pypdf import PdfReader  # type: ignore
            self._doc = PdfReader(str(path))
            self._backend = "pypdf"

    def __len__(self) -> int:
        return len(self._doc) if self._backend == "pdfium" else len(self._doc.pages)

    def close(self) -> None:
        if self._backend == "pdfium" and self._doc is not None:
            try:
                self._doc.close()
            except Exception:  # noqa: BLE001
                pass
        self._doc = None

    def label(self, page_1based: int) -> str | None:
        """Page label embedded in the PDF (e.g. 'xii', '45'), if the PDF defines labels."""
        if self._backend != "pdfium":
            try:
                return self._doc.page_labels[page_1based - 1]
            except Exception:  # noqa: BLE001
                return None
        try:
            lab = self._doc.get_page_label(page_1based - 1)
        except Exception:  # noqa: BLE001
            return None
        return lab or None

    def text(self, page_1based: int) -> str:
        if page_1based in self._cache:
            return self._cache[page_1based]
        i = page_1based - 1
        if self._backend == "pdfium":
            page = self._doc[i]
            tp = page.get_textpage()
            try:
                # get_text_bounded() is the current API; get_text_range() warns in pypdfium2 4.x+
                t = tp.get_text_bounded() if hasattr(tp, "get_text_bounded") else tp.get_text_range()
            finally:
                # Close children before the document, so nothing is left for the garbage
                # collector to finalise in the wrong order later
                tp.close()
                page.close()
        else:
            t = self._doc.pages[i].extract_text() or ""
        self._cache[page_1based] = t
        return t


# ── Loading and resolving ───────────────────────────────────────────────────

def _blank(value) -> bool:
    """True for values left empty in the YAML: `field:`, `field: ""`, `field: []`."""
    return value is None or (isinstance(value, str) and not value.strip()) or value == []


def _as_name_list(value, where: str, errors: list[str]) -> list[str]:
    if _blank(value):
        return []
    if isinstance(value, str):
        return [value.strip()]
    if isinstance(value, list) and all(isinstance(a, str) or a is None for a in value):
        return [a.strip() for a in value if not _blank(a)]
    errors.append(f"{where}: must be a name or a list of names")
    return []


def _check_removed(d: dict, where: str, errors: list[str]) -> None:
    for k, msg in REMOVED_KEYS.items():
        if k in d:
            errors.append(f"{where}: {msg}")


def load_structure(yaml_path: Path) -> Structure:
    errors: list[str] = []
    warnings: list[str] = []

    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        return Structure({}, "", [], [], [], errors=[f"YAML syntax error: {e}"])
    if not isinstance(data, dict):
        return Structure({}, "", [], [], [], errors=["File is empty or not a mapping"])

    base = yaml_path.parent

    # book
    book = data.get("book") or {}
    if not isinstance(book, dict):
        errors.append("book: must be a mapping")
        book = {}
    # Blank optional fields are treated exactly as if they were left out
    book = {k: v for k, v in book.items() if not _blank(v)}
    for key in ("id", "title"):
        if not book.get(key):
            errors.append(f"book.{key}: required")
    if book.get("id") and not ID_RE.match(str(book["id"])):
        errors.append(f"book.id: '{book['id']}' must be lowercase letters, digits and hyphens")
    for key in BOOK_LIST_FIELDS:
        if key in book:
            book[key] = _as_name_list(book[key], f"book.{key}", errors)
    if "year" in book:
        y = book["year"]
        if not (isinstance(y, int) and not isinstance(y, bool) and 1400 <= y <= 2200):
            errors.append(f"book.year: must be a four-digit year, got {y!r}")
    if "edition" in book and book["edition"] is not None:
        book["edition"] = str(book["edition"])

    # source
    source = data.get("source") or {}
    if not isinstance(source, dict):
        errors.append("source: must be a mapping")
        source = {}
    _check_removed(source, "source", errors)
    source_pdf = str((base / source["pdf"]).resolve()) if not _blank(source.get("pdf")) else ""

    if "sections" in data and "chapters" in data:
        errors.append("Use either top-level 'sections' or top-level 'chapters', not both")

    units: list[Unit] = []
    sections: list[Section] = []
    chapter_counter = 0

    def make_unit(item, kind, where, default_id, section_id=None, default_title=None):
        nonlocal chapter_counter
        if not isinstance(item, dict):
            errors.append(f"{where}: must be a mapping like {{title: ..., pdf_pages: ...}}")
            return None
        _check_removed(item, where, errors)
        for k in item:
            if k not in ITEM_KEYS and k not in REMOVED_KEYS:
                warnings.append(f"{where}: unknown field '{k}' (ignored)")

        num = item.get("num")
        if _blank(num):
            num = None
        if kind == "chapter":
            if num is None:
                chapter_counter += 1
                num = chapter_counter
            elif isinstance(num, int) and not isinstance(num, bool):
                chapter_counter = num
        uid = item.get("id")
        if _blank(uid):
            uid = None
        if uid is None:
            if kind == "chapter":
                if isinstance(num, int):
                    uid = f"ch{num:02d}"
                else:
                    errors.append(f"{where}: chapters with a non-numeric num ('{num}') need an explicit id")
                    uid = f"ch-{len(units)}"
            else:
                uid = default_id
        uid = str(uid)
        if not ID_RE.match(uid):
            errors.append(f"{where}: id '{uid}' must be lowercase letters, digits and hyphens")

        title = item.get("title")
        title = title.strip() if isinstance(title, str) else title
        title = title or default_title
        if not title:
            errors.append(f"{where}: title required")
            title = uid

        authors = _as_name_list(item.get("authors"), f"{where}.authors", errors)

        printed = item.get("printed_page")
        if _blank(printed):
            printed = None
        if printed is not None:
            if isinstance(printed, bool) or not isinstance(printed, (int, str)):
                errors.append(f"{where}: printed_page must be text like \"1\", \"xii\" or \"A-3\"")
                printed = None
            else:
                printed = str(printed).strip()

        pdf = (str((base / item["pdf"]).resolve()) if not _blank(item.get("pdf"))
               else source_pdf)

        start = end = None
        if not _blank(item.get("pdf_pages")):
            r = parse_range(item["pdf_pages"], where, errors)
            if r:
                start, end = r
        elif _blank(item.get("pdf")) and not any(k in item for k in REMOVED_KEYS):
            errors.append(f"{where}: needs pdf_pages (the PDF page where it starts)")

        out_of_order = item.get("out_of_order") is True
        if out_of_order and not (isinstance(item.get("pdf_pages"), list) and len(item["pdf_pages"]) == 2):
            errors.append(f"{where}: out_of_order needs both pages, pdf_pages: [start, end]")
        u = Unit(kind=kind, id=uid, title=str(title), pdf=pdf, pdf_start=start,
                 pdf_end=end, num=num, section_id=section_id, authors=authors,
                 printed_page=printed, where=where,
                 whole_file=start is None and not _blank(item.get("pdf")), out_of_order=out_of_order)
        units.append(u)
        return u

    # front matter
    fm = data.get("front_matter") or []
    for i, item in enumerate(fm, 1):
        default_id = "front" if len(fm) == 1 else f"front-{i:02d}"
        make_unit(item, "front_matter", f"front_matter[{i}]", default_id,
                  default_title="Front Matter")

    # sections or flat chapters
    if data.get("sections"):
        for si, sec in enumerate(data["sections"], 1):
            where = f"sections[{si}]"
            if not isinstance(sec, dict):
                errors.append(f"{where}: must be a mapping")
                continue
            _check_removed(sec, where, errors)
            for k in sec:
                if k not in SECTION_KEYS and k not in REMOVED_KEYS:
                    warnings.append(f"{where}: unknown field '{k}' (ignored)")
            sid = str(sec.get("id") if not _blank(sec.get("id")) else f"section-{si:02d}")
            if not ID_RE.match(sid):
                errors.append(f"{where}: id '{sid}' must be lowercase letters, digits and hyphens")
            stitle = sec.get("title")
            if not stitle:
                errors.append(f"{where}: title required")
                stitle = sid
            snum = str(sec.get("num") if not _blank(sec.get("num")) else to_roman(si))

            intro_id = None
            if not _blank(sec.get("intro")):
                iu = make_unit(sec["intro"], "section_intro", f"{where}.intro", sid,
                               section_id=sid, default_title=stitle)
                intro_id = iu.id if iu else None

            ch_ids = []
            chapters = sec.get("chapters") or []
            if not chapters:
                warnings.append(f"{where} ('{stitle}'): has no chapters")
            for ci, ch in enumerate(chapters, 1):
                cu = make_unit(ch, "chapter", f"{where}.chapters[{ci}]", None, section_id=sid)
                if cu:
                    ch_ids.append(cu.id)
            sections.append(Section(id=sid, num=snum, title=str(stitle),
                                    intro_id=intro_id, chapter_ids=ch_ids))
    else:
        for ci, ch in enumerate(data.get("chapters") or [], 1):
            make_unit(ch, "chapter", f"chapters[{ci}]", None)

    # back matter
    for i, item in enumerate(data.get("back_matter") or [], 1):
        make_unit(item, "back_matter", f"back_matter[{i}]", f"back-{i:02d}",
                  default_title="Back Matter")

    if not source_pdf:
        for u in units:
            if not u.pdf:
                errors.append(f"{u.where}: no PDF — set source.pdf, or give this entry its own pdf")
    if not any(u.kind == "chapter" for u in units):
        errors.append("No chapters defined")

    # excludes (PDF page numbers in the main source PDF)
    excludes: list[tuple[int, int]] = []
    for i, ex in enumerate(data.get("exclude") or [], 1):
        r = parse_range(ex.get("pdf_pages") if isinstance(ex, dict) else ex,
                        f"exclude[{i}]", errors)
        if r:
            excludes.append((r[0], r[1] if r[1] is not None else r[0]))

    # duplicate ids
    seen: dict[str, str] = {}
    for u in units:
        if u.id in seen:
            errors.append(f"{u.where}: id '{u.id}' already used at {seen[u.id]}")
        else:
            seen[u.id] = u.where
    sec_seen: set[str] = set()
    for s in sections:
        if s.id in sec_seen:
            errors.append(f"section id '{s.id}' is used more than once")
        sec_seen.add(s.id)
        if s.id in seen and s.intro_id != s.id:
            errors.append(f"section id '{s.id}' clashes with the id at {seen[s.id]}")

    return Structure(book=book, source_pdf=source_pdf, units=units, sections=sections,
                     excludes=excludes, errors=errors, warnings=warnings,
                     imported=isinstance(data.get("import"), dict))


def fill_and_check(st: Structure, use_pdf: bool = True) -> None:
    """Fill missing end pages, then run range and (optionally) PDF checks."""
    pdfs: dict[str, PdfText] = {}

    def get_pdf(path: str) -> PdfText | None:
        if not use_pdf or not path:
            return None
        if path not in pdfs:
            p = Path(path)
            if not p.exists():
                st.errors.append(f"PDF not found: {p}")
                pdfs[path] = None  # type: ignore
            else:
                try:
                    pdfs[path] = PdfText(p)
                except Exception as e:  # noqa: BLE001
                    st.errors.append(f"Could not open PDF {p}: {e}")
                    pdfs[path] = None  # type: ignore
        return pdfs[path]

    # Whole separate files
    for u in st.units:
        if u.pdf_start is None and u.pdf != st.source_pdf:
            doc = get_pdf(u.pdf)
            if doc is not None:
                u.pdf_start, u.pdf_end = 1, len(doc)
            elif not use_pdf:
                u.pdf_start = 1

    # Fill missing ends: next unit (same PDF) start - 1, or an exclude in between
    for idx, u in enumerate(st.units):
        if u.pdf_end is not None or u.pdf_start is None:
            continue
        if u.whole_file and not use_pdf:
            continue          # page count unknown without the PDF; checked when it's available
        nxt = next((v.pdf_start for v in st.units[idx + 1:]
                    if v.pdf == u.pdf and v.pdf_start is not None and not v.out_of_order), None)
        candidates = [nxt] if nxt is not None else []
        if u.pdf == st.source_pdf:
            candidates += [a for a, _ in st.excludes if a > u.pdf_start]
        if candidates:
            u.pdf_end = min(candidates) - 1
            u.end_was_filled = True
        else:
            doc = get_pdf(u.pdf)
            if doc is not None:
                u.pdf_end = len(doc)
                u.end_was_filled = True
            else:
                st.errors.append(f"{u.where} ('{u.title}'): last unit needs an end page "
                                 f"(or run with the PDF available)")

    # Order and range sanity
    by_pdf: dict[str, list[Unit]] = {}
    for u in st.units:
        if u.pdf_start is None or u.pdf_end is None:
            continue
        if u.pdf_start < 1:
            st.errors.append(f"{u.where} ('{u.title}'): starts at PDF page {u.pdf_start}, "
                             f"before page 1")
        if u.pdf_end < u.pdf_start:
            st.errors.append(f"{u.where} ('{u.title}'): ends (PDF {u.pdf_end}) before it starts "
                             f"(PDF {u.pdf_start})")
        by_pdf.setdefault(u.pdf, []).append(u)

    # Entries bound in the wrong place in the PDF (out_of_order) are left out of the order
    # checks; their pages, and excluded pages, don't count in the spacing check either.
    misplaced = [u for u in st.units if u.out_of_order and u.pdf_start is not None and u.pdf_end is not None]
    in_order = {k: [u for u in us if not u.out_of_order] for k, us in by_pdf.items()}

    def skipped_pdf_pages(path, lo, hi):          # pages in [lo, hi) that belong to no in-order entry
        n = sum(max(0, min(hi, m.pdf_end + 1) - max(lo, m.pdf_start)) for m in misplaced if m.pdf == path)
        if path == st.source_pdf:
            n += sum(max(0, min(hi, eb + 1) - max(lo, ea)) for ea, eb in st.excludes)
        return n

    # Printed vs PDF spacing between consecutive entries (no PDF needed)
    for path, us in in_order.items():
        for a, b in zip(us, us[1:]):
            if not (a.printed_page and b.printed_page
                    and a.printed_page.isdigit() and b.printed_page.isdigit()):
                continue
            pdf_gap = b.pdf_start - a.pdf_start - skipped_pdf_pages(path, a.pdf_start, b.pdf_start)
            between = st.units[st.units.index(a) + 1: st.units.index(b)]
            printed_gap = (int(b.printed_page) - int(a.printed_page)
                           - sum(m.page_count for m in between if m.out_of_order))
            if pdf_gap != printed_gap and pdf_gap > 0:
                extra = pdf_gap - printed_gap
                pl = lambda k: "page" if abs(k) == 1 else "pages"
                hint = (f"{extra} more PDF {pl(extra)} than printed {pl(extra)} — unnumbered pages "
                        f"(e.g. plates) inside '{a.title}', or a typo in one of the two entries"
                        if extra > 0 else
                        f"{-extra} fewer PDF {pl(extra)} than printed {pl(extra)} — probably a typo in "
                        f"pdf_pages or printed_page of one of the two entries")
                st.warnings.append(f"{a.where} → {b.where}: PDF pages advance {pdf_gap} but printed "
                                   f"pages advance {printed_gap}; {hint}")

    for m in misplaced:                               # a misplaced entry still mustn't overlap another
        for u in by_pdf.get(m.pdf, []):
            if u is not m and u.pdf_start <= m.pdf_end and m.pdf_start <= u.pdf_end:
                st.errors.append(f"{m.where} ('{m.title}', out_of_order) overlaps {u.where} ('{u.title}') "
                                 f"on PDF pages {max(m.pdf_start, u.pdf_start)}–{min(m.pdf_end, u.pdf_end)}")
    for path, us in in_order.items():
        for a, b in zip(us, us[1:]):
            if b.pdf_start < a.pdf_start:
                st.errors.append(f"{b.where} ('{b.title}') starts before the previous unit "
                                 f"'{a.title}' — entries must be in book order")
            elif b.pdf_start <= a.pdf_end:
                st.errors.append(f"{a.where} ('{a.title}') and {b.where} ('{b.title}') overlap "
                                 f"on PDF pages {b.pdf_start}–{min(a.pdf_end, b.pdf_end)}")
        if path == st.source_pdf:
            for (ea, eb) in st.excludes:
                for u in us:
                    if u.pdf_start <= eb and ea <= u.pdf_end:
                        st.errors.append(f"{u.where} ('{u.title}') overlaps excluded pages {ea}–{eb}")

    # PDF-dependent checks
    for path, us in by_pdf.items():
        doc = get_pdf(path)
        if doc is None:
            continue
        n = len(doc)
        for u in us:
            if u.pdf_end > n:
                st.errors.append(f"{u.where} ('{u.title}'): ends on PDF page {u.pdf_end}, "
                                 f"but the PDF has {n} pages")
        if path == st.source_pdf:
            covered = set()
            for u in us:
                covered.update(range(u.pdf_start, min(u.pdf_end, n) + 1))
            for ea, eb in st.excludes:
                covered.update(range(ea, eb + 1))
            missing = [p for p in range(1, n + 1) if p not in covered]
            for a, b in _runs(missing):
                st.warnings.append(f"PDF pages {a}–{b} are not in any entry or exclude "
                                   f"(they will be ignored)" if a != b else
                                   f"PDF page {a} is not in any entry or exclude (it will be ignored)")

        # Title check on each unit's first page, plus embedded page labels
        for u in us:
            if u.pdf_start > n or u.pdf_start < 1:
                continue
            u.pdf_label = doc.label(u.pdf_start)
            if (u.printed_page and u.pdf_label
                    and u.printed_page.lower() != u.pdf_label.strip().lower()):
                st.warnings.append(f"{u.where} ('{u.title}'): printed_page is '{u.printed_page}' but "
                                   f"the PDF labels page {u.pdf_start} as '{u.pdf_label}'")
            if u.kind == "front_matter":
                u.check = "skipped"
                continue
            text = doc.text(u.pdf_start)
            if not text.strip():
                u.check = "no text layer"
                continue
            score = title_score(u.title, text)
            if score >= 0.6:
                u.check = "OK"
                continue
            best_page, best_score = None, score
            for p in range(max(1, u.pdf_start - 4), min(n, u.pdf_start + 4) + 1):
                if p == u.pdf_start:
                    continue
                s = title_score(u.title, doc.text(p))
                if s > best_score:
                    best_page, best_score = p, s
            if best_page and best_score >= 0.6:
                delta = best_page - u.pdf_start
                u.check = f"CHECK: title found on PDF p.{best_page} ({delta:+d})"
                st.warnings.append(f"{u.where} ('{u.title}'): title not on PDF page {u.pdf_start} "
                                   f"but found on {best_page} — check the start page ({delta:+d})")
            else:
                u.check = "CHECK: title not found nearby"
                st.warnings.append(f"{u.where} ('{u.title}'): title not found on or near PDF page "
                                   f"{u.pdf_start} — verify the start page by eye")

    for doc in pdfs.values():
        if doc is not None:
            doc.close()


def _runs(nums: list[int]):
    if not nums:
        return
    start = prev = nums[0]
    for x in nums[1:]:
        if x == prev + 1:
            prev = x
            continue
        yield start, prev
        start = prev = x
    yield start, prev


def resolve(yaml_path: Path, use_pdf: bool = True) -> Structure:
    st = load_structure(yaml_path)
    if st.imported and use_pdf and st.source_pdf and not Path(st.source_pdf).exists():
        # an imported book's text comes from its earlier build: the PDF is only needed
        # to check page boundaries, so its absence isn't an error after the import
        use_pdf = False
        st.warnings.append("the PDF isn't here, so the page checks were skipped (fine for an imported book)")
    if not st.errors or st.units:
        fill_and_check(st, use_pdf=use_pdf)
    return st


# ── Report ──────────────────────────────────────────────────────────────────

def print_report(st: Structure) -> None:
    title = st.book.get("title", "(untitled)")
    print(f"\n{title}  [{st.book.get('id', '?')}]")
    print(f"Source PDF: {st.source_pdf or '(none)'}\n")

    header = f"{'ID':<14} {'KIND':<14} {'PRINTED':>7} {'PDF PAGES':>13} {'LEN':>5}  CHECK / TITLE"
    print(header)
    print("-" * len(header))
    current_section = None
    for u in st.units:
        if u.section_id and u.section_id != current_section:
            current_section = u.section_id
            sec = next((s for s in st.sections if s.id == current_section), None)
            if sec:
                print(f"  Section {sec.num}: {sec.title}")
        elif not u.section_id and current_section:
            current_section = None
        printed = u.printed_page or (f"({u.pdf_label})" if u.pdf_label else "-")
        rng = (f"{u.pdf_start}–{u.pdf_end}" if u.pdf_start is not None and u.pdf_end is not None
               else "whole file" if u.whole_file else "?")
        if u.end_was_filled:
            rng += "*"
        file_note = "" if u.pdf == st.source_pdf else f"  [{Path(u.pdf).name}]"
        check = u.check or "-"
        print(f"{u.id:<14} {u.kind:<14} {printed:>7} {rng:>13} {u.page_count:>5}  "
              f"{check:<8} {u.title[:60]}{file_note}")
    if st.excludes:
        print("\nExcluded PDF pages: " + ", ".join(f"{a}–{b}" for a, b in st.excludes))
    print("\n* end page filled in automatically from the next entry")

    chapters = [u for u in st.units if u.kind == "chapter"]
    print(f"\n{len(chapters)} chapters, {len(st.sections)} sections, "
          f"{sum(u.page_count for u in st.units)} pages to convert")

    if st.warnings:
        print(f"\nWARNINGS ({len(st.warnings)}):")
        for w in st.warnings:
            print(f"  - {w}")
    if st.errors:
        print(f"\nERRORS ({len(st.errors)}):")
        for e in st.errors:
            print(f"  - {e}")
        print("\nResult: FAILED — fix the errors above and run again.")
    else:
        print("\nResult: OK" + (" (review the warnings)" if st.warnings else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Validate and resolve a book structure file")
    ap.add_argument("yaml", type=Path, help="Path to book.yaml")
    ap.add_argument("--no-pdf", action="store_true",
                    help="Skip checks that need the PDF (page count, gaps, title check)")
    ap.add_argument("--json", type=Path, help="Write the resolved structure to this JSON file")
    args = ap.parse_args(argv)

    if not args.yaml.exists():
        print(f"File not found: {args.yaml}", file=sys.stderr)
        return 1

    st = resolve(args.yaml, use_pdf=not args.no_pdf)
    print_report(st)

    if args.json and not st.errors:
        args.json.write_text(json.dumps(st.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nResolved structure written to {args.json}")
    return 1 if st.errors else 0


if __name__ == "__main__":
    sys.exit(main())
