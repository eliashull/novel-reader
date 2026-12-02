#!/usr/bin/env python3
"""
page_text.py — save the text of every page of a book's PDF(s) in one small file.

Used to give an imported book (one whose text comes from an earlier build, not
from Step 2) its printed page numbers: the importer finds where each page's text
begins in the book and puts a page marker there. It's quick: it only reads the
PDF's text layer, without OCR (a few minutes for a 3,000-page book).

    python pipeline/page_text.py "D:\\Walsh-Hoyt\\WH6.pdf"
    python pipeline/page_text.py "D:\\Walsh-Hoyt\\pdf"            # every PDF in a folder, in name order
    python pipeline/page_text.py vol1.pdf vol2.pdf vol3.pdf -o wh-pages.json.gz

Writes <first file's name>-pages.json.gz (or the -o name) next to where you run it,
and reports whether the PDF has a usable text layer.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import re
import sys
from pathlib import Path


def natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def pdfs_from(args: list[str]) -> list[Path]:
    files: list[Path] = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            files += sorted((x for x in p.iterdir() if x.suffix.lower() == ".pdf"), key=natural_key)
        elif any(c in a for c in "*?["):
            files += sorted(Path(p.anchor or ".").glob(str(p.relative_to(p.anchor)) if p.anchor else a),
                            key=natural_key)
        else:
            files.append(p)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Save the text of every page of a PDF (or several) for page matching")
    ap.add_argument("pdf", nargs="+", help="PDF file(s), or a folder of PDFs (read in name order)")
    ap.add_argument("-o", "--out", type=Path, help="Output file (default: <first pdf>-pages.json.gz)")
    args = ap.parse_args(argv)

    files = pdfs_from(args.pdf)
    missing = [f for f in files if not f.exists()]
    if not files or missing:
        print("File not found: " + ", ".join(str(m) for m in missing) if missing else "No PDF files given.",
              file=sys.stderr)
        return 1
    try:
        import pypdfium2 as pdfium
    except ImportError:
        print("pypdfium2 is needed (it's installed with marker-pdf): pip install pypdfium2", file=sys.stderr)
        return 1

    out = args.out or Path(files[0].stem + "-pages.json.gz")
    pages, file_info, empty = [], [], 0
    total = 0
    for fi, f in enumerate(files):
        doc = pdfium.PdfDocument(str(f))
        try:
            n = len(doc)
            file_info.append({"name": f.name, "pages": n, "bytes": f.stat().st_size})
            print(f"{f.name}: {n} pages")
            for i in range(n):
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    try:
                        text = tp.get_text_bounded() if hasattr(tp, "get_text_bounded") else tp.get_text_range()
                    finally:
                        tp.close()
                finally:
                    page.close()
                try:
                    label = doc.get_page_label(i) or None
                except Exception:  # noqa: BLE001 — no page labels in this PDF
                    label = None
                text = text.replace("\r\n", "\n").replace("\r", "\n")
                if len(text.strip()) < 20:
                    empty += 1
                pages.append({"file": fi, "page": i + 1, "label": label, "text": text})
                total += 1
                if total % 250 == 0:
                    print(f"  {total} pages read…")
        finally:
            doc.close()

    data = {"generator": "novel-pipeline page_text.py 1", "made": dt.datetime.now().isoformat(timespec="seconds"),
            "files": file_info, "pages": pages}
    with gzip.open(out, "wt", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    size = out.stat().st_size / 1e6
    labelled = sum(1 for p in pages if p["label"])
    print(f"\n{total} pages → {out} ({size:.1f} MB)")
    print(f"Printed page labels in the PDF: {'yes, on ' + str(labelled) + ' pages' if labelled else 'none'}")
    if total and empty / total > 0.2:
        print(f"WARNING: {empty} of {total} pages have no text — the PDF looks scanned without a text layer. "
              f"Page matching needs a text layer; see the importer docs for what to do instead.")
    elif empty:
        print(f"{empty} page(s) have no text (blank pages, or pages that are only a picture) — that's normal.")
    else:
        print("Text layer: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
