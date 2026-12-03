# Step 4 — Building a Book for the Reader

This step turns a book's reviewed master Markdown (Step 3) into the files the web reader loads. It runs in about a minute and can be repeated whenever you edit the master Markdown.

```
python pipeline/build.py books/my-book-1e/book.yaml
python pipeline/build.py books/my-book-1e/book.yaml --only ch03     # rebuild one entry
python pipeline/build.py books/my-book-1e/book.yaml --out D:\site   # different site folder
python pipeline/build.py books/my-book-1e/book.yaml --lock-ids      # lock section ids (see docs/05)
```

## Output

```
site/books/<book-id>/
  book.json                   book details, navigation and each entry's headings
  search-index.json           one record per section, for search
  chapters/<id>/content.html  each entry as accessible HTML
  chapters/<id>/images/       its images, converted to WebP
```

The build also writes the book's retrieval export to `exports/<book-id>/` (sections and passages as JSON, for search and question-answering tools); see [05-retrieval-export.md](05-retrieval-export.md).

By default `site/` is created in the project folder, next to `books/`. Each book gets its own folder under `site/books/`, so several books can sit side by side. The `site/` folder is generated output: it's excluded from git and is what gets deployed to the server.

## What the build produces

- **Figures**: each figure block (image lines with the caption directly below) becomes a `<figure>` holding its images and a `<figcaption>`, with an id such as `fig-1-7` for links. Images with alt text `decorative` are hidden from screen readers.
- **Tables**: the "Table N-N." caption becomes the table's `<caption>`. Header cells get `scope`. Each table sits in a scrollable region that keyboard users can focus, so wide tables don't break the page on narrow screens (WCAG 1.4.10). A note directly below a table ("Source: …") is kept with it.
- **Citations**: each `<sup>12</sup>` in the text links to reference 12, with the accessible name "Reference 12". References are matched by their **printed number**, so a citation can't land on the wrong reference even if the list has a problem elsewhere. Citations to numbers that aren't in the reference list are left unlinked. Each reference also shows its printed number rather than the list's own count, so a gap in the numbering doesn't shift the numbers after it; a lettered reference ("241a.") keeps its label.
- **Footnotes** (`[^3]` in the master Markdown) are shown where the note sits in the Markdown, normally right after the paragraph that cites it: a shaded block, indented and in smaller type, labelled "Note 3". It's marked up as a note (`role="note"`), so screen readers announce it as one and users can skip past it. Each marker is a link named "Note 3" to its note, and each note has a link back to where it's cited ("Back to note 3 in the text"), so keyboard and screen reader users can follow notes in both directions. With `footnotes_at: end` (in the `clean:` settings), the notes are collected instead in a numbered **Notes** section at the end of the entry, listed in the contents.
- **Lists** always come out as lists: a list written straight under a sentence, bullet characters from the PDF (•), sub-items indented by 2–3 spaces, and a list (or outline) indented as if it were code, including the old build's fenced ``` blocks, are all turned into proper HTML lists. These books have no code, so nothing is shown as a code block. An item split by a page or column break (its second half starting in lowercase, out at the margin) is joined back to its first half.
- **Lists split by page breaks** are rejoined into one list, with the page locator kept inside the item where the page turns.
- **Headings** get ids for deep links (`#history-of-ophthalmoscopy`). The H2–H4 headings are listed in `book.json` for the reader's navigation.
- **Chapter authors** from `book.yaml` appear as a byline under the title.
- **Images** are converted to WebP (at most 1600 pixels wide), about a third of the original size. Unchanged images aren't converted again on later builds.
- **Search records** cover each section of each entry, with the printed page where the section starts.
- **Printed page markers** from the master Markdown are removed from the reader's text, after their page numbers have been recorded for search results. To keep them in the text (shown as small "Page N" markers, and announced by screen readers), add to `book.yaml`:
  ```yaml
  build:
    page_markers: true
  ```

## Checks

The build checks each entry twice: the Step 3 accessibility check on the master Markdown, and a check of the generated HTML (alt text on every image, exactly one H1, no skipped heading levels, header cells in every table, no duplicate ids). It ends with one of:

- `Ready to publish: no Fix items and no HTML issues.` (exit code 0)
- `NOT READY TO PUBLISH: …` with the counts (exit code 2). The files are still written, so you can preview them, but fix the problems (`clean.py --check` lists them) before deploying.

## Rebuilding

Run the build again after any change to the master Markdown or `book.yaml`. Everything is regenerated except images that haven't changed. `--only` rebuilds the listed entries and keeps the rest of the book as it was.

## The reader

The build also copies the reader into `site/reader/`. Each book opens by its id:

```
reader/index.html?book=practical-viewing-of-the-optic-disc
reader/index.html?book=practical-viewing-of-the-optic-disc#ch03/papilledema
```

The part after `#` opens an entry and, optionally, any heading, figure (`fig-3-12`), reference (`ref-21`) or printed page (`page-156`) in it. Links copied with a heading's link button use this form, so they work as permanent deep links.

Adding `&q=` with search words (`?book=…&q=papilledema#ch03/papilledema`) opens the same place with those words highlighted; the library's search results use this. The reader then removes `q` from the address, so a link copied afterwards is the plain deep link.

### Previewing on your own computer

The reader loads files over the web, so open it through a local web server rather than by double-clicking the HTML file:

```
cd site
python -m http.server 8000
```

Then browse to `http://localhost:8000/` for the library, or `http://localhost:8000/reader/?book=<book-id>` for one book. Press Ctrl+C in the terminal to stop the server.

Without a `config.js`, search uses the book's own `search-index.json`, so it works in a preview with no MeiliSearch.

### What the reader provides

- Header: the NOVEL logo and "NOVEL | Library | book title" (the library is Step 5, [06-library.md](06-library.md), refreshed by every build). NOVEL links to `https://novel.utah.edu/` and Library to `../` (the library page, one level above the reader: https://novel.utah.edu/library/); both can be changed in `config.js`
- A hamburger button that hides and shows the contents panel on wide screens (remembered between visits), and opens it as a slide-in panel on small screens

- Contents tree with sections, entries and their H2/H3 headings, a filter, and a "Collapse all / Expand all" button
- Full-text search, with results listing each matching section and its printed page; opening a result highlights the matches in the text, with previous/next controls
- Printed page numbers in search results (and, with `build.page_markers: true`, as markers in the text), and deep links to any heading, figure or reference
- Citations linked to their references; the browser's Back button returns to the text
- Footnotes linked both ways between the marker and the note
- Bookmarks, saved per book in the browser
- Text size ("A | Reset | A"), and light/dark mode (following the computer's setting until changed)
- Manrope for headings and controls, Source Serif 4 for the text, loaded from Google Fonts; if they can't load, the reader falls back to Helvetica Neue/Arial and Georgia/Times New Roman
- Figure enlargement with previous/next and captions
- Remembers where you left off in each book
- A slide-in contents panel on small screens

### Accessibility (WCAG 2.1 AA)

The reader was rewritten so that accessibility is part of how it works, not added afterwards. What it does, by criterion:

| Criterion | How the reader meets it |
|---|---|
| 1.3.1 Info and Relationships | Landmarks (banner, search, navigation, main); contents as nested lists; labelled groups of controls |
| 1.4.3 / 1.4.11 Contrast | Every text, focus-ring and icon colour pair checked in both themes, including controls over translucent backgrounds (text 4.5:1 or more, focus and icons 3:1 or more). Printed page numbers use the lightest grey that still passes: #767676 on white, #808080 in dark mode |
| 1.4.4 / 1.4.10 Resize and Reflow | Text size control; no sideways scrolling at 320 px wide (tables scroll in their own focusable box); the header scrolls away on small screens |
| 2.1.1 Keyboard | Everything is a real link or button; the lightbox and panels work with Enter, Escape and the arrow keys |
| 2.4.1 Bypass Blocks | "Skip to main content" is the first thing Tab reaches |
| 2.4.2 Page Titled | The title names the current entry and book |
| 2.4.3 Focus Order | Opening an entry, heading, reference or search result moves focus there; closing a panel or the lightbox returns focus to what opened it |
| 2.4.7 Focus Visible | A 3-pixel focus ring on every control, visible against every background |
| 3.1.1 / 3.1.2 Language | The page language comes from `book.language`; marked passages keep their own |
| 4.1.2 Name, Role, Value | Every button has a name; expandable items report expanded/collapsed; toggles report on/off; the current entry and section are marked |
| 4.1.3 Status Messages | Search results, filter results, bookmarks, text size and theme changes are announced |

The reader was tested in a headless browser for keyboard operation, focus movement, announcements, reflow at 320 px and contrast. **Before publishing, test it yourself** as automated checks can't cover everything:

1. **Keyboard only:** unplug the mouse (or don't touch it) and open a chapter, a heading, a citation, a search result, a figure and a bookmark. You should always see where focus is.
2. **Screen reader:** with [NVDA](https://www.nvaccess.org/) (free) and Firefox or Chrome, read a chapter, move by headings (H key), open the contents and search. Check that figures, tables and page markers are announced sensibly.
3. **Automated scan:** run the [axe DevTools](https://www.deque.com/axe/devtools/) browser extension (free) on a chapter in each theme.
4. **Zoom:** at 200% and 400% browser zoom, nothing should be cut off or overlap.

## Publishing

`site/` is the complete `/library` section of the website (https://novel.utah.edu/library/): the library page, the reader and every book. Publishing it is described in [08-server.md](08-server.md). Only publish when the build reports `Ready to publish`. Don't copy `exports/`; it isn't part of the website.

### Search on the server

On the server, search uses MeiliSearch, reached through an Apache route at `/library/api/search` that adds a search-only key itself. Setting it up, loading each book's records with `index_search.py`, and updating a book later are all in [08-server.md](08-server.md). If MeiliSearch can't be reached, the reader falls back to the book's `search-index.json` automatically.
