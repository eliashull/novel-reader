# Step 3 — Cleanup and Accessibility Review

This step turns marker's raw Markdown (Step 2) into the book's **master Markdown**: the reviewed, corrected text that everything after it is built from. It applies the book's cleanup rules automatically, then checks the result for accessibility problems and lists what still needs a person.

The whole web application must meet **WCAG 2.1 AA**. The reader's code handles things like keyboard access, contrast and zoom, but it can't add meaning that isn't in the content. Headings, text alternatives for images, figure captions, table structure, reading order and language all come from the master Markdown, so this step is where content accessibility is won or lost.

## Running it

```
python pipeline/clean.py books/my-book-1e/book.yaml               # clean every converted entry
python pipeline/clean.py books/my-book-1e/book.yaml --only ch01   # one entry
python pipeline/clean.py books/my-book-1e/book.yaml --check       # re-check after hand edits
```

Entries not yet converted in Step 2 are skipped, so you can run this while the conversion is still going.

Output:

```
books/my-book-1e/outline/
  ch01.txt           heading outline for each entry — review and edit these (kept in git)
books/my-book-1e/work/clean/
  review.md          checklist of everything to fix or review, with line numbers
  manifest.json      summary for Step 4
  ch01/
    ch01.md          master Markdown — review and edit this
    images/          the images it uses
  _backups/          your edited versions, saved before any forced re-clean
```

## What the cleanup does

For each entry, in order:

1. **Reads printed figure numbers** beside images ("2-22A") to know which figure each image belongs to, then removes those labels and lone panel letters.
2. **Restores captions** that marker mistook for headings (`### Table 3-8. …`), and removes stray bold from headings.
3. **Moves footnotes** (when `footnotes: true`): numbered notes printed at the foot of a page become Markdown footnotes, placed right after the paragraph that cites them (see below).
4. **Rejoins text split by page breaks and column breaks**: paragraphs, captions, lists and list items (including words hyphenated across the break).
5. **Removes contents lists** named in `drop_sections`, including a contents table that marker split in two.
6. **Sets heading levels**: the chapter title becomes the only H1 (using the title from `book.yaml`), a repeat of the title inside the chapter ("CHAPTER 3. THE LIGHT REFLEX") is removed, other headings get levels from the book's rules, then from the entry's heading outline if you've edited it, and no heading skips a level.
7. **Builds figures**: each "Figure N-N." caption is grouped with its images — first by the printed figure numbers, then page by page — and each image gets alt text ("Figure 1-7, part 1 of 2").
8. **Removes blank images**: pages marker saved as nearly empty images.
9. **Captions portraits**: a lone image next to a name and life dates ("Otto Lowenstein 1889-1965", "(Sir) Charles Sherrington 1857-1952", "Rhazes … 850-923") becomes a figure, with that line as its caption and alt text such as "Portrait of Sir Charles Sherrington (1857–1952)". Portraits printed without a name stay `TODO` for you to describe.
10. **Rejoins split references**: in a reference list or bibliography, a column break, page break or plate of illustrations can cut an entry in two, so its second half becomes a new item ("- electronic device for pupillary measurement…") or a stray paragraph ("37:161-180. [20 cases…]"). These are joined back to the entry they continue, including words hyphenated across the break; any plate in between moves to after the entry. Numbered references are never joined (OCR doesn't invent numbers), and neither is an entry that already ends like a whole reference (with "]", a year or a page range): those are listed for review instead.
11. **Marks uncaptioned images** with `TODO` alt text for you to write.
12. **Tidies tables**: joins a table that continues across a page back into one table (dropping the repeated header row), removes print hyphenation and line breaks inside cells, marks header cells, turns empty-celled group rows into headings spanning the table, and attaches "Table N-N." captions.
13. **Fixes lists**: numbered items that marker also bulleted (`- 1. …`) become real numbered lists.
14. **Marks epigraphs**: opening quotations with a short attribution line become block quotes.
15. **Rewrites simple math as text**: marker writes symbols and small formulas as LaTeX (`$\times$`, `$10^{-3}$`, `$\frac{1}{2}$`). Those that have a plain equivalent become ordinary characters, superscripts and subscripts (×, 10<sup>−3</sup>, 1/2), which every screen reader can read. Anything more complex is left alone and listed for review.
16. **Turns page breaks into page locators** carrying the printed page number (see below).

## Master Markdown conventions

The master Markdown is ordinary Markdown with a few conventions, chosen so it previews correctly in any Markdown editor and so the reader build can turn it into accessible HTML.

**Figures:** images and their caption in one block, with no blank lines between them:

```markdown
![Figure 1-7, part 1 of 2](images/_page_23_Picture_4.jpeg)
![Figure 1-7, part 2 of 2](images/_page_23_Picture_12.jpeg)
Figure 1-7. A. Sir William R. Gowers (1845–1915) was a great clinical neurologist…
```

The reader build makes this a `<figure>` with a `<figcaption>`. A blank line between an image and the caption separates them, so keep them together when editing.

**Alt text:** for captioned figures, the alt text is a short label and the caption carries the description. WCAG allows this when the description is right next to the image. Images without a caption need alt text written by hand; they're marked `TODO: describe this image`. Describe what matters about the image in context, in a sentence or two. If an image is purely decorative (an ornament, a divider), set its alt text to `decorative`; the build will hide it from screen readers.

**Tables:** a "Table N-N." caption line directly before the table, which the build makes into the table's `<caption>`. Tables are written one row and one cell per line, indented, so they're easy to read and edit:

```html
<table>
  <tbody>
    <tr>
      <th scope="col">Drug</th>
      <th scope="col">Concentration</th>
    </tr>
    <tr>
      <td>Tropicamide</td>
      <td>0.5–1%</td>
    </tr>
  </tbody>
</table>
```

Keep a table free of blank lines, and edit within the cells. Line breaks inside a cell display as spaces.

For master Markdown cleaned before tables were laid out this way, run:

```
python pipeline/clean.py books/my-book-1e/book.yaml --format-tables
```

It lays out every table, removes the stray `\n` characters marker sometimes writes into cells, and joins words split by a print hyphen ("hydro- cephalus"; a hyphen before "and", "or" or "to", as in "pre- and post-operative", is kept). Nothing else changes, and each file is backed up in `work/clean/_backups/` first. The reformatted file counts as edited by hand, so it's protected like any other edit.

**Page locators** mark where each printed page begins. They stay in the master Markdown as a record of the print pages; the reader build removes them from the text by default (see docs/04-build.md), but uses them to show printed page numbers in search results:

```html
<div class="pagebreak" id="page-12" role="doc-pagebreak" aria-label="Page 12" data-pdf-page="28"></div>
```

When a page break falls mid-paragraph or inside a list, the same marker appears inline as a `<span>`: in a list, at the start of the first item on the new page. Readers can cite print pages, and screen reader users can navigate by page. Don't delete these. If you move text around, move its locator with it. Printed numbers are calculated from the entry's `printed_page` in `book.yaml`; entries without one get locators with no page number.

**Text in another language:** WCAG 3.1.2 requires passages in a different language to be marked. Add `{: lang="de" }` on the line directly after the paragraph:

```markdown
Ein Augenspiegel zur Untersuchung der Netzhaut im lebenden Auge.
{: lang="de" }
```

The book's main language comes from `book.language` in `book.yaml` (default `en`).

**Citations:** reference numbers stay as `<sup>12</sup>`. The reader build links them to the numbered reference list with accessible names ("Reference 12").

**Footnotes:** standard Markdown footnotes. The marker goes where the note is cited, and the note itself goes on its own line, as its own paragraph, right after the paragraph that cites it:

```markdown
…for example, the amacrine cells.[^3] These early differences of opinion were based mainly on…

[^3]: This idea was abandoned because, among other reasons, the central retina…

Many ingenious experiments were devised…
```

The reader shows each note where it sits in the Markdown: a small shaded block labelled "Note 3", just after the paragraph, close to where the printed book had it at the foot of the page. The marker links to the note and the note links back. If you move a note in the Markdown, it moves in the reader too. Footnotes are for books that print notes at the foot of the page (like *The Pupil*); numbered reference lists stay as citations.

For a book that prints its notes at the end of each chapter instead, set `footnotes_at: end`: cleanup puts every note at the end of the entry, and the reader shows them as a numbered **Notes** list there.

## Cleanup rules

Rules go in a `clean:` section at the top level of `book.yaml`. Every setting is optional; anything you leave out uses the default.

### Heading levels (the important one)

Heading levels are set in two layers: **rules** in `book.yaml` give every chapter a good first draft, and a **heading outline** per chapter lets you correct the draft against the printed book.

#### Why marker's levels can't be trusted

Marker decides heading levels from font sizes, separately for each chapter. In *Practical Viewing of the Optic Disc*, the same kind of heading came out as H1 in one chapter and H3 in another. Rules based on marker's levels therefore break from chapter to chapter. The heading's **style** (ALL CAPS, Title Case, Sentence case) is far more consistent within a book, so rules should normally use that.

#### Rules

Each rule can match on:

- `style`: `caps` (ALL CAPS), `title` (Title Case) or `sentence` (Sentence case), or a list of them.
- `match`: a pattern the heading text must contain (case-insensitive). `"^references$"` means exactly "References".
- `from`: marker's level (or a list of levels). Rarely useful, for the reason above.

and sets `level` (2–6), or `level: text` to turn the heading into ordinary text. A rule with no conditions matches everything, so it works as a final catch-all. The **first** matching rule wins; headings matching no rule keep marker's level (H2 at most). The chapter title is always H1 and isn't affected by rules.

The rules for *Practical Viewing of the Optic Disc*:

```yaml
clean:
  headings:
    - { match: "^(references|practical viewing essentials|practical essentials to viewing in children)$", level: 2 }
    - { style: caps, level: 3 }          # ALL-CAPS subsections
    - { style: sentence, level: 4 }      # "Subretinal hemorrhage"
    - { level: 2 }                       # everything else (Title Case): main sections
```

**Numbered headings.** For books that number their headings in outline form (I. → A. → 1. → (a) → (1)), match the numbering instead of the style. Put the Roman-numeral rule before the letter rule, and use single quotes so YAML leaves the backslashes alone:

```yaml
clean:
  headings:
    - { match: '^references$', level: 2 }
    - { match: '^[IVXL]+\.\s*\S', level: 2 }      # I.  II.  III.
    - { match: '^[A-Z]\.\s*\S', level: 3 }        # A.  B.  C.
    - { match: '^\d+\.\s*\D', level: 4 }          # 1.  2.  3.
    - { match: '^\([a-z]\)\s*\S', level: 5 }      # (a) (b) (c)
    - { match: '^\(\d+\)\s*\S', level: 6 }        # (1) (2) (3)
    - { level: 2 }                                # unnumbered headings
  drop_sections: ['^contents$']
```

Chapters whose first heading level is a letter (no Roman numerals) are fine: the level-jump fix raises A., B., C. to `##` together. One ambiguity remains for review in the outlines: a letter that is also a Roman numeral ("I." after "H.", or "V.") is matched as a Roman numeral.

To work out rules for a new book, compare two or three chapters' raw headings (lines starting with `#` in `work/md/<id>/<id>.md`) with the printed pages, and look for what each real level has in common. Aim for a draft that's mostly right; the outline handles the exceptions.

#### The heading outline

The first time an entry is cleaned, its headings, with the levels the rules gave them, are written to `books/<book-id>/outline/<id>.txt`:

```
## Is the Swelling Ischemic?
## Anterior Ischemic Optic Neuropathy
### IS THE SWELLING TOXIC?
## Methanol
## Amiodarone
// ↓ may be words from inside a figure
### IS THE SWELLING HEREDITARY?— LEBER'S OPTIC NEUROPATHY
```

Check it against the printed chapter and change the mark at the start of each line:

| Mark | Meaning |
|---|---|
| `##` | main section (H2) |
| `###` | subsection (H3) |
| `####` | sub-subsection (H4) |
| `-` | not a heading: keep it as ordinary text |
| `x` | delete it (words read from inside a figure, for example) |

Here, "Methanol" and "Amiodarone" are drugs listed under "IS THE SWELLING TOXIC?", so they should be `####`. You can also correct a heading's wording on its line. Lines starting with `//` are comments; `// ↓ may be words from inside a figure` marks a heading worth checking.

Keep one line per heading, in order. Then run `clean.py` again, and the edited outline is applied. Editing an outline counts as a change, so that entry is re-cleaned automatically.

Outline lines are matched to the chapter's headings by their text, so the outline keeps working when the chapter changes a little (a heading removed by a new rule, a reworded line). A heading that has no line in the outline gets its level from the rules, and an outline line that no longer matches any heading is ignored. Both are listed in `review.md` so you can tidy the outline.

The outline is an input like `book.yaml`, not generated output: it lives outside `work/`, survives every re-clean, and belongs in version control.

If the outline can't be read (a line with an unknown mark, for example), it isn't applied. `review.md` gets a **Fix** item, and the chapter's current headings are written to `<id>.proposed.txt` so you can compare the two and carry your changes over. Delete the old outline and rename the proposed one when you're done.

If a chapter has changed a lot (reconverted, or new heading rules) and you haven't edited its outline yet, the simplest course is to delete the outline: the next clean writes a fresh one.

#### Order of work

1. Settle the `book.yaml` rules on two or three chapters.
2. Clean the whole book; this writes every outline.
3. Review and edit the outlines.
4. Only then edit the master Markdown by hand.

Changing rules or an outline re-cleans the affected entries. That's harmless until you've hand-edited the master Markdown; after that, the entry is skipped and you'd need `--force`, which replaces your edits (they're backed up, but you'd redo them).

### Other settings

| Setting | Default | Purpose |
|---|---|---|
| `chapter_title` | `book_yaml` | H1 text: `book_yaml` uses the title from `book.yaml` (avoids OCR errors); `first_heading` keeps marker's text. |
| `fix_level_jumps` | `true` | Raise headings that skip a level (H2 → H4 becomes H2 → H3). |
| `remove_lines` | panel labels and single letters | Patterns for whole lines to delete. |
| `figure_caption` | `^Figure N-N` | Pattern that identifies figure captions. Change it for books that write "Fig. 3.2" or similar. |
| `table_caption` | `^Table N-N` | Pattern that identifies table captions. |
| `references_heading` | References, Bibliography, … | Headings whose following list is the reference list. |
| `epigraphs` | `true` | Turn opening quotations with an attribution line into block quotes. |
| `drop_blank_images` | `true` | Remove nearly blank images. |
| `table_cell_breaks` | `space` | `space` replaces line breaks inside table cells with spaces; `keep` keeps them. |
| `drop_sections` | none | Heading patterns whose whole section is removed, up to the next heading. For books where each chapter opens with its own contents list: `['^contents$']`. A table that starts with one of these words is removed too, and so is a second contents table straight after it (marker often splits a long contents list in two). |
| `join_column_breaks` | `true` | Rejoin words hyphenated across a column break ("stimula- / tion") and sentences continuing in lowercase after one, skipping figures placed in between. |
| `panel_captions` | `true` | Fold panel captions ("A: …", "**B:** …") found next to a figure into that figure's caption, in letter order. |
| `footnotes` | `false` | Turn numbered notes at the foot of a page into Markdown footnotes (below). Turn on for books that print footnotes. |
| `footnotes_at` | `paragraph` | Where notes go: `paragraph` puts each one after the paragraph citing it and shows it there in the reader; `end` puts them all at the end of the entry and shows them as a Notes list. Used by the reader build too. |
| `portrait_captions` | `true` | Caption portraits that are printed with a name and life dates instead of a "Figure N" caption. |
| `simple_math` | `true` | Rewrite LaTeX symbols and simple formulas as plain characters, superscripts and subscripts. |
| `merge_table_continuations` | `true` | Join a table continued on the next page back into one table, when both parts have the same number of columns. |
| `drop_repeated_title` | `true` | Remove a heading that only repeats the chapter title ("CHAPTER 3. THE LIGHT REFLEX"). |
| `join_reference_continuations` | `true` | Rejoin reference entries split by a column, page or plate (step 10 above). Applies only to lists that are mostly references. |

Patterns are regular expressions. Changing any rule marks every entry for re-cleaning.

### Footnotes

With `footnotes: true`, the cleanup looks for notes printed at the foot of a page: a paragraph that starts with a superscript number (`<sup>3</sup> This idea was…`), or a short run of paragraphs starting "3. …" that interrupts the text. For each note it searches the text just before it for the matching marker (a superscript 3, or a 3 written straight after a word, as OCR often reads it) and replaces the marker with `[^3]`. The note becomes `[^3]: …` and goes right after the paragraph containing the marker (when the marker is mid-paragraph, after the end of that paragraph). If the marker wasn't found, the note stays where it was printed, so it's easy to find while you look for its marker.

What to check in `review.md`:

- *footnote N isn't referenced in the text*: the note was found but its marker wasn't, usually because OCR dropped or misread the small number. Put `[^N]` where the note is cited; if that's in another paragraph, move the note after that paragraph too.
- *footnote reference without a definition* (**Fix**): a `[^N]` in the text has no note. Restore the note or remove the marker.

- *footnote N appears twice in this chapter*: the first note numbered N was moved; the second was left in the text. This happens in books that restart note numbers on each page. Give the second one a new number that isn't used in the entry, as `[^N]` at its marker and `[^N]: …` after its paragraph, and delete the leftover paragraph.

Notes keep the numbers printed in the book.

### Example: *The Pupil*

The rules for *The Pupil* combine numbered headings, footnotes and contents removal. Its "Additions" paragraphs (printed in small type after a section) are headings to marker, so a rule turns them back into text:

```yaml
clean:
  footnotes: true
  drop_sections: ['^contents$']
  headings:
    - { match: '(^|\. )additions$', level: text }
    - { match: '^references$', level: 2 }
    - { match: '^[IVXL]+\.\s*\S', level: 2 }
    - { match: '^[A-Z]\.\s*\S', level: 3 }
    - { match: '^\d+\.\s*\D', level: 4 }
    - { match: '^\([a-z]\)\s*\S', level: 5 }
    - { match: '^\(\d+\)\s*\S', level: 6 }
    - { level: 2 }
```

## Reviewing a chapter

First review the heading outlines (above). Then open `work/clean/review.md`. Each item gives the entry, line number and what to look at.

- **Fix** items are likely accessibility failures: missing alt text, skipped heading levels, tables without header cells, more than one H1, empty links.
- **Review** items need a decision:
  - *heading may be text from inside a figure* / *short line near a figure*: marker read words printed inside an image (a title page, a labelled diagram) as text. If so, delete them; the image and its caption already carry that content.
  - *figure caption not attached to an image*: no image could be paired with it. Find the image and put it directly above the caption.
  - *page N has several figures and some images had no printed figure number*: the pairing on that page was partly a guess. Check that each figure has the right images, and move image lines between figures if not.
  - *no image on the caption's page; used the image(s) from the facing page*: check the pairing.
  - *line in the reference list isn't a numbered reference* / *reference list numbering jumps*: marker split a reference across lines, or turned its number into a bullet ("- Hoyt WF…" where "10." should be). Join the stray line onto the reference above, or put the number back. Citations are linked by these numbers in Step 4, so they need to be right.
  - *table row … looks like a group heading*: replace that row with `<tr><th colspan="9" scope="rowgroup">Group name</th></tr>` (using the table's number of columns).
  - *reference list numbering jumps* (**Fix**): usually a reference merged into the one before it, or lost. If the printed book itself skips or repeats the number, add `<!-- as printed -->` at the end of that reference's line; the check then accepts it, and the build still shows the number as printed (a number printed twice gets its own link target, so the page stays valid HTML). The same marker accepts a line in a reference list that isn't a reference, such as a printed note. It's invisible in the reader and works only in reference lists.
  - *this reference looks like the rest of the one above it*: a reference split in two by a page or column break that wasn't joined automatically (usually because the first half already ends with a year, so it might be complete). Compare with the printed page: if it's one reference, join the two lines; if the second is a separate reference that lost its authors, restore them.
  - *table has only one column: it's probably a list*: the PDF's "table" is a single column of items, which reads better, and is simpler for screen readers, as a list. Compare with the printed page; if it is a list, rewrite it. A first row that names the list becomes its title, and the "Table N" line stays, so references to the table still make sense:

    ```markdown
    **Table 8-1.**

    <table>
      <tr><td>Causes of Pigmented Disc Lesions</td></tr>
      <tr><td>Melanocytoma</td></tr>
      <tr><td>Papilla nigra</td></tr>
    </table>
    ```

    becomes

    ```markdown
    **Table 8-1. Causes of Pigmented Disc Lesions**

    - Melanocytoma
    - Papilla nigra
    ```

    Items under a line ending in a colon ("Manifesting as:") go one level in, with four spaces before the `-`. If the one-column table turns out to be OCR fragments rather than a list, rebuild it from the printed page or delete it. If it's a genuine one-column table, leave it: the item is only a suggestion.
  - *table follows another table with a different number of columns*: usually the second half of a table that continues on the next page, read with a column missing or extra. If it is, move its rows into the first table (fixing the columns) and delete its `<table>` tags. Tables with the same number of columns are joined automatically.
  - *the same words repeat many times in a row*: OCR sometimes gets stuck and writes a word over and over, or copies one table cell into every column. Compare with the printed page and correct it.
  - *LaTeX math in text*: a formula too complex to rewrite automatically. Check it against the page; rewrite it as text if you can (`<sup>`, `<sub>` and ordinary symbols), since screen readers read raw LaTeX poorly.

Then edit `work/clean/<id>/<id>.md` and re-run the check:

```
python pipeline/clean.py books/my-book-1e/book.yaml --check
```

Also read the chapter itself in a Markdown previewer. The check can't find OCR mistakes or a caption whose second paragraph ended up as body text.

## Your edits are protected

As in Step 2:

- An edited entry counts as up to date and is never re-cleaned on a normal run.
- If the raw Markdown, the cleanup rules or the entry's heading outline change, the edited entry is **skipped** with a message, rather than overwritten.
- `--only <id> --force` re-cleans it anyway, saving your version to `work/clean/_backups/` first.

Review items recorded during cleaning (figure pairings, table group rows) disappear from `review.md` once the text they point at has been edited away.

## What automatic checks can't confirm

The checker narrows the manual work; it doesn't replace it. Passing it doesn't make a chapter WCAG compliant on its own. Final confirmation needs the built reader tested with a screen reader (such as NVDA) and an automated tool (such as axe), which is part of the reader build step.

| WCAG 2.1 criterion | Handled here by |
|---|---|
| 1.1.1 Non-text Content | Alt text on every image; captions as long descriptions; decorative images marked |
| 1.3.1 Info and Relationships | Heading hierarchy, figures with captions, table headers and captions, real lists, quotations |
| 1.3.2 Meaningful Sequence | Rejoined paragraphs, figure text removed from the reading order |
| 2.4.4 Link Purpose | Citation links named in the build ("Reference 12") |
| 2.4.6 Headings and Labels | Correct, descriptive headings; title from `book.yaml` |
| 3.1.1 / 3.1.2 Language | `book.language`; `{: lang="…" }` on other-language passages |

## Checklist

- [ ] Heading rules in `book.yaml` tested on at least two chapters
- [ ] `clean.py` run for every entry
- [ ] Every heading outline checked against the printed book and re-applied
- [ ] Every **Fix** item in `review.md` resolved
- [ ] Every **Review** item decided
- [ ] Each chapter read through once in a previewer
- [ ] Other-language passages marked
- [ ] Footnotes (if the book has them): every note linked to its marker
- [ ] `clean.py --check` shows `0 to fix`

## What happens next

Step 4 builds the reader from the master Markdown: chapter HTML with figures, captions, linked citations and footnotes, plus the manifests, the search index and the retrieval export.
