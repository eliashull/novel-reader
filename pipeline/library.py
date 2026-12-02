#!/usr/bin/env python3
"""
library.py — Step 5: the library page.

Builds the library page, site/index.html, from the books already built into
site/books/ (Step 4). The site/ folder is the whole /library section of the website:

    site/index.html        the library page      https://novel.utah.edu/library/
    site/reader/           the reader            https://novel.utah.edu/library/reader/?book=…
    site/books/<id>/       each built book

The page lists every book, with its description, authors, contents and a link
into the reader, and one search box across all of them.

    python pipeline/library.py                 # site/ in the current folder
    python pipeline/library.py --site D:\\site

build.py runs this automatically after every book build, so the library is
always up to date; run it yourself after changing library.yaml.

The page is generated as plain HTML: the list of books is there even without
JavaScript. library.js adds the search and the subject filter.

Site-wide settings (title, introduction, books listed as coming soon, the order
of the books, footer) are read from library.yaml next to site/ if it exists.
See docs/06-library.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import shutil
import sys
from pathlib import Path

LIBRARY_VERSION = 1

DEFAULTS = {
    "title": "NOVEL Clinical Library",
    "eyebrow": "Neuro-Ophthalmology Virtual Education Library",
    "intro": "Authoritative reference texts for neuro-ophthalmology and related disciplines.",
    "home_url": "https://novel.utah.edu/",
    "reader_url": "reader/",
    "books_path": "books/",
    "footer": "NOVEL — Neuro-Ophthalmology Virtual Education Library",
    "order": [],                  # book ids in the order to list them; the rest follow by title
    "coming_soon": [],            # [{title, edition, authors, editors, subject, description, cover}]
}

ICONS = {
    "chapters": '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="none" '
                'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                '<path d="M2 4h6a4 4 0 0 1 4 4v13a3 3 0 0 0-3-3H2z"/><path d="M22 4h-6a4 4 0 0 0-4 4v13a3 3 0 0 1 3-3h7z"/></svg>',
    "figures": '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="none" '
               'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
               '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/>'
               '<polyline points="21 15 16 10 5 21"/></svg>',
    "tables": '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="none" '
              'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
              '<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M3 10h18M3 15h18M10 4v16"/></svg>',
    "search": '<svg aria-hidden="true" focusable="false" width="20" height="20" viewBox="0 0 24 24">'
              '<circle cx="11" cy="11" r="7" stroke="currentColor" stroke-width="2.2" fill="none"/>'
              '<path d="M20 20l-4-4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
    "moon": '<svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" width="20" height="20">'
            '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" stroke="currentColor" stroke-width="2" '
            'fill="none" stroke-linejoin="round"/></svg>',
    "continue": '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="none" '
                'stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
                '<polyline points="9 18 15 12 9 6"/></svg>',
}

e = html.escape


# ── Reading the built books ─────────────────────────────────────────────────

def _names(value) -> list[str]:
    if not value:
        return []
    return [str(v) for v in (value if isinstance(value, list) else [value]) if str(v).strip()]


def _subjects(book: dict) -> list[str]:
    subs = _names(book.get("subjects")) or _names(book.get("subject"))
    return subs


def entry_label(entry: dict) -> str:
    if entry.get("kind") == "chapter" and entry.get("num") not in (None, ""):
        return f"Chapter {entry['num']}: {entry['title']}"
    return entry["title"]


def collect(site: Path) -> tuple[list[dict], list[str]]:
    """Every book in site/books/ whose book.json is readable. Returns (books, notes)."""
    books, notes = [], []
    root = site / "books"
    if not root.exists():
        return books, notes
    for manifest in sorted(root.glob("*/book.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            notes.append(f"{manifest.parent.name}: book.json couldn't be read ({err}) — left out")
            continue
        book = data.get("book") or {}
        if not book.get("id") or not book.get("title"):
            notes.append(f"{manifest.parent.name}: book.json has no id or title — left out")
            continue
        if book.get("listed") is False:
            notes.append(f"{book['id']}: listed: false in book.yaml — not shown in the library "
                         f"(the reader still opens it by its link)")
            continue
        entries = data.get("entries") or []
        sections = data.get("sections") or []
        books.append({
            "id": book["id"],
            "title": book["title"],
            "subtitle": book.get("subtitle"),
            "edition": book.get("edition"),
            "year": book.get("year"),
            "authors": _names(book.get("authors")),
            "editors": _names(book.get("editors")),
            "subjects": _subjects(book),
            "description": " ".join(str(book.get("description") or "").split()),
            "copyright": book.get("copyright"),
            "language": book.get("language") or "en",
            "chapters": sum(1 for x in entries if x.get("kind") == "chapter"),
            "figures": sum(int(x.get("figures") or 0) for x in entries),
            "tables": sum(int(x.get("tables") or 0) for x in entries),
            "entries": [{"id": x["id"], "kind": x.get("kind"), "num": x.get("num"), "title": x["title"],
                         "section_id": x.get("section_id")} for x in entries],
            "sections": [{"id": s["id"], "num": s.get("num"), "title": s["title"]} for s in sections],
            "built_at": data.get("built_at"),
            "cover": _cover_of(book, manifest.parent),
        })
    return books, notes


def _cover_of(book: dict, folder: Path) -> dict | None:
    c = book.get("cover")
    if isinstance(c, dict) and c.get("src") and (folder / c["src"]).exists():
        return {"src": c["src"], "width": c.get("width"), "height": c.get("height")}
    return None


def soon_cover(c: dict, cfg_dir: Path, out_dir: Path, notes: list[str]) -> dict | None:
    """A coming-soon book's `cover:` image (relative to library.yaml) -> site/covers/."""
    src = c.get("cover")
    if not src:
        return None
    path = Path(src) if Path(src).is_absolute() else cfg_dir / src
    if not path.exists():
        notes.append(f"library.yaml: cover not found for '{c['title']}': {path}")
        return None
    try:
        from PIL import Image
        im = Image.open(path)
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        im.thumbnail((320, 480), Image.LANCZOS)
        name = "".join(ch if ch.isalnum() else "-" for ch in str(c["title"]).lower()).strip("-")[:60] + ".webp"
        (out_dir / "covers").mkdir(parents=True, exist_ok=True)
        im.save(out_dir / "covers" / name, "WEBP", quality=85, method=4)
        return {"url": f"covers/{name}", "width": im.width, "height": im.height}
    except Exception as err:  # noqa: BLE001
        notes.append(f"library.yaml: couldn't use the cover for '{c['title']}' ({err})")
        return None


def cover_html(title: str, cover_url: str | None, width=None, height=None) -> str:
    """The cover thumbnail, or a typographic stand-in so every card looks alike.
    Decorative: the title is right beside it, so it isn't announced twice."""
    if cover_url:
        size = f' width="{int(width)}" height="{int(height)}"' if width and height else ""
        return (f'<div class="book-cover" aria-hidden="true"><img src="{e(cover_url)}" alt=""{size} '
                f'loading="lazy" decoding="async"></div>')
    return (f'<div class="book-cover book-cover-blank" aria-hidden="true">'
            f'<span class="cover-title">{e(title)}</span></div>')


def load_config(path: Path | None) -> tuple[dict, list[str]]:
    cfg, notes = dict(DEFAULTS), []
    if path and path.exists():
        import yaml
        try:
            user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as err:
            notes.append(f"{path.name}: couldn't be read ({err}) — using the defaults")
            user = {}
        if not isinstance(user, dict):
            notes.append(f"{path.name}: should be a set of settings — using the defaults")
            user = {}
        for k, v in user.items():
            if k not in DEFAULTS:
                notes.append(f"{path.name}: unknown setting '{k}' (ignored)")
            elif v is not None:
                cfg[k] = v
    cfg["coming_soon"] = [c for c in (cfg.get("coming_soon") or []) if isinstance(c, dict) and c.get("title")]
    return cfg, notes


def order_books(books: list[dict], order: list) -> list[dict]:
    rank = {str(b): i for i, b in enumerate(order or [])}
    return sorted(books, key=lambda b: (rank.get(b["id"], len(rank)), b["title"].lower()))


# ── HTML ────────────────────────────────────────────────────────────────────

def _join_names(names: list[str]) -> str:
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def people_line(b: dict) -> str:
    if b.get("authors"):
        return _join_names(b["authors"])
    if b.get("editors"):
        return "Edited by " + _join_names(b["editors"])
    return ""


def edition_line(b: dict) -> str:
    parts = []
    ed = str(b.get("edition") or "").strip()
    if ed:
        parts.append(ed if ("ed" in ed.lower()) else f"{ed} edition")
    if b.get("year"):
        parts.append(str(b["year"]))
    return " · ".join(parts)


def reader_link(cfg: dict, book_id: str, entry: str | None = None) -> str:
    url = f"{cfg['reader_url']}?book={book_id}"
    return url + (f"#{entry}" if entry else "")


def book_card(b: dict, cfg: dict) -> str:
    title_id = f"book-{b['id']}"
    subjects = ", ".join(b["subjects"])
    out = [f'<li class="book" data-subjects="{e("|".join(b["subjects"]))}" data-book="{e(b["id"])}">',
           '<div class="book-spine" aria-hidden="true"></div>',
           '<article class="book-body" aria-labelledby="' + title_id + '">']
    cv = b.get("cover")
    out.append('<div class="book-head">' + cover_html(
        b["title"], f'{cfg["books_path"]}{b["id"]}/{cv["src"]}' if cv else None,
        cv and cv.get("width"), cv and cv.get("height")) + '<div class="book-heading">')
    if subjects:
        out.append(f'<p class="book-subject">{e(subjects)}</p>')
    sub = f'<span class="sr-only">: {e(b["subtitle"])}</span>' if b.get("subtitle") else ""
    out.append(f'<h3 class="book-title" id="{title_id}"><a href="{e(reader_link(cfg, b["id"]))}">'
               f'{e(b["title"])}{sub}</a></h3>')
    if b.get("subtitle"):
        out.append(f'<p class="book-edition" aria-hidden="true">{e(b["subtitle"])}</p>')
    ed = edition_line(b)
    if ed:
        out.append(f'<p class="book-edition">{e(ed)}</p>')
    people = people_line(b)
    if people:
        out.append(f'<p class="book-people">{e(people)}</p>')
    out.append("</div></div>")
    if b.get("description"):
        out.append(f'<p class="book-desc">{e(b["description"])}</p>')
    stats = []
    if b["chapters"]:
        stats.append(("chapters", f"{b['chapters']:,} chapter{'s' if b['chapters'] != 1 else ''}"))
    if b["figures"]:
        stats.append(("figures", f"{b['figures']:,} figure{'s' if b['figures'] != 1 else ''}"))
    if b["tables"]:
        stats.append(("tables", f"{b['tables']:,} table{'s' if b['tables'] != 1 else ''}"))
    if stats:
        out.append('<ul class="book-stats" aria-label="In this book">'
                   + "".join(f"<li>{ICONS[k]}{e(t)}</li>" for k, t in stats) + "</ul>")
    # filled in by library.js from the reader's saved position, when there is one
    out.append(f'<a class="book-continue" data-continue="{e(b["id"])}" href="{e(reader_link(cfg, b["id"]))}" hidden>'
               f'{ICONS["continue"]}<span></span></a>')
    out.append("</article>")
    out.append(contents(b, cfg))
    if b.get("copyright"):
        out.append(f'<p class="book-rights">{e(b["copyright"])}</p>')
    out.append("</li>")
    return "\n".join(out)


def contents(b: dict, cfg: dict) -> str:
    """The book's contents as a disclosure: sections, then their chapters, linking into the reader."""
    if not b["entries"]:
        return ""
    sec_title = {s["id"]: s for s in b["sections"]}
    groups: list[tuple[str | None, list[dict]]] = []
    for x in b["entries"]:
        sid = x.get("section_id")
        if not groups or groups[-1][0] != sid:
            groups.append((sid, []))
        groups[-1][1].append(x)
    n = b["chapters"] or len(b["entries"])
    what = "chapters" if b["chapters"] else "parts"
    parts = [f'<details class="book-contents"><summary>Contents<span class="sr-only"> of {e(b["title"])}'
             f'</span> <span class="sr-only">({n} {what})</span></summary><div class="toc">']
    for sid, items in groups:
        s = sec_title.get(sid) if sid else None
        if s:
            label = f"Section {s['num']}: {s['title']}" if s.get("num") else s["title"]
            parts.append(f"<h4>{e(label)}</h4>")
        parts.append("<ol>")
        for x in items:
            num = (f'<span class="num"><span class="sr-only">Chapter </span>{e(str(x["num"]))}'
                   f'<span class="sr-only">:</span></span>'
                   if x.get("kind") == "chapter" and x.get("num") not in (None, "") else "")
            parts.append(f'<li><a href="{e(reader_link(cfg, b["id"], x["id"]))}">{num}{e(x["title"])}</a></li>')
        parts.append("</ol>")
    parts.append("</div></details>")
    return "".join(parts)


def soon_card(c: dict) -> str:  # c["_cover"] is set by build_library
    subjects = ", ".join(_names(c.get("subjects")) or _names(c.get("subject")))
    b = {"edition": c.get("edition"), "year": c.get("year"),
         "authors": _names(c.get("authors")), "editors": _names(c.get("editors"))}
    out = [f'<li class="book soon" data-subjects="{e("|".join(_names(c.get("subjects")) or _names(c.get("subject"))))}">',
           '<div class="book-spine" aria-hidden="true"></div><div class="book-body">']
    cv = c.get("_cover")
    out.append('<div class="book-head">' + cover_html(str(c["title"]), cv and cv["url"], cv and cv["width"],
                                                      cv and cv["height"]) + '<div class="book-heading">')
    out.append('<span class="badge">Coming soon</span>')
    if subjects:
        out.append(f'<p class="book-subject">{e(subjects)}</p>')
    out.append(f'<h3 class="book-title">{e(str(c["title"]))}</h3>')
    if edition_line(b):
        out.append(f'<p class="book-edition">{e(edition_line(b))}</p>')
    if people_line(b):
        out.append(f'<p class="book-people">{e(people_line(b))}</p>')
    out.append("</div></div>")
    if c.get("description"):
        out.append(f'<p class="book-desc">{e(" ".join(str(c["description"]).split()))}</p>')
    out.append("</div></li>")
    return "\n".join(out)


def render(books: list[dict], cfg: dict) -> str:
    subjects = sorted({s for b in books for s in b["subjects"]} |
                      {s for c in cfg["coming_soon"] for s in (_names(c.get("subjects")) or _names(c.get("subject")))},
                      key=str.lower)
    n = len(books)
    filters = ""
    if len(subjects) >= 2:
        chips = ['<button type="button" class="chip" data-subject="" aria-pressed="true">All titles</button>']
        chips += [f'<button type="button" class="chip" data-subject="{e(s)}" aria-pressed="false">{e(s)}</button>'
                  for s in subjects]
        filters = ('<div class="filters" role="group" aria-labelledby="filters-label">'
                   '<span class="filters-label" id="filters-label">Show:</span>' + "".join(chips) + "</div>")
    cards = "\n".join(book_card(b, cfg) for b in books)
    if not books:
        cards_block = '<p class="empty-filter">No books have been built yet.</p>'
    else:
        cards_block = f'<ul class="books" id="book-list" aria-labelledby="titles-heading">\n{cards}\n</ul>'
    soon = ""
    if cfg["coming_soon"]:
        soon = ('<section aria-labelledby="soon-heading"><div class="section-head">'
                '<h2 id="soon-heading">Coming soon</h2></div>'
                '<ul class="books" id="soon-list" aria-labelledby="soon-heading">'
                + "\n".join(soon_card(c) for c in cfg["coming_soon"]) + "</ul></section>")
    catalog = {
        "version": LIBRARY_VERSION,
        "reader_url": cfg["reader_url"], "books_path": cfg["books_path"],
        "books": [{"id": b["id"], "title": b["title"], "edition": b.get("edition"), "subjects": b["subjects"],
                   "entries": {x["id"]: entry_label(x) for x in b["entries"]}} for b in books],
    }
    # "</" can't end the script element early
    catalog_json = json.dumps(catalog, ensure_ascii=False).replace("</", "<\\/")
    count = f"{n} title{'s' if n != 1 else ''}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(cfg['title'])}</title>
<meta name="description" content="{e(cfg['intro'])}">
<link rel="icon" type="image/x-icon" href="reader/images/favicon.ico">
<link rel="icon" type="image/png" sizes="32x32" href="reader/images/favicon-32.png">
<link rel="apple-touch-icon" sizes="180x180" href="reader/images/apple-touch-icon.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=Manrope:wght@400;500;600;700;800&display=swap">
<link rel="stylesheet" href="library.css">
<script>
  // the same theme setting as the reader, applied before the page draws
  try {{
    var s = JSON.parse(localStorage.getItem('novel_reader_v4') || '{{}}').settings || {{}};
    var t = s.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    document.documentElement.setAttribute('data-theme', t);
  }} catch (e) {{}}
</script>
<script src="reader/config.js" onerror="void 0"></script>
</head>
<body>
<a class="skip-link" href="#main">Skip to main content</a>

<header class="site-header">
  <nav class="brand" aria-label="Site">
    <a href="{e(cfg['home_url'])}" class="brand-home"><img src="reader/images/novel-logo.png" alt="" width="36" height="36"><span>NOVEL</span></a>
    <span class="brand-sep" aria-hidden="true">|</span>
    <a href="./" class="brand-current" aria-current="page">Library</a>
  </nav>
  <button type="button" class="icon-btn" id="theme-btn" aria-pressed="false">{ICONS['moon']}<span class="sr-only">Dark mode</span></button>
</header>

<main id="main" tabindex="-1">
<div class="hero">
  <p class="hero-eyebrow">{e(cfg['eyebrow'])}</p>
  <h1>{e(cfg['title'])}</h1>
  <p class="hero-intro">{e(cfg['intro'])}</p>
  <form class="search-form" id="search-form" role="search" aria-label="Search all titles" action="#">
    <label class="search-label" for="search-input">Search all titles</label>
    <div class="search-row">
      <input type="search" id="search-input" name="q" autocomplete="off" spellcheck="false"
             placeholder="Chapters, sections, topics…" aria-describedby="search-hint">
      <button type="submit">{ICONS['search']}<span class="search-spinner" aria-hidden="true"></span><span class="sr-only">Search</span></button>
    </div>
    <p class="search-hint" id="search-hint">Searches the full text of every book. Results open in the reader.</p>
  </form>
</div>

<div class="content">
  <section class="results" id="results" aria-labelledby="results-title" hidden>
    <div class="results-head">
      <h2 id="results-title" tabindex="-1">Search results</h2>
      <button type="button" class="text-btn" id="results-clear">Clear search</button>
    </div>
    <ol class="result-list" id="result-list"></ol>
    <p class="results-empty" id="results-empty" hidden></p>
    <button type="button" class="text-btn results-more" id="results-more" hidden>Show more results</button>
  </section>

  <section aria-labelledby="titles-heading">
    <div class="section-head"><h2 id="titles-heading">Available titles</h2><span class="count" id="book-count">{count}</span></div>
    {filters}
    {cards_block}
    <p class="empty-filter" id="empty-filter" hidden>No titles in this subject yet.</p>
  </section>
  {soon}
</div>
</main>

<footer class="site-footer"><div class="inner">
  <p>{e(cfg['footer'])}</p>
  <p><a href="{e(cfg['home_url'])}">novel.utah.edu</a></p>
</div></footer>

<div class="sr-only" role="status" aria-live="polite" id="status"></div>
<script id="catalog" type="application/json">{catalog_json}</script>
<script src="library.js"></script>
</body>
</html>
"""


# ── Writing the library ─────────────────────────────────────────────────────

def _remove_old_library_folder(site: Path, quiet: bool) -> None:
    """Earlier versions wrote the page to site/library/; it now is site/index.html.
    Remove the old generated files, so the site isn't left with two library pages."""
    old = site / "library"
    page = old / "index.html"
    if not page.exists() or 'id="catalog"' not in page.read_text(encoding="utf-8", errors="replace"):
        return
    for name in ("index.html", "library.css", "library.js"):
        (old / name).unlink(missing_ok=True)
    shutil.rmtree(old / "covers", ignore_errors=True)
    try:
        old.rmdir()
    except OSError:
        pass                                            # something else is in there: leave it
    if not quiet:
        print(f"  Removed the old library page at {old} (the library is now {site / 'index.html'})")


def build_library(site: Path, config: Path | None = None, quiet: bool = False) -> int:
    """Write the library page (site/index.html). Returns the number of books listed."""
    site = site.resolve()
    if config is None:
        config = site.parent / "library.yaml"
    cfg, notes = load_config(config)
    books, more = collect(site)
    notes += more
    books = order_books(books, cfg.get("order") or [])
    out = site
    out.mkdir(parents=True, exist_ok=True)
    _remove_old_library_folder(site, quiet)
    for c in cfg["coming_soon"]:
        c["_cover"] = soon_cover(c, config.parent, out, notes)
    (out / "index.html").write_text(render(books, cfg), encoding="utf-8")
    src = Path(__file__).resolve().parent.parent / "library"
    for name in ("library.css", "library.js"):
        if (src / name).exists():
            shutil.copy2(src / name, out / name)
    if not quiet:
        for n in notes:
            print(f"  {n}")
        soon = f", {len(cfg['coming_soon'])} coming soon" if cfg["coming_soon"] else ""
        print(f"Library: {len(books)} book(s){soon} → {out / 'index.html'}")
    return len(books)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Step 5: build the library page from the books in site/books/")
    ap.add_argument("--site", type=Path, default=Path("site"), help="The site folder (default: ./site)")
    ap.add_argument("--config", type=Path, help="Library settings (default: library.yaml next to the site folder)")
    args = ap.parse_args(argv)
    if not (args.site / "books").exists():
        print(f"No books found in {args.site / 'books'} — build a book first (Step 4), "
              f"or give the site folder with --site.", file=sys.stderr)
        return 1
    build_library(args.site, args.config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
