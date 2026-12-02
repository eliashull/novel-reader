#!/usr/bin/env python3
"""
index_search.py — load a built book's search records into MeiliSearch.

Run this on the server, against the local MeiliSearch (not through the Apache
proxy, which only allows searching). All books share one index; each record
carries its book's id, and the reader searches with a filter on it.

    python3 index_search.py site/books/<book-id>/search-index.json
    python3 index_search.py site/books/*/search-index.json        # every book

The master key is read from the MEILI_MASTER_KEY environment variable, or asked for
(not shown as you type). --key also works, but leaves the key in your shell history.

Options:
    --host http://127.0.0.1:7700   (default)
    --index novel                  (default)

Each run replaces the book's previous records, so rebuilding and re-indexing a
book never leaves stale sections behind. Other books in the index are untouched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SETTINGS = {
    "filterableAttributes": ["book", "entry"],
    "searchableAttributes": ["headingText", "entryTitle", "text", "bookTitle"],
    "displayedAttributes": ["id", "book", "bookTitle", "entry", "entryTitle",
                            "headingId", "headingText", "page", "text"],
}


def call(host, key, method, path, body=None, retries=12):
    """One request to MeiliSearch. If it can't be reached (restarting, say), wait and try
    again for up to a minute before giving up."""
    for attempt in range(retries + 1):
        try:
            return _call(host, key, method, path, body)
        except urllib.error.HTTPError:
            raise                                       # MeiliSearch answered with an error: report it
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise SystemExit(f"MeiliSearch didn't answer for over a minute ({getattr(e, 'reason', e)}). "
                                 f"Check the server has free disk space (df -h /) and memory (free -m), "
                                 f"and that MeiliSearch is running (systemctl status meilisearch), "
                                 f"then run this again: it starts each book afresh.")
            if attempt == 0:
                print(f"  MeiliSearch isn't answering ({getattr(e, 'reason', e)}) — waiting for it…",
                      file=sys.stderr)
            time.sleep(5)


def _call(host, key, method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(host.rstrip("/") + path, data=data, method=method, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        raise RuntimeError(f"{method} {path} failed ({e.code}): {detail}") from None
    # URLError (MeiliSearch not reachable) is handled by call()


def wait(host, key, task, label):
    uid = task.get("taskUid", task.get("uid"))
    if uid is None:
        return
    for _ in range(600):
        t = call(host, key, "GET", f"/tasks/{uid}")
        if t.get("status") == "succeeded":
            return
        if t.get("status") == "failed":
            raise RuntimeError(f"{label} failed: {t.get('error')}")
        time.sleep(0.5)
    raise RuntimeError(f"{label} did not finish in time")


def ensure_index(host, key, index):
    try:
        call(host, key, "GET", f"/indexes/{index}")
    except RuntimeError as e:
        if "(404)" not in str(e):
            raise
        wait(host, key, call(host, key, "POST", "/indexes", {"uid": index, "primaryKey": "id"}), "creating the index")
        print(f"Created index '{index}'.")
    wait(host, key, call(host, key, "PATCH", f"/indexes/{index}/settings", SETTINGS), "updating index settings")


def safe_id(rid, book: str) -> str:
    """MeiliSearch ids may only use letters, digits, - and _, up to 511 bytes. A record id made
    from a very long or unusual heading gets a short id instead, the same on every run."""
    rid = str(rid)
    if re.fullmatch(r"[A-Za-z0-9_-]{1,400}", rid):
        return rid
    return f"{re.sub(r'[^A-Za-z0-9_-]', '-', book)[:100]}--h{hashlib.sha1(rid.encode('utf-8')).hexdigest()[:20]}"


def index_book(host, key, index, path: Path, batch=100):
    records = json.loads(path.read_text(encoding="utf-8"))
    if not records:
        print(f"{path}: no records, skipped")
        return
    books = {r["book"] for r in records}
    if len(books) != 1:
        raise RuntimeError(f"{path}: expected records for one book, found {sorted(books)}")
    book = books.pop()
    for r in records:
        r["id"] = safe_id(r["id"], book)
    wait(host, key, call(host, key, "POST", f"/indexes/{index}/documents/delete",
                         {"filter": f'book = "{book}"'}), f"removing old records for {book}")
    for i in range(0, len(records), batch):
        wait(host, key, call(host, key, "POST", f"/indexes/{index}/documents", records[i:i + batch]),
             f"adding records {i + 1}–{min(i + batch, len(records))}")
    print(f"{book}: indexed {len(records)} records")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Load built books' search records into MeiliSearch")
    ap.add_argument("files", nargs="+", type=Path, help="search-index.json file(s) from site/books/<id>/")
    ap.add_argument("--key", help="MeiliSearch master (or admin) key (default: $MEILI_MASTER_KEY, or asked for)")
    ap.add_argument("--host", default="http://127.0.0.1:7700")
    ap.add_argument("--index", default="novel")
    ap.add_argument("--batch", type=int, default=100,
                    help="records sent at a time (default 100; lower it on a server with little memory)")
    args = ap.parse_args(argv)
    if not args.key:
        import getpass
        import os
        args.key = os.environ.get("MEILI_MASTER_KEY") or getpass.getpass("MeiliSearch master key: ")
    try:
        version = call(args.host, args.key, "GET", "/version").get("pkgVersion", "0")
        major, minor = (int(x) for x in (version.split(".") + ["0"])[:2])
        if (major, minor) < (1, 2):
            print(f"MeiliSearch {version} is too old: version 1.2 or later is needed "
                  f"(to replace a book's records). Upgrade MeiliSearch, then run this again.", file=sys.stderr)
            return 1
        ensure_index(args.host, args.key, args.index)
        for f in args.files:
            if not f.exists():
                print(f"File not found: {f}", file=sys.stderr)
                return 1
            index_book(args.host, args.key, args.index, f, batch=max(1, args.batch))
    except (RuntimeError, urllib.error.URLError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
