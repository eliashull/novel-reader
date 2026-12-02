#!/usr/bin/env python3
"""
export.py — the retrieval export, written by build.py (Step 4) alongside the reader.

For each book it writes exports/<book-id>/:

    sections.jsonl   one line per heading-level section: the citable unit
    passages.jsonl   one line per retrieval passage (300–800 words, split at paragraphs)
    manifest.json    book, build date, counts, sha256 of each file, changes since the last export

Sections are read from the same HTML the reader shows, in the same build, so the
export and the reader's contents can't drift apart. deep_link is the reader's own
link to the section.

Section ids are <book-id>/<entry-id>/<anchor>, where the anchor is the heading's id
in the reader. Once a book's ids are locked (build.py --lock-ids), books/<id>/section-ids.json
keeps every id stable: a reworded heading keeps its id and its reader anchor, a removed
section's id is retired and never reused, and new sections get new ids.

Curriculum tags are merged in from books/<id>/curriculum-tags.json if it exists
(a JSON object {section_id: [tags]}, or JSON lines {"section_id": …, "curriculum_tags": […]}).
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import html as html_lib
import json
import math
import re
from html.parser import HTMLParser
from pathlib import Path

PASSAGE_MAX_WORDS = 800
PASSAGE_MIN_WORDS = 300
DEFAULT_READER_URL = "https://novel.utah.edu/library/reader/"


# ── Reading the reader's HTML in order ──────────────────────────────────────

class _Stream(HTMLParser):
    """Walks a chapter's HTML and yields, in reading order:
       ("page", label) · ("heading", level, id, text) · ("block", text, start_page, end_page, figure_id)"""

    def __init__(self, start_page):
        super().__init__(convert_charrefs=True)
        self.items: list[tuple] = []
        self.page = start_page
        self.h = None                      # [level, id, parts]
        self.fig = None                    # {"id", "cap": parts}
        self.in_cap = False
        self.tab = None                    # {"cap", "rows", "row", "cell", "in_caption"}
        self.buf = None                    # parts of the current paragraph or list item
        self.buf_start = None
        self.sup = None                    # {"kind", "parts"}
        self.skip = 0
        self.skip_span = False

    # where text goes right now
    def _sink(self):
        if self.h is not None:
            return self.h[2]
        if self.fig is not None:
            return self.fig["cap"] if self.in_cap else None
        if self.tab is not None:
            return self.tab["cell"]
        return self.buf

    def _flush(self):
        if self.buf is not None:
            text = " ".join("".join(self.buf).split())
            if text:
                self.items.append(("block", text, self.buf_start, self.page, None))
        self.buf = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if "pagebreak" in cls.split():
            label = (a.get("aria-label") or "")
            if label.startswith("Page "):
                self.page = label[5:]
                if self.buf is None and self.h is None and self.fig is None and self.tab is None:
                    self.items.append(("page", self.page))
            return
        if re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self.h = [int(tag[1]), a.get("id"), []]
            return
        if tag == "a" and "footnote-back" in cls:
            self.skip += 1
            return
        if tag == "span" and "ref-label" in cls:          # "241a." shown for a lettered reference:
            self.skip_span = True                          # the anchor already gives "[241a] "
            return
        if tag == "span" and "footnote-label" in cls:     # "Note 3" before a note shown in place
            sink = self._sink()
            if sink is not None:
                sink.append(f"[Note {a.get('data-note', '')}] ")
            self.skip_span = True
            return
        if tag == "sup":
            self.sup = {"kind": "note" if "fn-ref" in cls else None, "parts": []}
            return
        if tag == "a" and self.sup is not None and "cite" in cls:
            self.sup["kind"] = "cite"
            return
        if tag == "span" and "ref-anchor" in cls:
            sink = self._sink()
            if sink is not None:
                # "ref-12" -> "[12] "; a number printed twice ("ref-2-2") is still "[2] "
                sink.append(f"[{re.sub(r'-\d+$', '', (a.get('id') or 'ref-')[4:])}] ")
            return
        if tag == "br":
            sink = self._sink()
            if sink is not None:
                sink.append(" ")
            return
        if self.h is not None:
            return
        if tag == "figure":
            self._flush()
            self.fig = {"id": a.get("id"), "cap": []}
            return
        if self.fig is not None:
            if tag == "figcaption":
                self.in_cap = True
            elif tag == "p" and self.in_cap and self.fig["cap"]:
                self.fig["cap"].append(" ")
            return
        if tag == "table":
            self._flush()
            self.tab = {"cap": "", "rows": [], "row": None, "cell": None, "in_caption": False}
            return
        if self.tab is not None:
            if tag == "caption":
                self.tab["cell"], self.tab["in_caption"] = [], True
            elif tag == "tr":
                self.tab["row"] = []
            elif tag in ("td", "th"):
                self.tab["cell"] = []
            return
        if tag in ("p", "li", "dt", "dd"):
            self._flush()
            self.buf, self.buf_start = [], self.page

    def handle_endtag(self, tag):
        if self.skip and tag == "a":
            self.skip -= 1
            return
        if self.skip_span and tag == "span":
            self.skip_span = False
            return
        if self.h is not None and tag == f"h{self.h[0]}":
            text = " ".join("".join(self.h[2]).split())
            self.items.append(("heading", self.h[0], self.h[1], text))
            self.h = None
            return
        if tag == "sup" and self.sup is not None:
            text = " ".join("".join(self.sup["parts"]).split())
            kind, self.sup = self.sup["kind"], None
            sink = self._sink()
            if sink is not None and text:
                if kind == "cite":
                    sink.append(f"[{text}]")
                elif kind == "note":
                    sink.append(f"[note {text}]")
                elif re.fullmatch(r"[−\-+]?[\w.,/]{1,8}", text):
                    sink.append(f"^{text}")
                else:
                    sink.append(text)
            return
        if self.fig is not None:
            if tag == "figcaption":
                self.in_cap = False
            elif tag == "figure":
                fid = self.fig["id"]
                cap = " ".join("".join(self.fig["cap"]).split())
                m = re.match(r"fig-(\d+-\d+)", fid or "")
                label = m.group(1) if m else ""
                cap = re.sub(r"^(?:Figure|Fig\.)\s+[\d.\-–]+\.?\s*", "", cap)
                if cap or label:
                    text = (f"[Figure {label}] " if label else "[Figure] ") + cap
                    self.items.append(("block", text.strip(), self.page, self.page, fid))
                self.fig = None
            return
        if self.tab is not None:
            t = self.tab
            if tag == "caption":
                t["cap"] = " ".join("".join(t["cell"] or []).split())
                t["cell"], t["in_caption"] = None, False
            elif tag in ("td", "th") and t["cell"] is not None:
                if t["row"] is not None:
                    t["row"].append(" ".join("".join(t["cell"]).split()))
                t["cell"] = None
            elif tag == "tr" and t["row"] is not None:
                if any(c for c in t["row"]):
                    t["rows"].append(" | ".join(t["row"]))
                t["row"] = None
            elif tag == "table":
                self._emit_table(t)
                self.tab = None
            return
        if tag in ("p", "li", "dt", "dd"):
            self._flush()

    def _emit_table(self, t):
        m = re.match(r"Table\s+(\d+(?:[-–.]\d+)*)\.?\s*(.*)", t["cap"])
        label = f"[Table {m.group(1)}] {m.group(2)}".strip() if m else (f"[Table] {t['cap']}".strip())
        # long tables are split by rows so no passage runs far past the limit
        rows = []
        for row in t["rows"]:                          # a row longer than a passage: split between cells
            if len(row.split()) <= PASSAGE_MAX_WORDS:
                rows.append(row)
                continue
            part = []
            for cell in row.split(" | "):
                if part and len(" | ".join(part + [cell]).split()) > PASSAGE_MAX_WORDS:
                    rows.append(" | ".join(part))
                    part = []
                part.append(cell)
            if part:
                rows.append(" | ".join(part))
        chunk, words, first = [], len(label.split()), True
        for row in rows:
            w = len(row.split())
            if chunk and words + w > PASSAGE_MAX_WORDS:
                self.items.append(("block", (label if first else label + " (continued)") + "\n" + "\n".join(chunk),
                                   self.page, self.page, None))
                chunk, words, first = [], len(label.split()), False
            chunk.append(row)
            words += w
        if chunk or first:
            self.items.append(("block", (label if first else label + " (continued)") + ("\n" + "\n".join(chunk) if chunk else ""),
                               self.page, self.page, None))

    def handle_data(self, data):
        if self.skip or self.skip_span:
            return
        if self.sup is not None:
            self.sup["parts"].append(data)
            return
        sink = self._sink()
        if sink is not None:
            sink.append(data)

    def close(self):
        super().close()
        self._flush()


def _page_value(label):
    if label is None:
        return None
    return int(label) if str(label).isdigit() else str(label)


def entry_sections(book: dict, unit, section_label: str | None, html: str, reader_url: str,
                   references_re: re.Pattern) -> list[dict]:
    """Sections of one entry, in reading order, with their own text blocks."""
    st = _Stream(unit.printed_page)
    st.feed(html)
    st.close()
    book_id = book["id"]
    if unit.kind == "chapter" and isinstance(unit.num, int):
        entry_label = f"Chapter {unit.num}: {unit.title}"
    else:
        entry_label = unit.title
    root_path = ([section_label] if section_label else []) + [entry_label]
    base_link = f"{reader_url}?book={book_id}#{unit.id}"

    sections: list[dict] = []
    stack: list[dict] = []
    page = unit.printed_page

    def new_section(level, anchor, text):
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        if level == 1 or parent is None:
            sec = {"anchor": None, "level": 1, "heading": unit.title, "path": list(root_path), "parent": None}
        else:
            sec = {"anchor": anchor, "level": level, "heading": text,
                   "path": parent["path"] + [text], "parent": parent}
        sec.update({"page_start": page, "blocks": [], "figures": [], "entry": unit.id, "link_base": base_link})
        stack.append(sec)
        sections.append(sec)
        return sec

    for it in st.items:
        if it[0] == "page":
            page = it[1]
        elif it[0] == "heading":
            _, level, anchor, text = it
            new_section(level, anchor, text)
        else:
            _, text, start, end, fig = it
            if not stack:
                new_section(1, None, unit.title)
            cur = stack[-1]
            cur["blocks"].append((text, start, end))
            if fig:
                cur["figures"].append(fig)
            page = end
    for s in sections:
        s["is_references"] = bool(references_re.match(s["heading"] or "")) and s["level"] > 1
    return sections


def split_passages(blocks: list[tuple]) -> list[list[tuple]]:
    """Split a section's paragraphs into passages of at most ~800 words, never
    splitting a paragraph. Of all the ways to do that, pick the one with the fewest
    passages under 300 words, then the fewest passages, then the most even sizes."""
    if not blocks:
        return []
    # a note shown in place stays in the same passage as the paragraph before it
    units: list[list[tuple]] = []
    for b in blocks:
        if units and b[0].startswith("[Note "):
            units[-1].append(b)
        else:
            units.append([b])
    return [[b for u in part for b in u] for part in _partition(units)]


def _partition(blocks: list[list[tuple]]) -> list[list[list[tuple]]]:
    """The optimal split for split_passages(); each item is a paragraph and its notes."""
    sizes = [sum(len(b[0].split()) for b in u) for u in blocks]
    total = sum(sizes)
    if total <= PASSAGE_MAX_WORDS:
        return [blocks]
    n = len(blocks)
    pre = [0]
    for w in sizes:
        pre.append(pre[-1] + w)

    def fits(i, j):  # blocks i..j-1 as one passage (a lone oversized paragraph is allowed)
        return j - i == 1 or pre[j] - pre[i] <= PASSAGE_MAX_WORDS

    # fewest passages possible: fill each one greedily up to the limit
    k_min, run = 1, 0
    for w in sizes:
        if run and run + w > PASSAGE_MAX_WORDS:
            k_min, run = k_min + 1, 0
        run += w
    best = None
    for k in range(k_min, min(n, k_min + 3) + 1):
        target = total / k
        INF = (float("inf"), float("inf"))
        # cost[j][i] = (passages under the minimum, squared deviation) for first i blocks in j passages
        cost = [[INF] * (n + 1) for _ in range(k + 1)]
        back = [[0] * (n + 1) for _ in range(k + 1)]
        cost[0][0] = (0, 0.0)
        for j in range(1, k + 1):
            for i in range(j, n - (k - j) + 1):
                for h in range(i - 1, j - 2, -1):
                    if not fits(h, i):
                        break
                    prev = cost[j - 1][h]
                    if prev[0] == float("inf"):
                        continue
                    w = pre[i] - pre[h]
                    c = (prev[0] + (w < PASSAGE_MIN_WORDS), prev[1] + (w - target) ** 2)
                    if c < cost[j][i]:
                        cost[j][i], back[j][i] = c, h
        if cost[k][n][0] == float("inf"):
            continue
        score = (cost[k][n][0], k, cost[k][n][1])
        if best is None or score < best[0]:
            cuts, i = [], n
            for j in range(k, 0, -1):
                cuts.append((back[j][i], i))
                i = back[j][i]
            best = (score, [blocks[a:b] for a, b in reversed(cuts)])
        if cost[k][n][0] == 0:
            break  # more passages can't do better than none too small
    return best[1] if best else [blocks]


# ── Stable section ids ──────────────────────────────────────────────────────

def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def heading_similarity(a: str, b: str) -> float:
    """How likely two headings are the same section, reworded: the better of
    character similarity and word containment ("Hyperopia" / "Hyperopia and Small Discs")."""
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    chars = difflib.SequenceMatcher(None, a, b).ratio()
    wa, wb = set(a.split()), set(b.split())
    contain = len(wa & wb) / min(len(wa), len(wb))
    return max(chars, contain)


def match_in_order(old: list[str], new: list[str], threshold: float = 0.6) -> list[tuple[int, int]]:
    """Pair old and new headings in reading order by best similarity."""
    pairs, start = [], 0
    for i, o in enumerate(old):
        best, best_score = None, threshold
        for j in range(start, len(new)):
            sc = heading_similarity(o, new[j])
            if sc >= best_score and (best is None or sc > best_score):
                best, best_score = j, sc
        if best is not None:
            pairs.append((i, best))
            start = best + 1
    return pairs


class IdLock:
    """books/<id>/section-ids.json: the section ids a book has published."""

    def __init__(self, path: Path, book_id: str):
        self.path = path
        self.book_id = book_id
        self.data = None
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
        self.changes: list[str] = []
        self.dirty = False

    @property
    def locked(self) -> bool:
        return self.data is not None

    def create(self):
        self.data = {"book_id": self.book_id,
                     "locked_at": dt.datetime.now().isoformat(timespec="seconds"),
                     "about": "Published section ids for this book. Kept by pipeline/build.py; "
                              "don't edit by hand. See docs/05-retrieval-export.md.",
                     "entries": {}, "retired": []}
        self.dirty = True

    def _all_anchors(self, entry: str) -> set:
        used = {s["anchor"] for s in self.data["entries"].get(entry, [])}
        used |= {r["section_id"].split("/", 2)[2] for r in self.data["retired"]
                 if r["section_id"].count("/") == 2 and r["section_id"].split("/")[1] == entry}
        return used

    def apply(self, entry: str, current: list[tuple]) -> dict:
        """current: [(anchor, heading, level)] in order. Returns {current anchor: locked anchor}."""
        if not self.locked:
            return {a: a for a, _, _ in current}
        old = self.data["entries"].get(entry)
        now = dt.datetime.now().isoformat(timespec="seconds")
        if old is None:                                        # a new entry: lock it as it is
            self.data["entries"][entry] = [{"anchor": a, "heading": h, "level": lv} for a, h, lv in current]
            self.dirty = True
            if current:
                self.changes.append(f"{entry}: {len(current)} new section(s) locked")
            return {a: a for a, _, _ in current}

        okeys = [f"{o['level']}|{_norm(o['heading'])}" for o in old]
        ckeys = [f"{lv}|{_norm(h)}" for _, h, lv in current]
        pairs = {}                                            # current index -> old index
        sm = difflib.SequenceMatcher(None, okeys, ckeys, autojunk=False)
        added, retired = [], []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    pairs[j1 + k] = i1 + k
                continue
            oi, cj = list(range(i1, i2)), list(range(j1, j2))
            matched = match_in_order([old[i]["heading"] for i in oi], [current[j][1] for j in cj])
            for a, b in matched:                              # reworded or re-levelled headings
                pairs[cj[b]] = oi[a]
            retired += [oi[a] for a in range(len(oi)) if a not in {x for x, _ in matched}]
            added += [cj[b] for b in range(len(cj)) if b not in {y for _, y in matched}]

        mapping, new_list = {}, []
        used = self._all_anchors(entry)
        taken = set()
        for j, (anchor, heading, level) in enumerate(current):
            if j in pairs:
                o = old[pairs[j]]
                final = o["anchor"]
                if _norm(o["heading"]) != _norm(heading):
                    self.changes.append(f"{entry}: '{o['heading']}' reworded as '{heading}' "
                                        f"— keeps id {self.book_id}/{entry}/{final}")
                elif o["level"] != level:
                    self.changes.append(f"{entry}: '{heading}' moved from H{o['level']} to H{level} "
                                        f"— keeps id {self.book_id}/{entry}/{final}")
            else:
                final = anchor
                k = 2
                while final in used or final in taken:
                    final = f"{anchor}-{k}"
                    k += 1
                self.changes.append(f"{entry}: new section '{heading}' — id {self.book_id}/{entry}/{final}")
            taken.add(final)
            mapping[anchor] = final
            new_list.append({"anchor": final, "heading": heading, "level": level})
        for i in sorted(retired):
            o = old[i]
            sid = f"{self.book_id}/{entry}/{o['anchor']}"
            self.data["retired"].append({"section_id": sid, "heading": o["heading"], "retired_at": now})
            self.changes.append(f"{entry}: section '{o['heading']}' removed — id {sid} retired")
        if new_list != old:
            self.data["entries"][entry] = new_list
            self.dirty = True
        return mapping

    def retire_entries(self, keep: set):
        for entry in [e for e in self.data["entries"] if e not in keep]:
            now = dt.datetime.now().isoformat(timespec="seconds")
            for o in self.data["entries"].pop(entry):
                self.data["retired"].append({"section_id": f"{self.book_id}/{entry}/{o['anchor']}",
                                             "heading": o["heading"], "retired_at": now})
            self.data["retired"].append({"section_id": f"{self.book_id}/{entry}", "heading": entry,
                                         "retired_at": now})
            self.changes.append(f"entry {entry} removed from the book — its ids are retired")
            self.dirty = True

    def save(self):
        if self.locked and self.dirty:
            self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            self.dirty = False


def rewrite_anchors(html: str, mapping: dict) -> str:
    """Give headings their locked ids (and fix links to them)."""
    changes = {a: b for a, b in mapping.items() if a and b and a != b}
    if not changes:
        return html
    tokens = {a: f"\x00ANCHOR{i}\x00" for i, a in enumerate(changes)}
    for a, tok in tokens.items():
        html = re.sub(rf'(<h[1-6] id=)"{re.escape(a)}"', rf'\1"{tok}"', html)
        html = html.replace(f'href="#{a}"', f'href="#{tok}"')
    for a, tok in tokens.items():
        html = html.replace(tok, changes[a])
    return html


# ── Writing the export ──────────────────────────────────────────────────────

def load_tags(path: Path) -> dict:
    """{section_id: [tags]} from a JSON object, a JSON list of records, or JSON lines."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        return {k: list(v) for k, v in data.items()}
    tags: dict = {}
    for rec in data:
        tags.setdefault(rec["section_id"], []).extend(rec.get("curriculum_tags", []))
    return tags


def build_records(book: dict, entries: list[list[dict]], tags: dict) -> tuple[list[dict], list[dict]]:
    sections_out, passages_out = [], []
    order = 0
    for secs in entries:
        ids = {}
        for s in secs:
            sid = f"{book['id']}/{s['entry']}" + (f"/{s['anchor']}" if s["anchor"] else "")
            ids[id(s)] = sid
        for s in secs:
            order += 1
            sid = ids[id(s)]
            text = "\n\n".join(b[0] for b in s["blocks"])
            link = s["link_base"] + (f"/{s['anchor']}" if s["anchor"] else "")
            end = s["blocks"][-1][2] if s["blocks"] else s["page_start"]
            sections_out.append({
                "section_id": sid,
                "book_id": book["id"],
                "book_title": book.get("title"),
                "edition": book.get("edition"),
                "heading_path": s["path"],
                "heading": s["heading"],
                "level": s["level"],
                "parent_section_id": ids[id(s["parent"])] if s["parent"] is not None else None,
                "order": order,
                "deep_link": link,
                "page_start": _page_value(s["page_start"]),
                "page_end": _page_value(end),
                "curriculum_tags": tags.get(sid, []),
                "word_count": len(text.split()),
                "figure_ids": [f"{book['id']}/{s['entry']}/{f}" for f in s["figures"]],
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            })
            for i, chunk in enumerate(split_passages(s["blocks"]), 1):
                ptext = "\n\n".join(b[0] for b in chunk)
                rec = {
                    "passage_id": f"{sid}/p{i:02d}",
                    "section_id": sid,
                    "book_id": book["id"],
                    "heading_path": s["path"],
                    "deep_link": link,
                    "order": i,
                    "page_start": _page_value(chunk[0][1]),
                    "page_end": _page_value(chunk[-1][2]),
                    "text": ptext,
                    "word_count": len(ptext.split()),
                }
                if s["is_references"]:
                    rec["kind"] = "references"
                passages_out.append(rec)
    return sections_out, passages_out


def write_export(out_dir: Path, book: dict, sections: list[dict], passages: list[dict],
                 ids_locked: bool, lock_changes: list[str], orphan_tags: list[str]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    previous = {}
    prev_file = out_dir / "sections.jsonl"
    if prev_file.exists():
        for line in prev_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                previous[r["section_id"]] = r["heading"]
    files = {}
    for name, rows in (("sections.jsonl", sections), ("passages.jsonl", passages)):
        data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
        (out_dir / name).write_bytes(data)
        files[name] = hashlib.sha256(data).hexdigest()
    now_ids = {r["section_id"]: r["heading"] for r in sections}
    changes = {
        "added": sorted(set(now_ids) - set(previous)) if previous else [],
        "removed": sorted(set(previous) - set(now_ids)),
        "reworded": sorted(k for k in set(now_ids) & set(previous) if now_ids[k] != previous[k]),
    }
    manifest = {
        "book_id": book["id"],
        "book_title": book.get("title"),
        "edition": book.get("edition"),
        "parse_date": dt.datetime.now().isoformat(timespec="seconds"),
        "section_count": len(sections),
        "passage_count": len(passages),
        "ids_locked": ids_locked,
        "sha256": files,
        "changes_since_last_export": changes if previous else None,
        "lock_changes": lock_changes,
        "curriculum_tags_without_section": orphan_tags,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                           encoding="utf-8")
    return manifest
