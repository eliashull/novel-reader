# Step 1 — Writing the Book Structure File

Every book that enters the pipeline starts with one hand-written file, `book.yaml`. It records the book's details and the exact PDF page where each chapter starts. Every later step (PDF conversion, cleanup, the reader build, the library) reads its chapter list and page ranges from this file, so nothing about a book's structure is hardcoded anywhere else.

Writing it takes 20–40 minutes for a typical textbook. You copy the chapter list from the table of contents, look up where each chapter starts in the PDF, and run a checker that confirms each chapter starts where you said it does.

## What you need

- The book as a PDF: either one file for the whole book, or separate files you've already split (see [One PDF or pre-split PDFs](#one-pdf-or-pre-split-pdfs)).
- A PDF viewer that shows the current page number in a page box (Adobe Reader, Edge, Chrome, Preview and SumatraPDF all do).
- Python with `pyyaml` and `pypdfium2` installed. Both are already present if marker-pdf is installed; otherwise run `pip install pyyaml pypdfium2`.

## Two kinds of page numbers

- **PDF page**: the position of a page in the PDF file, as shown in your viewer's page box. The first page of the file is always PDF page 1. This is what the pipeline uses, and it's required for every entry, as `pdf_pages`.
- **Printed page**: the number printed on the page in the book, which the table of contents uses. It's optional, as `printed_page`. It's text, so roman numerals and prefixes work (`"xii"`, `"A-3"`).

They rarely match, because the cover, title page and contents come first. Recording the PDF page directly means there is no conversion to get wrong. Recording the printed page as well is worth the extra few seconds per chapter:

- The checker compares the two. Between consecutive chapters, PDF pages and printed pages should advance by the same amount. If they don't, either one of your numbers has a typo or the book has unnumbered pages (such as color plates) in between, and the checker tells you which chapter to look at.
- Later, the reader can show print page references, which matters for a textbook people cite.

## One PDF or pre-split PDFs

Decide this first, because it changes how you enter pages.

**Prefer one PDF for the whole book.** It's the default for new books. You don't have to split anything, the checker can confirm that every page of the book is accounted for, and the PDF page numbers you record match what you see in the viewer with the whole book open.

**Use pre-split PDFs only when you already have them**, as with the original Walsh & Hoyt chapters, or when the book came as several volume files. There's no reason to split a whole-book PDF yourself: the pipeline processes one chapter at a time either way.

The two produce identical results. After this step every entry is just *a PDF file plus a page range*, and nothing later in the pipeline knows or cares which form you started from. You can also mix them, for example a whole-book PDF plus a separately supplied appendix file.

How each looks in `book.yaml`:

```yaml
# One PDF: set source.pdf once, then give each entry its PDF page in that file
source:
  pdf: source/my-book.pdf
chapters:
  - { title: "Introduction", pdf_pages: 19, printed_page: "1" }
  - { title: "Anatomy", pdf_pages: 41, printed_page: "23" }
```

```yaml
# Pre-split: give each entry its own file; no page numbers means "the whole file"
chapters:
  - { title: "Introduction", pdf: source/ch01.pdf, printed_page: "1" }
  - { title: "Anatomy", pdf: source/ch02.pdf, printed_page: "23" }
```

With pre-split files, `pdf_pages` (if you use it) counts pages within that entry's file, for example to skip a cover page: `{ pdf: source/ch01.pdf, pdf_pages: [2, 80] }`.

## Step by step

### 1. Set up the book folder

```
books/
  my-book-1e/
    book.yaml          ← copy of templates/book.template.yaml
    source/
      my-book.pdf
```

The folder name is the book's **id**. Use lowercase letters, digits and hyphens only, and include the edition so a future edition can sit alongside it (for example `walsh-hoyt-6e`). The id appears in URLs, so keep it short and don't change it once the book is published.

### 2. Fill in the book details

At the top of `book.yaml`, fill in `book:`. Only `id` and `title` are required. The rest is shown on the library page and in the reader:

```yaml
book:
  id: walsh-hoyt-6e
  title: "Walsh & Hoyt's Clinical Neuro-Ophthalmology"
  edition: "6th"
  year: 2005
  editors: ["Neil R. Miller", "Nancy J. Newman", "Valérie Biousse", "John B. Kerrison"]
  subject: "Neuro-Ophthalmology"
  copyright: "© 2005 Neil R. Miller. All rights reserved."
```

**Authors and editors** depend on how the book was written:

- **Written by one or more authors** (the same people wrote the whole book): list them under `book.authors`. Don't add authors to chapters.
- **Edited, with contributed chapters** (like Walsh & Hoyt): list the editors under `book.editors`, and give each chapter its own `authors`.
- **Mixed** (authored, but with a few guest chapters): `book.authors` for the book, plus `authors` on just the guest chapters.

Chapters without `authors` simply show no chapter byline; the book's authors or editors appear at the book level.

### 3. Copy the chapter list from the table of contents

Enter each chapter's title, and its printed page from the TOC as `printed_page`. Leave `pdf_pages` for the next step.

- **Type the title as it appears on the chapter's first page**, not as abbreviated in the TOC. The checker looks for the title on that page, and the reader displays it.
- **Chapters are numbered automatically** in order (ch01, ch02 …), continuing across sections. If the book's own numbering skips or restarts, set `num:` on a chapter and numbering continues from there.
- **Section intros** (`intro:`) are for sections with their own opening page or pages with text, as in Walsh & Hoyt. Leave `intro` out if a section is just a heading in the TOC.
- **Contributed chapters:** add `authors` as you go, from the TOC or the chapter's first page.

If the book has sections or parts (page numbers in these examples are illustrative):

```yaml
sections:
  - title: "The Visual Sensory System"
    chapters:
      - title: "Embryology, Anatomy, and Physiology of the Afferent Visual Pathway"
        printed_page: "3"
        authors: ["Joseph F. Rizzo III"]
      - title: "Examination of the Afferent Visual System"
        printed_page: "82"
  - title: "The Autonomic Nervous System"
    intro: { printed_page: "640" }
    chapters:
      - title: "Anatomy and Physiology of the Autonomic Nervous System"
        printed_page: "643"
        authors: ["Randy Kardon"]
```

If it doesn't, use a top-level `chapters:` list instead of `sections:`.

### 4. Add each chapter's PDF page

For each entry, go to its first page in the PDF viewer and copy the number from the page box into `pdf_pages`:

```yaml
      - title: "Examination of the Afferent Visual System"
        pdf_pages: 100
        printed_page: "82"
```

You only need the **start** page. Each entry ends on the page before the next entry starts (or before an excluded range). Give `[start, end]` only when you want a specific end, for example to leave blank pages out.

Ways to find pages quickly:

- **Use the viewer's search** (Ctrl+F) for the chapter title, if the PDF has a text layer.
- **Predict, then confirm.** After the first few chapters you'll know the gap between printed and PDF pages. Jump to the printed page plus that gap and check you've landed on the chapter's first page. When the gap changes partway through the book, you've found an unnumbered insert, and the new gap applies from there on.

### 5. Add the front matter

Front matter usually has roman numerals or no numbers at all. Give it a range:

```yaml
front_matter:
  - { title: "Front Matter", pdf_pages: [1, 18], printed_page: "i" }
```

You can split it into several entries (Preface, Contributors, and so on); each becomes its own page in the reader. Anything you don't want in the reader can be left out by putting it under `exclude`.

### 6. Add back matter and exclusions

`back_matter` is for content after the last chapter that's worth reading in the reader, such as appendices or a glossary.

`exclude` lists PDF page ranges to leave out entirely. Always exclude the printed index: the reader has full-text search, and an index's page numbers mean nothing on the web. Blank pages and advertisements can go here too.

```yaml
back_matter:
  - { title: "Appendix: Normal Values", pdf_pages: 1198, printed_page: "1180" }

exclude:
  - [1219, 1278]     # printed index
```

With pre-split PDFs, `exclude` applies only to `source.pdf`. To leave pages out of an individual file, give that entry a `pdf_pages` range.

### 7. Run the checker

```
python pipeline/structure.py books/my-book-1e/book.yaml
```

It prints every entry with its PDF pages and the result of a title check, followed by warnings and errors:

```
ID             KIND           PRINTED     PDF PAGES   LEN  CHECK / TITLE
------------------------------------------------------------------------
front          front_matter         i          1–18    18  skipped  Front Matter
  Section I: The Visual Sensory System
ch01           chapter              3         21–99*    79  OK       Embryology, Anatomy, and Physiology ...
ch02           chapter             82       100–145*    46  OK       Examination of the Afferent Visual ...
...
  Section II: The Autonomic Nervous System
section-02     section_intro      640       658–660*     3  OK       The Autonomic Nervous System
ch14           chapter            643       661–700*    40  CHECK: title found on PDF p.662 (+1) Anatomy and ...

* end page filled in automatically from the next entry
```

Fix any errors, read every warning, and run it again until the result is `OK` and you understand each remaining warning.

## Reading the checker's output

| Column | Meaning |
|---|---|
| ID | The id used for folders and links (`ch01`, `section-02`, `front`). |
| PRINTED | Your `printed_page`. If you left it out and the PDF has built-in page labels, the label is shown in brackets. |
| PDF PAGES | The page range. `*` means the end page was filled in from the next entry. |
| LEN | Number of pages. An unexpectedly large or small number usually means a typo. |
| CHECK | Whether the chapter title was found at the top of its first page. |

**CHECK results**

- `OK`: the title is on the start page.
- `CHECK: title found on PDF p.662 (+1)`: the title is on a nearby page instead. Usually the `pdf_pages` value is off by that amount.
- `CHECK: title not found nearby`: open the PDF at that page and look. Common causes: a typo in `pdf_pages`, a title typed differently from the page, a chapter opener that's an image, or OCR too poor to match.
- `no text layer`: the page has no selectable text, so the check couldn't run. Verify the page by eye.
- `skipped`: front matter isn't checked.

The title check tolerates minor OCR errors and ignores small words, punctuation and capitalization. It is a check, not proof: an `OK` on every line plus sensible page counts is a strong sign the file is right.

**Warnings** don't stop the pipeline but deserve a look:

- *"PDF pages advance 8 but printed pages advance 18"*: the two numbers disagree between two consecutive entries. A typo in one entry usually produces **two** of these warnings, one with each neighbor; the entry the two warnings have in common is the one to fix. If there's only one warning and the PDF advances *more* than the printed pages, there are probably unnumbered pages (plates, inserts) in that chapter, which is fine.
- *"printed_page is '25' but the PDF labels page 30 as '26'"*: some PDFs carry their own page labels. Check which is right.
- *"PDF pages X–Y are not in any entry or exclude"*: pages that won't appear anywhere. Fine for blank pages; if they contain text, an entry is missing or a start page is wrong. Add them to `exclude` once confirmed, and the warning goes away.

**Errors** must be fixed: overlapping entries, an entry that ends before it starts, pages past the end of the PDF, duplicate ids, missing fields, or fields from an older version of this format.

## Special situations

### Chapters without a number

Appendices or lettered chapters can be listed as chapters with a text `num`. Give them an explicit `id`:

```yaml
- { id: app-a, num: "A", title: "Appendix A: Normal Values", pdf_pages: 1198, printed_page: "A-1" }
```

### Blank pages before chapters

Textbooks often start chapters on a right-hand page, leaving a blank page at the end of the previous chapter. Including it is harmless; it converts to nothing.

### Unnumbered plates or inserts

Nothing special is needed, since you're recording PDF pages directly. The checker will note that PDF pages advance more than printed pages across that chapter, which confirms the insert is there.

## Leaving fields blank

Any optional field you don't have a value for can be handled in whichever way is easiest. These three are treated exactly the same:

```yaml
book:
  id: my-book-1e
  title: "My Book"
  year:                 # left blank
  subject: ""           # empty text
  # description: ...    # commented out, or the line deleted entirely
```

The same goes for optional entry fields such as `printed_page` and `authors`. Blank names inside an author list are dropped.

Required fields (`book.id`, `book.title`, each entry's `title`, and `pdf_pages` unless the entry has its own `pdf`) can't be blank. The checker reports them as errors.

## Field reference

**book** (required)

| Field | Required | Notes |
|---|---|---|
| `id` | yes | Lowercase letters, digits, hyphens. Matches the folder name. |
| `title` | yes | Full title. |
| `edition` | no | Text, e.g. `"6th"`. |
| `year` | no | Four-digit year of this edition, e.g. `2005`. |
| `language` | no | Main language as a language code, e.g. `en` (the default) or `fr`. Used for accessibility (WCAG 3.1.1). |
| `authors` | no | A name or list of names, for authored books. |
| `editors` | no | A name or list of names, for edited books. |
| `subject`, `description`, `copyright` | no | Shown in the library and reader. Any other fields you add are kept and passed through. |

**source**

| Field | Required | Notes |
|---|---|---|
| `pdf` | unless every entry has its own `pdf` | Relative to `book.yaml`. |

**Entries** (in `front_matter`, `chapters`, a section's `chapters`, a section's `intro`, `back_matter`)

| Field | Required | Notes |
|---|---|---|
| `title` | yes (intros default to the section title) | As printed on the entry's first page. |
| `pdf_pages` | yes, unless the entry has its own `pdf` | PDF start page, or `[start, end]`. |
| `printed_page` | no (recommended) | Printed page number as text: `"1"`, `"xii"`, `"A-3"`. |
| `authors` | no | A name or list of names, for chapters with their own authors. |
| `id` | no | Defaults: `ch01` …, `section-01` …, `front`, `back-01` …. Required when `num` isn't a number. |
| `num` | no | Chapters only. Defaults to sequential numbering. |
| `pdf` | no | A separate PDF for this entry. Without `pdf_pages`, the whole file is used. |
| `out_of_order` | no | `true` for pages bound in the wrong place in the PDF (give both pages: `pdf_pages: [759, 760]`). The entry stays in its book position; the page-order checks leave it out. See docs/07-import.md. |

**sections** (optional; use either `sections` or top-level `chapters`)

| Field | Required | Notes |
|---|---|---|
| `title` | yes | |
| `num` | no | Defaults to I, II, III …. |
| `id` | no | Defaults to `section-01` …. |
| `intro` | no | An entry for the section's opening page(s). |
| `chapters` | yes | List of chapter entries. |

**exclude** (optional): a list of PDF page ranges in `source.pdf`, each a page number or `[start, end]`.

All PDF page numbers count from 1, matching what PDF viewers show.

## Checklist

- [ ] Folder created as `books/<book-id>/`, with the PDF (or pre-split PDFs) in `source/`
- [ ] `book.id` matches the folder name; title, edition, year and authors or editors filled in
- [ ] Every chapter from the TOC entered with its full title and printed page
- [ ] Every entry's starting PDF page entered (or its own `pdf` file)
- [ ] Chapter authors entered, for edited books
- [ ] Front matter covered; printed index and unwanted pages under `exclude`
- [ ] Checker result is `OK`, every warning understood, and page counts look sensible

## What happens next

Steps 2 and 3 read their settings from optional `convert:` and `clean:` sections in the same file; see their docs.

The next step, PDF conversion, reads the checked structure and runs marker once per entry on that entry's file and page range. You can save the checked structure for inspection with:

```
python pipeline/structure.py books/my-book-1e/book.yaml --json resolved.json
```
