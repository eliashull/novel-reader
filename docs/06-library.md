# Step 5: The Library Page

The library is the site's front page for the books: every built book as a card, with its description, authors, contents and a link into the reader, and one search box across all of them.

```
site/                              = https://novel.utah.edu/library/
  index.html, library.css, library.js   the library page        ← Step 5
  reader/                               the reader              ← Step 4
  books/<id>/                           each built book         ← Step 4
```

## Building it

You don't usually need to: **every book build (Step 4) refreshes the library**, so it always lists the books in `site/books/`. To rebuild it on its own, for example after editing `library.yaml`:

```
python pipeline/library.py                    # site/ in the current folder
python pipeline/library.py --site D:\site
```

The page is generated as plain HTML, so the list of books, their contents and the links work even without JavaScript. Script adds the search, the subject filter and "Continue reading".

## What a book's card shows

Everything comes from the book's `book.yaml`, through its build:

| Card | From `book.yaml` |
|---|---|
| Cover thumbnail (or a plain blue book with the title, if there's no cover) | `cover` (below) |
| Subject label, and the subject filter | `subject: "Neuro-Ophthalmology"`, or several: `subjects: ["Neuro-Ophthalmology", "Neurology"]` |
| Title, edition and year | `title`, `edition`, `year` |
| Authors, or "Edited by …" | `authors`, or `editors` |
| Description | `description` |
| Chapters, figures and tables | counted by the build |
| Contents (opens to list the sections and chapters, each linking into the reader) | the book's structure |
| Copyright line | `copyright` |
| Continue reading | the reader's saved position, on that computer (shown only after the book has been opened there) |

After changing any of these in `book.yaml`, rebuild the book (Step 4).

**Cover.** Give the build an image, or a page of a PDF to use as one:

```yaml
book:
  cover: source/cover.jpg                      # an image file (JPEG, PNG or WebP), relative to book.yaml
  cover: 1                                     # or: page 1 of the book's PDF (a split book: of its first file)
  cover: { pdf: source/front.pdf, page: 1 }    # or: a page of any PDF
```

The build makes a small thumbnail, `cover.webp` in the book's folder of the site (320 × 480 pixels at most, sharp on high-resolution screens). A scanned cover with wide margins looks best cropped first. The thumbnail is decorative (`alt=""`), since the book's title is right beside it; a screen reader announces the title once, not twice. Remove `cover:` and rebuild to go back to the plain placeholder.

**Hiding a book.** To build a book without listing it (a draft, or a book under review), add `listed: false` under `book:` in its `book.yaml`. The reader still opens it by its link, so a reviewer can use it; it just doesn't appear in the library. Remove the line (or set `listed: true`) and rebuild when it's ready.

The subject filter appears once the library has at least two subjects.

## Search

One search box searches the full text of every listed book (or only those in the chosen subject). Results show the book, chapter and section, a snippet with the words highlighted, and the printed page. A result opens the reader at that section with the search words highlighted.

- **On the server**, search uses MeiliSearch, set up in `reader/config.js`, the same file the reader uses. Load every book into the index with `index_search.py` (see docs/04-build.md). If MeiliSearch doesn't answer, the library falls back to the method below.
- **Without MeiliSearch** (previewing, or a server without it), the library loads each book's `search-index.json` the first time someone searches. That works anywhere, but downloads each book's index; for a large library MeiliSearch is much faster.

The search words go in the address (`library/?q=papilledema`), so Back from the reader returns to the same results, and a search can be shared as a link.

## Site settings: library.yaml

Optional. Put `library.yaml` in the project folder, next to `site/` and `books/`; copy `templates/library.template.yaml` to start. Every setting has a default:

| Setting | Default | |
|---|---|---|
| `title` | NOVEL Clinical Library | The page heading and browser tab title |
| `eyebrow` | Neuro-Ophthalmology Virtual Education Library | The small line above the heading |
| `intro` | Authoritative reference texts for … | The line under the heading |
| `order` | (by title) | Book ids in the order to list them; books not named follow, by title |
| `coming_soon` | none | Books to list as coming soon, without a link: `title`, and optionally `edition`, `year`, `authors` or `editors`, `subject`, `description`, `cover` (an image file, relative to `library.yaml`) |
| `footer` | NOVEL — Neuro-Ophthalmology Virtual Education Library | Footer text |
| `home_url` | https://novel.utah.edu/ | The NOVEL logo link |
| `reader_url` | reader/ | Where the reader is, from the library page |
| `books_path` | books/ | Where the built books are, from the library page |

## Accessibility (WCAG 2.1 AA)

Built in, the same way as the reader:

- A skip link; header, search and main landmarks; one H1; each book is an article headed by its title (H3, under the "Available titles" H2).
- The search field has a visible label and a hint; the number of results is announced, and the results follow the search box in reading order. Escape or **Clear search** clears it and returns to the field.
- Subject filters are toggle buttons that report their state, and the number of titles shown is announced.
- The whole card opens the book, but its only link is the title, so screen readers and keyboard users meet one link per book, not several. "Contents" is a native disclosure (`<details>`), so it works with every assistive technology.
- Colours meet 4.5:1 for text in light and dark mode, which follows the reader's setting (and the computer's, until one is chosen). Focus is always visible. The page reflows to 320 px without sideways scrolling, and card movement is turned off for people who ask for reduced motion.

Check it with the same tools as the reader: keyboard only, NVDA, axe, and zoom to 400%.

## Publishing

The library page is part of `site/`, which is published as a whole to https://novel.utah.edu/library/; see [08-server.md](08-server.md). The reader's **Library** link and the library's book links are relative, so they connect wherever the folder is served.
