# Step 2 — Converting PDF Pages to Markdown

This step reads the checked `book.yaml` from Step 1 and converts each entry (front matter, section intros, chapters, back matter) from its PDF pages to Markdown using [marker](https://github.com/datalab-to/marker). Marker runs OCR and layout detection, so it handles scanned books and recognizes headings, tables, figures and equations.

Each entry is converted separately, with marker's models loaded only once per run. Finished entries are kept, so you can stop and restart at any time, and Markdown you edit by hand is protected.

## Before you start

**Step 1 must pass.** The converter runs the Step 1 checker first and stops if `book.yaml` has errors.

**Install the requirements** (once, in your virtual environment if you use one):

```
pip install -r requirements.txt
```

**Use your GPU.** On CPU, marker is very slow. Check that PyTorch sees your NVIDIA GPU:

```
python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

This should print `True`. If it prints `False`, install the CUDA build of PyTorch: get the command from the selector at pytorch.org, and run it **after** `pip install -r requirements.txt`, because installing the requirements can replace a CUDA build with the CPU one. The converter prints which device it's using when it starts.

## Running it

```
python pipeline/convert.py books/my-book-1e/book.yaml
```

The first run downloads marker's models (several GB), which can take a while. Each entry then prints a line when it finishes:

```
[3/16] ch02 — What Should I Look for in the Normal Fundus? (PDF 61–120, 60 pages, about 41 min left)
      done in 212s — 18,402 words, 6 H2 / 21 H3 headings, 34 images
```

**Stopping and restarting.** Press Ctrl+C at any point. Finished entries are kept; running the same command again continues with the rest.

**Converting some entries only:**

```
python pipeline/convert.py books/my-book-1e/book.yaml --only ch01
python pipeline/convert.py books/my-book-1e/book.yaml --only ch03,ch04,ch05
```

This is the best way to start with a new book: convert one chapter, review it, and adjust settings if needed before converting everything.

**Checking status without converting:**

```
python pipeline/convert.py books/my-book-1e/book.yaml --list
```

## What it produces

```
books/my-book-1e/work/md/
  manifest.json          summary of every entry (used by Step 3)
  ch01/
    ch01.md              the Markdown
    images/              figures extracted by marker
    marker-meta.json     marker's own metadata
    .done.json           what was converted and when (used for caching)
  ch02/
  ...
  _backups/              copies of hand-edited Markdown, made before reconverting
```

Image links in the Markdown point to `images/…`, so the files preview correctly in any Markdown viewer.

The `work/` folder is generated output and is excluded from git.

## Reviewing the output

Open each `.md` file in a Markdown previewer (VS Code's preview, Typora or Obsidian all work). For a scanned textbook, look at:

- **Headings.** Chapter title as `#`, main sections as `##`, subsections as `###`. The reader builds its navigation from H2 and H3, so this matters most. Marker sometimes gets levels wrong on scans.
- **Running headers, footers and page numbers** left in the middle of paragraphs.
- **Tables**, which are the hardest thing for marker to get right.
- **Figures and captions**: check that figures are present and captions sit next to them.
- **OCR errors** in names, drug doses and numbers.

The converter also flags likely problems as it goes, and records them in `manifest.json`:

- `low text (N words/page) — check OCR`: very little text for the page count. Either the pages are mostly figures (fine), or OCR failed (look at the Markdown).
- `no H2/H3 headings — reader navigation will be flat`: marker found no section headings. Usually needs fixing by hand.

## Editing the Markdown

You can fix the Markdown directly, and your edits are safe:

- An edited entry counts as **up to date** and is never reconverted on a normal run.
- If you later change that entry's pages in `book.yaml` or the marker settings, the converter **skips** it and tells you, rather than overwriting your edits.
- To deliberately reconvert an edited entry, use `--only <id> --force`. Your edited version is copied to `work/md/_backups/` first.

Fix things here that marker got wrong in the content: OCR errors, broken tables, misplaced captions. Heading-level cleanup across a whole book may be easier in a later step, so it's fine to note patterns rather than fixing every heading by hand.

## When entries are reconverted

An entry is converted again only when something that affects its output changes:

- the PDF file itself (the converter fingerprints it),
- the entry's PDF pages in `book.yaml`,
- the marker settings in `book.yaml` that affect its output (such as `force_ocr`),
- the installed marker version.

Changing titles, authors or printed page numbers in `book.yaml` doesn't trigger reconversion, since those aren't part of marker's output. Neither do settings that only affect speed or memory use (anything ending in `batch_size` or `workers`), so you can tune those partway through a book.

## Marker settings

You can pass settings to marker for a book by adding a `convert` section to its `book.yaml`:

```yaml
convert:
  marker_config:
    force_ocr: true
```

The settings go to marker unchanged. Option names depend on the marker version, so check them in your installation:

```
marker_single --help
```

Command-line options there (written `--some_option`) are, as far as I know, the same names used here (`some_option`). Test any setting on one chapter with `--only` before converting a whole book. Changing these settings marks every entry for reconversion.

## GPU memory (4 GB cards)

Marker can use more memory than a 4 GB card has. If an entry fails with:

```
[FAILED] GPU ran out of memory. See docs: 'Out of memory'.
```

the run continues with the other entries. To finish the failed one:

1. **Close other programs that use the GPU** (browsers with many tabs, games, video calls) and run the same command again. Only the failed entries run.
2. **Lower marker's batch sizes** in `convert.marker_config`. Look in `marker_single --help` for options ending in `batch_size`. Smaller values use less memory and run a little slower. Batch sizes don't affect marker's output, so changing them doesn't mark finished entries for reconversion.
3. **Fall back to the CPU** for that entry only. It's slow, but it always fits:
   - Windows (Command Prompt): `set TORCH_DEVICE=cpu` then run with `--only <id>`, then `set TORCH_DEVICE=` to switch back.
   - PowerShell: `$env:TORCH_DEVICE="cpu"`, and `Remove-Item Env:TORCH_DEVICE` afterwards.
   - macOS/Linux: `TORCH_DEVICE=cpu python pipeline/convert.py ... --only <id>`.

## Other failures

If an entry fails with another error, the full error is saved to `work/md/<id>-error.log` and the run continues. Fix the cause and run the same command again; only unfinished entries are converted.

## Time

Conversion time grows with the number of pages and depends heavily on the GPU. As a rough guide, measure your first chapter and scale by page count; the converter also prints an estimate of the time left as it goes. Running everything overnight is a reasonable approach for a large textbook.

## Checklist

- [ ] `torch.cuda.is_available()` prints `True`, and the converter reports your GPU
- [ ] One chapter converted with `--only` and reviewed before the full run
- [ ] Full run finished with no `[FAILED]` entries (`--list` shows everything up to date)
- [ ] Each `[CHECK]` flag looked at
- [ ] Markdown spot-checked for headings, tables, figures and OCR errors

## What happens next

Step 3 cleans each entry's raw Markdown into the book's master Markdown and checks it for accessibility problems. See docs/03-cleanup.md.
