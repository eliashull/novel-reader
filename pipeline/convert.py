#!/usr/bin/env python3
"""
convert.py — Step 2: convert each entry in book.yaml from PDF to Markdown with marker.

Reads the checked structure from book.yaml (Step 1), loads marker's models once,
and converts each entry's page range separately into:

    books/<book-id>/work/md/<entry-id>/
        <entry-id>.md         Markdown (image links point to images/)
        images/               figures extracted by marker
        marker-meta.json      marker's metadata for the entry
        .done.json            record of what was converted, used for caching

and writes books/<book-id>/work/md/manifest.json summarising every entry.

Entries that are already converted with the same inputs are skipped, so the
command can be re-run after a crash or to pick up changes. Markdown you have
edited by hand is never overwritten unless you pass --force (a backup is kept).

Usage:
    python pipeline/convert.py books/<book-id>/book.yaml               # convert everything not yet done
    python pipeline/convert.py books/<book-id>/book.yaml --only ch03    # one entry (comma-separate several)
    python pipeline/convert.py books/<book-id>/book.yaml --list         # show status, convert nothing
    python pipeline/convert.py books/<book-id>/book.yaml --only ch03 --force   # reconvert

See docs/02-pdf-to-markdown.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gc
import hashlib
import json
import re
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from structure import Structure, Unit, resolve, print_report  # noqa: E402

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

CONVERTER_VERSION = 1   # bump when this script's output format changes, to invalidate caches

# Quality flags (see docs): below this many words per page an entry is flagged
LOW_TEXT_WORDS_PER_PAGE = 80


# ── Helpers ─────────────────────────────────────────────────────────────────

def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def marker_version() -> str:
    try:
        from importlib.metadata import version
        return version("marker-pdf")
    except Exception:  # noqa: BLE001
        return "unknown"


def describe_device() -> str:
    try:
        import torch
    except ImportError:
        return "PyTorch not installed"
    if torch.cuda.is_available():
        name = torch.cuda.get_device_name(0)
        mem = torch.cuda.get_device_properties(0).total_memory / 2**30
        return f"CUDA GPU: {name} ({mem:.1f} GB)"
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if mps is not None and mps.is_available():
        return "Apple Silicon GPU (MPS)"
    return "CPU only — conversion will be slow (see docs: GPU setup)"


def free_gpu_memory() -> None:
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def is_out_of_memory(exc: BaseException) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "out of memory" in text or "outofmemory" in text


def markdown_stats(md: str, pages: int) -> dict:
    """Simple quality numbers for the converted Markdown."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)          # drop image links
    words = len(re.findall(r"[A-Za-z0-9]+", text))
    headings = {f"h{n}": 0 for n in range(1, 7)}
    for m in re.finditer(r"^(#{1,6})\s+\S", md, re.MULTILINE):
        headings[f"h{len(m.group(1))}"] += 1
    table_rows = len(re.findall(r"^\s*\|.*\|\s*$", md, re.MULTILINE))
    images = len(re.findall(r"!\[[^\]]*\]\([^)]*\)", md))
    equations = len(re.findall(r"\$\$", md)) // 2
    return {
        "pages": pages,
        "words": words,
        "words_per_page": round(words / pages) if pages else 0,
        "headings": headings,
        "images": images,
        "table_rows": table_rows,
        "display_equations": equations,
    }


def heading_summary(stats: dict) -> str:
    parts = [f"{k.upper()}×{v}" for k, v in stats["headings"].items() if v]
    return ", ".join(parts) if parts else "none"


def quality_flags(unit: Unit, stats: dict) -> list[str]:
    flags = []
    if unit.kind in ("chapter", "section_intro"):
        if stats["pages"] >= 3 and stats["words_per_page"] < LOW_TEXT_WORDS_PER_PAGE:
            flags.append(f"low text ({stats['words_per_page']} words/page) — check OCR")
        if unit.kind == "chapter" and stats["pages"] >= 4:
            h23 = stats["headings"]["h2"] + stats["headings"]["h3"]
            if h23 == 0:
                flags.append("no H2/H3 headings — reader navigation will be flat")
            elif stats["pages"] >= 10 and h23 < stats["pages"] / 10:
                flags.append(f"few H2/H3 headings ({h23} for {stats['pages']} pages) — "
                             f"check heading levels: {heading_summary(stats)}")
    return flags


def save_images(images: dict, image_dir: Path) -> dict[str, str]:
    """Save marker's images; returns {marker name: saved file name}."""
    saved: dict[str, str] = {}
    if not images:
        return saved
    image_dir.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    import io
    for name, data in images.items():
        if not data:
            continue
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(name)).name) or "image.png"
        dest = image_dir / safe
        try:
            if isinstance(data, Image.Image):
                img = data
            elif isinstance(data, bytes):
                img = Image.open(io.BytesIO(data))
            else:
                print(f"      [WARN] skipping image {name}: unsupported type {type(data).__name__}")
                continue
            fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP",
                   "gif": "GIF"}.get(dest.suffix.lower().lstrip("."))
            if fmt is None:
                dest = dest.with_suffix(".png")
                fmt = "PNG"
            if fmt == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            img.save(dest, fmt)
            saved[str(name)] = dest.name
        except Exception as e:  # noqa: BLE001
            print(f"      [WARN] could not save image {name}: {e}")
    return saved


def rewrite_image_links(md: str, saved: dict[str, str]) -> str:
    """Point image links at images/<file>. marker links images by bare file name."""
    def repl(m):
        alt, target = m.group(1), m.group(2).strip()
        key = target.split("/")[-1]
        for original, new in saved.items():
            if key == original or key == Path(original).name:
                return f"![{alt}](images/{new})"
        return m.group(0)
    return re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", repl, md)


# ── Marker ──────────────────────────────────────────────────────────────────

class Marker:
    """Loads marker's models once and converts page ranges."""

    def __init__(self, extra_config: dict):
        from marker.models import create_model_dict
        from marker.converters.pdf import PdfConverter
        self._PdfConverter = PdfConverter
        self.extra_config = dict(extra_config or {})
        t = time.time()
        print("Loading marker models (first run downloads them; this can take several minutes)...")
        self.models = create_model_dict()
        print(f"Models loaded in {time.time() - t:.0f}s\n")

    def convert(self, pdf: str, start: int, end: int):
        config = dict(self.extra_config)
        config["page_range"] = list(range(start - 1, end))       # marker counts from 0
        converter = self._PdfConverter(config=config, artifact_dict=self.models)
        return converter(pdf)


# ── Per-entry work ──────────────────────────────────────────────────────────

# marker settings that change speed or memory use but not the text marker produces;
# changing them doesn't make finished entries out of date
PERFORMANCE_ONLY = re.compile(r"(batch_size|workers|disable_tqdm|disable_multiprocessing|max_concurrency)$")


def output_settings(marker_cfg: dict) -> dict:
    return {k: v for k, v in marker_cfg.items() if not PERFORMANCE_ONLY.search(k)}


def cache_key(unit: Unit, pdf_hash: str, marker_cfg: dict) -> dict:
    return {
        "pdf_sha256": pdf_hash,
        "pdf_pages": [unit.pdf_start, unit.pdf_end],
        "marker_version": marker_version(),
        "marker_config": output_settings(marker_cfg),
        "converter_version": CONVERTER_VERSION,
    }


def entry_status(unit: Unit, out_dir: Path, key: dict) -> tuple[str, dict | None]:
    """Returns (status, done_record). status: new | up-to-date | changed | edited-changed | edited"""
    done_file = out_dir / ".done.json"
    md_file = out_dir / f"{unit.id}.md"
    if not done_file.exists() or not md_file.exists():
        return "new", None
    try:
        done = json.loads(done_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return "new", None
    if done.get("imported"):
        return "imported", done                     # from an earlier build (import_html.py)
    edited = sha256_text(md_file.read_text(encoding="utf-8")) != done.get("md_sha256")
    same = done.get("key") == key
    if same:
        return ("edited" if edited else "up-to-date"), done
    return ("edited-changed" if edited else "changed"), done


def convert_entry(marker: Marker, unit: Unit, out_dir: Path, key: dict, edited: bool) -> dict:
    t0 = time.time()
    rendered = marker.convert(unit.pdf, unit.pdf_start, unit.pdf_end)
    seconds = time.time() - t0

    # Write into a fresh folder, backing up Markdown that was edited by hand
    if out_dir.exists():
        md_old = out_dir / f"{unit.id}.md"
        if edited and md_old.exists():
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_dir = out_dir.parent / "_backups"
            backup_dir.mkdir(exist_ok=True)
            backup = backup_dir / f"{unit.id}-{stamp}.md"
            shutil.copy2(md_old, backup)
            print(f"      your edited Markdown was backed up to {backup}")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    saved = save_images(getattr(rendered, "images", None) or {}, out_dir / "images")
    md = rewrite_image_links(rendered.markdown or "", saved)
    (out_dir / f"{unit.id}.md").write_text(md, encoding="utf-8")

    meta = getattr(rendered, "metadata", None)
    (out_dir / "marker-meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    stats = markdown_stats(md, unit.page_count)
    done = {
        "id": unit.id,
        "title": unit.title,
        "key": key,
        "md_sha256": sha256_text(md),
        "converted_at": dt.datetime.now().isoformat(timespec="seconds"),
        "seconds": round(seconds, 1),
        "images_saved": len(saved),
        "stats": stats,
    }
    (out_dir / ".done.json").write_text(json.dumps(done, indent=2), encoding="utf-8")
    return done


# ── Main ────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Step 2: convert book entries from PDF to Markdown")
    ap.add_argument("yaml", type=Path, help="Path to book.yaml")
    ap.add_argument("--only", help="Comma-separated entry ids to convert, e.g. ch01,ch02")
    ap.add_argument("--force", action="store_true",
                    help="Reconvert even if up to date or edited by hand (edited Markdown is backed up)")
    ap.add_argument("--list", action="store_true", help="Show each entry's status and exit")
    args = ap.parse_args(argv)

    if not args.yaml.exists():
        print(f"File not found: {args.yaml}", file=sys.stderr)
        return 1

    # Step 1 checks must pass first
    st: Structure = resolve(args.yaml)
    if st.errors:
        print_report(st)
        print("\nbook.yaml has errors — fix them (Step 1) before converting.")
        return 1

    import yaml as _yaml
    raw = _yaml.safe_load(args.yaml.read_text(encoding="utf-8")) or {}
    convert_cfg = raw.get("convert") or {}
    marker_cfg = convert_cfg.get("marker_config") or {}
    if not isinstance(marker_cfg, dict):
        print("convert.marker_config must be a mapping of marker option names to values")
        return 1

    book_id = st.book["id"]
    md_root = args.yaml.parent / "work" / "md"
    md_root.mkdir(parents=True, exist_ok=True)

    units = st.units
    if args.only:
        wanted = [x.strip() for x in args.only.split(",") if x.strip()]
        unknown = [w for w in wanted if w not in {u.id for u in units}]
        if unknown:
            print(f"Unknown entry id(s): {', '.join(unknown)}")
            print("Valid ids: " + ", ".join(u.id for u in units))
            return 1
        units = [u for u in units if u.id in wanted]

    print(f"{st.book.get('title')}  [{book_id}]")
    print(f"marker-pdf {marker_version()} — {describe_device()}")
    if marker_cfg:
        print(f"marker settings from book.yaml: {marker_cfg}")
    print()

    # Hash each PDF once
    pdf_hashes: dict[str, str] = {}
    for u in units:
        if u.pdf not in pdf_hashes:
            pdf_hashes[u.pdf] = sha256_file(Path(u.pdf))

    plan = []
    for u in units:
        key = cache_key(u, pdf_hashes[u.pdf], marker_cfg)
        status, done = entry_status(u, md_root / u.id, key)
        if status in ("changed", "edited-changed") and done:
            # an older version recorded every setting, batch sizes included: compare
            # only the settings that affect marker's output
            old_key = done.get("key", {})
            if output_settings(old_key.get("marker_config") or {}) == output_settings(marker_cfg) \
                    and {k: v for k, v in old_key.items() if k != "marker_config"} == \
                        {k: v for k, v in key.items() if k != "marker_config"}:
                status = "up-to-date" if status == "changed" else "edited"
        plan.append((u, key, status, done))

    labels = {
        "new": "to convert",
        "up-to-date": "up to date",
        "edited": "up to date (edited by hand)",
        "changed": "to reconvert (inputs changed)",
        "edited-changed": "EDITED — inputs changed; skipped unless --force",
        "imported": "imported from an earlier build (import_html.py); skipped unless --force",
    }
    if args.list:
        print(f"{'ID':<14} {'PDF PAGES':>11}  STATUS")
        for u, _, status, _ in plan:
            print(f"{u.id:<14} {f'{u.pdf_start}–{u.pdf_end}':>11}  {labels[status]}")
        return 0

    todo = []
    for u, key, status, done in plan:
        if args.force or status in ("new", "changed"):
            todo.append((u, key, status))
    total_pages = sum(u.page_count for u, _, _ in todo)
    print(f"{len(todo)} of {len(plan)} entries to convert ({total_pages} pages)")
    imported = [u.id for u, _, status, _ in plan if status == "imported"]
    if imported and not args.force:
        print(f"  {len(imported)} entr{'y' if len(imported) == 1 else 'ies'} imported from an earlier build — "
              f"not converted (use --only … --force to convert one from the PDF instead)")
    for u, _, status, _ in plan:
        if status == "edited-changed" and not args.force:
            print(f"  [SKIP] {u.id}: edited by hand, but its pages or settings changed. "
                  f"Use --only {u.id} --force to reconvert (your edits are backed up).")
    if not todo:
        print("Nothing to do.")
        write_manifest(st, md_root, plan)
        return 0

    try:
        marker = Marker(marker_cfg)
    except ImportError as e:
        print(f"Could not import marker: {e}\nInstall it with: pip install -r requirements.txt")
        return 1

    failures = []
    pages_done = 0
    started = time.time()
    for i, (u, key, status) in enumerate(todo, 1):
        eta = ""
        if pages_done:
            rate = (time.time() - started) / pages_done
            eta = f", about {(total_pages - pages_done) * rate / 60:.0f} min left"
        print(f"[{i}/{len(todo)}] {u.id} — {u.title[:60]} "
              f"(PDF {u.pdf_start}–{u.pdf_end}, {u.page_count} pages{eta})")
        try:
            done = convert_entry(marker, u, md_root / u.id, key,
                                 edited=status in ("edited", "edited-changed"))
            s = done["stats"]
            print(f"      done in {done['seconds']:.0f}s — {s['words']:,} words, "
                  f"headings {heading_summary(s)}, {done['images_saved']} images")
            for flag in quality_flags(u, s):
                print(f"      [CHECK] {flag}")
        except KeyboardInterrupt:
            print("\nStopped. Finished entries are kept; run the same command to continue.")
            write_manifest(st, md_root, plan)
            return 1
        except Exception as e:  # noqa: BLE001
            failures.append(u.id)
            if is_out_of_memory(e):
                print("      [FAILED] GPU ran out of memory. See docs: 'Out of memory'.")
            else:
                print(f"      [FAILED] {type(e).__name__}: {e}")
                log = md_root / f"{u.id}-error.log"
                log.write_text(traceback.format_exc(), encoding="utf-8")
                print(f"      details: {log}")
        finally:
            pages_done += u.page_count
            free_gpu_memory()

    elapsed = time.time() - started
    print(f"\nFinished in {elapsed / 60:.1f} min.")
    write_manifest(st, md_root, plan)
    if failures:
        print(f"{len(failures)} failed: {', '.join(failures)}. Fix the cause and run again; "
              f"finished entries will be skipped.")
        return 1
    print(f"Markdown is in {md_root}")
    return 0


def write_manifest(st: Structure, md_root: Path, plan) -> None:
    """Summarise every entry's conversion state for Step 3 and for review."""
    entries = []
    for u, _, _, _ in plan:
        out = md_root / u.id
        done_file = out / ".done.json"
        done = None
        if done_file.exists():
            try:
                done = json.loads(done_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                done = None
        md_file = out / f"{u.id}.md"
        edited = bool(done and md_file.exists()
                      and sha256_text(md_file.read_text(encoding="utf-8")) != done.get("md_sha256"))
        entries.append({
            "id": u.id,
            "kind": u.kind,
            "title": u.title,
            "section_id": u.section_id,
            "pdf_pages": [u.pdf_start, u.pdf_end],
            "printed_page": u.printed_page,
            "authors": u.authors,
            "markdown": f"{u.id}/{u.id}.md" if md_file.exists() else None,
            "converted": bool(done and not done.get("imported")),
            "imported": bool(done and done.get("imported")),       # brought in by import_html.py
            "edited_by_hand": edited,
            "stats": done.get("stats") if done else None,
            "flags": quality_flags(u, done["stats"]) if done and done.get("stats") else [],
        })
    # Merge with entries not in this run (when --only was used)
    manifest_path = md_root / "manifest.json"
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            ids = {e["id"] for e in entries}
            order = [u.id for u in st.units]
            merged = {e["id"]: e for e in old.get("entries", []) if e["id"] not in ids}
            merged.update({e["id"]: e for e in entries})
            entries = [merged[i] for i in order if i in merged]
        except Exception:  # noqa: BLE001
            pass
    manifest = {
        "book": st.book,
        "sections": [{"id": s.id, "num": s.num, "title": s.title,
                      "intro_id": s.intro_id, "chapter_ids": s.chapter_ids} for s in st.sections],
        "entries": entries,
        "written_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
