# NOVEL Pipeline

Turns book PDFs into content for the NOVEL web reader and library.

```
book.yaml ──► PDF → raw Markdown ──► cleanup + review ──► reader build ──► library
 (Step 1)          (Step 2)              (Step 3)            (Step 4)       (Step 5)
                                                                  │
                                                                  └──► retrieval export
```

Every step reads the book's structure from its `book.yaml`, so nothing about a particular book is hardcoded in the pipeline. The reviewed **master Markdown** from Step 3 is each book's source of truth; the reader is rebuilt from it.

**Accessibility:** the reader and library must meet WCAG 2.1 AA. Content accessibility (headings, alt text, figure captions, table structure, language) is handled in Step 3; see [docs/03-cleanup.md](docs/03-cleanup.md).

## Status

| Step | Status | Docs |
|---|---|---|
| 1. Book structure file | Done | [docs/01-book-structure.md](docs/01-book-structure.md) |
| 2. PDF → Markdown (marker, per entry) | Done | [docs/02-pdf-to-markdown.md](docs/02-pdf-to-markdown.md) |
| 3. Cleanup and accessibility review → master Markdown | Done | [docs/03-cleanup.md](docs/03-cleanup.md) |
| 4. Reader build (master Markdown → chapter HTML, manifests, search) and reader | Done | [docs/04-build.md](docs/04-build.md) |
| 4. Retrieval export (sections and passages as JSON, stable section ids) | Done | [docs/05-retrieval-export.md](docs/05-retrieval-export.md) |
| 5. Library page (every book, search across all of them) | Done | [docs/06-library.md](docs/06-library.md) |
| Import from an earlier HTML build (instead of Step 2) | Done | [docs/07-import.md](docs/07-import.md) |

## Layout

```
novel-pipeline/
├── pipeline/
│   ├── structure.py          # Step 1: load, resolve and check book.yaml
│   ├── convert.py            # Step 2: PDF -> Markdown with marker
│   ├── clean.py              # Step 3: cleanup + accessibility check
│   ├── build.py              # Step 4: master Markdown -> reader files and retrieval export
│   ├── export.py             # Step 4: retrieval export and section-id lock (used by build.py)
│   ├── library.py            # Step 5: the library page (run by build.py after every build)
│   ├── page_text.py          # Importing: save each PDF page's text, to place page numbers
│   ├── import_html.py        # Importing: an earlier HTML build -> raw Markdown (replaces Step 2)
│   ├── figures_from_pdf.py   # Importing: recover figures the earlier build lost, from the PDF
│   └── index_search.py       # Step 4: load search records into MeiliSearch (on the server)
├── reader/                   # the web reader (copied into site/reader/ by the build)
├── library/                  # the library page's style and script (copied into site/)
├── templates/
│   ├── book.template.yaml    # Copy this for each new book
│   └── library.template.yaml # Optional site-wide library settings (library.yaml)
├── docs/
│   ├── 01-book-structure.md  # How to write book.yaml
│   ├── 02-pdf-to-markdown.md # Converting with marker
│   ├── 03-cleanup.md         # Cleanup rules and review
│   ├── 04-build.md           # Building a book for the reader
│   ├── 05-retrieval-export.md # Sections, passages and stable section ids
│   ├── 06-library.md         # The library page
│   ├── 07-import.md          # Importing a book from an earlier HTML build (Walsh & Hoyt)
│   └── 08-server.md          # Publishing: MeiliSearch, Apache, password
└── books/
    └── <book-id>/
        ├── book.yaml
        ├── outline/<id>.txt      # Step 3: heading outline per entry (review and edit)
        ├── section-ids.json      # Step 4: locked section ids (after --lock-ids; don't edit)
        ├── curriculum-tags.json  # optional: curriculum tags per section id
        ├── source/<book>.pdf
        └── work/
            ├── md/               # Step 2: raw Markdown (generated)
            └── clean/            # Step 3: master Markdown (review and edit here)
```

## Setup

```
pip install -r requirements.txt
```

Then install the CUDA build of PyTorch from pytorch.org (after, not before). See [docs/02-pdf-to-markdown.md](docs/02-pdf-to-markdown.md).

## Adding a book (Step 1)

```
mkdir -p books/my-book-1e/source
cp templates/book.template.yaml books/my-book-1e/book.yaml
# put the PDF in books/my-book-1e/source/, then edit book.yaml
python pipeline/structure.py books/my-book-1e/book.yaml
```

See [docs/01-book-structure.md](docs/01-book-structure.md) for the full process.

## Converting a book (Step 2)

```
python pipeline/convert.py books/my-book-1e/book.yaml --only ch01   # try one chapter first
python pipeline/convert.py books/my-book-1e/book.yaml               # then everything
```

## Cleaning and reviewing (Step 3)

```
python pipeline/clean.py books/my-book-1e/book.yaml --only ch01 --force   # tune heading rules on one chapter
python pipeline/clean.py books/my-book-1e/book.yaml                       # then everything
python pipeline/clean.py books/my-book-1e/book.yaml --check               # after hand edits
```

Check each heading outline in `outline/` against the printed book, run `clean.py` again, then work through `work/clean/review.md`.

## Building for the reader (Step 4)

```
python pipeline/build.py books/my-book-1e/book.yaml
```

Writes `site/books/<book-id>/` and copies the reader to `site/reader/`. To preview:

```
cd site
python -m http.server 8000
```

then open `http://localhost:8000/` (the library) or `http://localhost:8000/reader/?book=<book-id>`. See [docs/04-build.md](docs/04-build.md).

`site/` is the whole `/library` section of the website (https://novel.utah.edu/library/): the library page at its root, the reader in `site/reader/`, the books in `site/books/`. Each build also refreshes the library page, `site/index.html` (Step 5), which lists every book in `site/books/` and searches across them. Site-wide settings go in an optional `library.yaml`; see [docs/06-library.md](docs/06-library.md).

The same build writes the retrieval export to `exports/<book-id>/`. When the book's headings are final, lock its section ids once with `--lock-ids`; see [docs/05-retrieval-export.md](docs/05-retrieval-export.md).
