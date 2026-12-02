#!/usr/bin/env python3
"""
figures_from_pdf.py — recover figures an imported book is missing, from its PDF.

An earlier build can have a figure's caption but not its image (Walsh & Hoyt's
old build lost 258). For each caption in the imported Markdown with no image
before it, this finds the caption on its PDF page, takes the pictures and
drawings directly above it in the same column, and saves that area as an image:

    books/<id>/work/figures-from-pdf/<entry>/fig-<chapter>-<figure>.png

and a page to look them over: books/<id>/work/figures-from-pdf/index.html.
Then run import_html.py --force: it puts each recovered image before its caption.

    python pipeline/figures_from_pdf.py books/walsh-hoyt-6e/book.yaml
    python pipeline/figures_from_pdf.py books/walsh-hoyt-6e/book.yaml --only ch01 --dpi 200

Needs the book's PDF (source.pdf in book.yaml). A crop that's wrong can be
replaced by any image saved under the same name, or deleted to leave the figure
without an image (cleanup then lists it for review).
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structure import resolve  # noqa: E402

CAPTION = re.compile(r"^\*\*Figure\s+(\d+)\.(\d+)\.?\*\*", re.M)
IMAGE_LINE = re.compile(r"^!\[[^\]]*\]\([^)]+\)\s*$")
PAGE_LINE = re.compile(r"^\{\d+\}-{10,}\s*$")


def missing_captions(md: str) -> list[tuple[str, str]]:
    """(chapter, figure) for each caption with no image in the block(s) just before it."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", md) if b.strip()]
    out = []
    for k, b in enumerate(blocks):
        m = CAPTION.match(b)
        if not m:
            continue
        j = k - 1
        while j >= 0 and PAGE_LINE.match(blocks[j]):
            j -= 1
        if j >= 0 and IMAGE_LINE.match(blocks[j].split("\n")[-1]):
            continue
        out.append((m.group(1), m.group(2)))
    return out


def caption_box(page, label: str):
    """(left, bottom, right, top) of the caption's first line, in PDF units, or None."""
    tp = page.get_textpage()
    try:
        for probe in (f"Figure {label}.", f"Figure {label}"):
            searcher = tp.search(probe, match_case=True)
            hit = searcher.get_next()
            searcher.close()
            if hit:
                i, n = hit
                boxes = [tp.get_charbox(i + k) for k in range(n)]
                return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                        max(b[2] for b in boxes), max(b[3] for b in boxes))
    finally:
        tp.close()
    return None


def other_captions(page, label: str) -> list[tuple]:
    """Boxes of the other figure captions on the page (a figure never reaches past one)."""
    tp = page.get_textpage()
    tops = []
    try:
        text = tp.get_text_bounded() if hasattr(tp, "get_text_bounded") else tp.get_text_range()
        for m in re.finditer(r"Figure\s+(\d+\.\d+)\.", text):
            if m.group(1) == label:
                continue
            box = caption_box(page, m.group(1))
            if box:
                tops.append(box)
    finally:
        tp.close()
    return tops


def figure_area(page, cap, other_caps, col_split):
    """Union of the image/drawing objects above the caption, in its column."""
    import pypdfium2.raw as raw
    left, bottom, right, top = cap
    width, height = page.get_size()
    if col_split and right <= col_split + 5:
        col = (0, col_split)
    elif col_split and left >= col_split - 5:
        col = (col_split, width)
    else:
        col = (0, width)                                # a caption across both columns
    in_column = [c for c in other_caps if min(c[2], col[1]) - max(c[0], col[0]) > 10]
    ceiling = min([c[3] for c in in_column if c[3] > top + 5] + [height])
    boxes = []
    for obj in page.get_objects(filter=(raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH,
                                        raw.FPDF_PAGEOBJ_SHADING, raw.FPDF_PAGEOBJ_FORM), max_depth=1):
        try:
            l, b, r, t = obj.get_bounds()
        except Exception:  # noqa: BLE001
            continue
        if (r - l) < 6 and (t - b) < 6:
            continue                                    # specks
        if (r - l) > width * 0.95 and (t - b) < 3:
            continue                                    # page-wide rules
        cx = (l + r) / 2
        if not (col[0] - 5 <= cx <= col[1] + 5):
            continue
        if b >= top - 4 and t <= ceiling + 2:
            boxes.append((l, b, r, t))
    if not boxes:
        return None
    # keep the block that touches the caption: stop at a gap of more than 40 pt
    boxes.sort(key=lambda x: x[1])
    keep, edge = [], top
    for bx in boxes:
        if bx[1] - edge > 40 and keep:
            break
        keep.append(bx)
        edge = max(edge, bx[3])
    return (min(b[0] for b in keep), min(b[1] for b in keep),
            max(b[2] for b in keep), max(b[3] for b in keep))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Recover figures missing from an imported book, from its PDF")
    ap.add_argument("yaml", type=Path)
    ap.add_argument("--only", help="Comma-separated entry ids")
    ap.add_argument("--dpi", type=int, default=200, help="Resolution of the crops (default 200)")
    args = ap.parse_args(argv)
    st = resolve(args.yaml, use_pdf=False)
    if not st.source_pdf or not Path(st.source_pdf).exists():
        print(f"The book's PDF is needed: {st.source_pdf or '(source.pdf in book.yaml)'}", file=sys.stderr)
        return 1
    import pypdfium2 as pdfium
    base = args.yaml.parent
    out_root = base / "work" / "figures-from-pdf"
    only = {x.strip() for x in args.only.split(",")} if args.only else None
    doc = pdfium.PdfDocument(st.source_pdf)
    rows, saved, failed = [], 0, []
    try:
        for u in st.units:
            if only and u.id not in only:
                continue
            md_f = base / "work" / "md" / u.id / f"{u.id}.md"
            if not md_f.exists():
                continue
            todo = missing_captions(md_f.read_text(encoding="utf-8"))
            for chap, fig in todo:
                label = f"{chap}.{fig}"
                name = f"fig-{chap}-{fig}.png"
                result = None
                for pno in range(u.pdf_start, u.pdf_end + 1):
                    page = doc[pno - 1]
                    try:
                        cap = caption_box(page, label)
                        if not cap:
                            continue
                        width, height = page.get_size()
                        area = figure_area(page, cap, other_captions(page, label), width / 2)
                        if not area:
                            result = ("no picture found above the caption", pno)
                            break
                        scale = args.dpi / 72
                        l, b, r, t = area
                        pad = 4
                        img = page.render(scale=scale, crop=(max(0, l - pad), max(0, b - pad),
                                                             max(0, width - r - pad), max(0, height - t - pad))).to_pil()
                        d = out_root / u.id
                        d.mkdir(parents=True, exist_ok=True)
                        img.save(d / name)
                        result = ("saved", pno)
                        saved += 1
                        break
                    finally:
                        page.close()
                if result is None:
                    result = ("caption not found in the PDF", None)
                if result[0] != "saved":
                    failed.append(f"{u.id} Figure {label}: {result[0]}")
                rows.append((u.id, label, name, result))
                print(f"{u.id:<8} Figure {label:<7} {result[0]}" + (f" (PDF page {result[1]})" if result[1] else ""))
    finally:
        doc.close()
    if rows:
        out_root.mkdir(parents=True, exist_ok=True)
        cells = "".join(
            f'<figure><figcaption>{html.escape(e)} — Figure {html.escape(lab)}'
            f'{" (PDF page " + str(res[1]) + ")" if res[1] else ""}</figcaption>'
            + (f'<img src="{html.escape(e)}/{html.escape(n)}" alt="Figure {html.escape(lab)} as cropped">'
               if res[0] == "saved" else f"<p>{html.escape(res[0])}</p>") + "</figure>"
            for e, lab, n, res in rows)
        (out_root / "index.html").write_text(
            "<!doctype html><meta charset='utf-8'><title>Recovered figures</title>"
            "<style>body{font:14px system-ui;margin:1rem}main{display:grid;grid-template-columns:"
            "repeat(auto-fill,minmax(260px,1fr));gap:1rem}figure{margin:0;border:1px solid #ccc;padding:.5rem}"
            "img{max-width:100%}</style><h1>Recovered figures</h1><main>" + cells + "</main>", encoding="utf-8")
    print(f"\n{saved} of {len(rows)} figure(s) recovered → {out_root}")
    if failed:
        print(f"{len(failed)} not recovered (listed above): add an image by hand under the same name if needed.")
    print("Look them over in index.html, then run: python pipeline/import_html.py " + str(args.yaml) + " --force")
    return 0


if __name__ == "__main__":
    sys.exit(main())
