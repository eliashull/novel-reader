# Importing a Book from an Earlier Build

Some books already exist as clean HTML from an earlier build: Walsh & Hoyt, from the old novel-reader. For those, **importing replaces Step 2**: there's no hours-long conversion. The importer writes the same raw Markdown that marker would, so cleanup, review, the reader build, the export and the library (Steps 3–5) work exactly as for any other book.

What it does, for each entry in `book.yaml`:

- **Text.** Turns the old HTML into Markdown: headings, paragraphs, lists, tables, math, figures with their captions. The byline is left out (authors come from `book.yaml`, and the reader adds them), and so is each chapter's printed outline (the reader has its own contents). Accents that OCR wrote as separate marks ("nucle´aire", "Mu¨ri") are put back on their letters ("nucléaire", "Müri").
- **References, numbered as printed.** An earlier build that numbered its lists automatically drifts wherever it merged two references, split one, or met a lettered one (241a), so the text's "(841–843)" pointed at the wrong references. The importer finds every reference the PDF prints and re-cuts the list there, so each carries its printed number. Lettered references are kept as their own entries.
- **Printed page numbers.** Using the PDF's page text, it finds where each page begins in the entry and puts a page marker there: between paragraphs, or at the exact word when a page starts mid-paragraph.
- **Images**, copied from the earlier build.

## What you need

1. **`book.yaml`** (Step 1), with the PDF pages and printed page of every entry, as for any book. Entry ids must match the earlier build's folders (`front`, `section-01`, `ch01` …).
2. **The earlier build's entries**: a folder with one subfolder per entry, each holding `content.html` and an `images/` folder.
3. **The page text of the book's PDF**, made once on the computer with the PDF (a few minutes, no OCR):

   ```
   python pipeline/page_text.py "D:\Books\Walsh-Hoyt\Walsh_and_Hoyt.pdf"
   ```

   It reports whether the PDF has a usable text layer (it must) and writes `…-pages.json.gz`.

Then point `book.yaml` at them:

```yaml
import:
  html: source/old-build               # the folder with front/, section-01/, ch01/ …
  pages: source/wh-pages.json.gz       # from page_text.py
  # drop_paragraphs: ['^Chapter Outline$']   # the default: paragraphs to leave out, with the list after them
  # convert: [ch60]                    # entries to convert from the PDF (Step 2) instead of importing
```

## Importing

```
python pipeline/import_html.py books/walsh-hoyt-6e/book.yaml
python pipeline/import_html.py books/walsh-hoyt-6e/book.yaml --only ch20 --force   # one entry again
```

Each entry reports how its pages and references were matched:

```
ch20   72 pages:  71 found (67 exactly), 0 without text to match; 108 images; references 843/843 numbered as printed (old list: 827 items)
```

- **found (exactly)**: page breaks placed; "exactly" means at the page's very first words. The rest are pages that open with a figure or table, where the marker is placed from the rest of the page's text.
- **without text to match**: blank pages and pages that are only a picture; their marker goes just before the next page's.
- **references n/m**: how many of the references printed in the PDF were found and numbered. A few the PDF's text layer garbled ("225 Anderson" without its period) are filled in from the earlier list's breaks; any still missing appear in `review.md`.

**Damaged entries.** If an entry's text in the earlier build is damaged (words run together, tags shown as text — as when a conversion read a stretch of prose as math), the importer warns:

```
ch60   … WARNING: about 164,000 characters of the earlier build's text look damaged …
```

Convert that entry from the PDF instead: list it under `import: convert:`, and run Step 2 for it. The importer leaves it alone, and `convert.py` converts only it (everything imported is skipped):

```
python pipeline/convert.py books/walsh-hoyt-6e/book.yaml
```

Give Step 2 its settings in `book.yaml` (`convert: marker_config:`, docs/02-pdf-to-markdown.md), with `paginate_output: true` for the page markers. A PDF with a real text layer needs no `force_ocr`, so this takes minutes rather than hours. The converted entry then goes through cleanup like any other; its figures come from marker rather than the earlier build.

Imported entries are marked as imported: `convert.py` (Step 2) skips them, so a conversion run can't overwrite them. Then continue with Step 3 as usual:

```
python pipeline/clean.py books/walsh-hoyt-6e/book.yaml
```

After the import, the PDF is only needed again for `figures_from_pdf.py` (below); the other steps skip the PDF checks when it isn't there.

## Figures the earlier build lost

An earlier build can have a figure's caption but not its image (Walsh & Hoyt's lost 258). Cleanup lists them as *figure caption not attached to an image*. To recover them from the PDF, on the computer with the PDF:

```
python pipeline/figures_from_pdf.py books/walsh-hoyt-6e/book.yaml
```

For each caption without an image, it finds the caption on its PDF page, takes the pictures and drawings directly above it in the same column, and saves that area as `work/figures-from-pdf/<entry>/fig-<chapter>-<figure>.png`. Open `work/figures-from-pdf/index.html` to look them over. A crop that's wrong can be replaced with any image saved under the same name, or deleted. Then import again, and clean:

```
python pipeline/import_html.py books/walsh-hoyt-6e/book.yaml --force
python pipeline/clean.py books/walsh-hoyt-6e/book.yaml
```

The importer puts each recovered image before its caption. **Importing again with `--force` replaces the raw Markdown only**; your edits to the master Markdown in `work/clean/` are protected as usual (cleanup skips edited entries unless you use `--force` there too). So recover the figures before you start editing, or re-clean only the entries that gained figures (`clean.py --only ch01,ch02 --force`).

## A PDF with pages out of order

If the PDF has pages bound in the wrong place (Walsh & Hoyt's Section III opener sits before Chapter 16 instead of after it), give that entry its real PDF pages and mark it:

```yaml
intro: { pdf_pages: [759, 760], out_of_order: true, printed_page: "807" }
```

The structure check then leaves it out of the page-order checks, and its printed page numbers are still right.
