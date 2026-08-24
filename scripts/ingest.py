#!/usr/bin/env python3
"""Merge the raw bookmark exports into one canonical, deduplicated dataset.

Reads everything in data/raw/ and writes data/bookmarks.json — a flat list of
records with a stable `id` so the link checker can be resumed and re-run
without re-fetching what it already knows.

Usage:
    python3 scripts/ingest.py
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "bookmarks.json"

# Netscape bookmark files nest folders in <DL> blocks; <H3> opens a folder and
# </DL> closes it, so a simple scan is enough to reconstruct the folder path.
FOLDER_OPEN = re.compile(r"<DT><H3[^>]*>(.*?)</H3>", re.IGNORECASE | re.DOTALL)
FOLDER_CLOSE = re.compile(r"</DL>", re.IGNORECASE)
LINK = re.compile(r"<DT><A\s+([^>]*)>(.*?)</A>", re.IGNORECASE | re.DOTALL)
ATTR = re.compile(r'(\w+)="([^"]*)"')

# Tracking parameters carry no meaning for a bookmark and would otherwise
# split one destination into several "distinct" URLs.
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_name", "utm_reader", "fbclid", "gclid", "mc_cid", "mc_eid",
    "ref_src", "ref_url", "_ga",
}


def canonical_url(url: str) -> str:
    """Normalize a URL enough to dedupe on, without changing where it points."""
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url

    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    # Drop a default port; keep any non-default one, it is load-bearing.
    if (scheme == "http" and netloc.endswith(":80")) or (
        scheme == "https" and netloc.endswith(":443")
    ):
        netloc = netloc.rsplit(":", 1)[0]

    query = "&".join(
        pair
        for pair in parts.query.split("&")
        if pair and pair.split("=", 1)[0].lower() not in TRACKING_PARAMS
    )
    # A bare fragment is a position within a page, not a separate page.
    return urlunsplit((scheme, netloc, parts.path, query, ""))


def make_id(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode("utf-8")).hexdigest()[:16]


def load_pinboard(path: Path) -> list[dict]:
    records = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        url = item.get("href", "").strip()
        if not url:
            continue
        records.append(
            {
                "url": url,
                "title": item.get("description", "").strip(),
                "note": item.get("extended", "").strip(),
                "saved_at": item.get("time"),
                "tags": [t for t in item.get("tags", "").split() if t],
                "folder": None,
                "unread": item.get("toread") == "yes",
                "source": "pinboard",
            }
        )
    return records


def load_netscape(path: Path) -> list[dict]:
    """Parse a Netscape bookmark file, tracking the folder each link sits in."""
    text = path.read_text(encoding="utf-8", errors="replace")
    records: list[dict] = []
    stack: list[str] = []

    # Walk folder-opens, folder-closes and links in document order so the
    # folder stack is always correct at the point a link is emitted.
    events = [(m.start(), "open", m) for m in FOLDER_OPEN.finditer(text)]
    events += [(m.start(), "close", m) for m in FOLDER_CLOSE.finditer(text)]
    events += [(m.start(), "link", m) for m in LINK.finditer(text)]
    events.sort(key=lambda e: e[0])

    for _, kind, match in events:
        if kind == "open":
            stack.append(html.unescape(match.group(1)).strip())
        elif kind == "close":
            if stack:
                stack.pop()
        else:
            attrs = dict(ATTR.findall(match.group(1)))
            url = html.unescape(attrs.get("HREF", "")).strip()
            if not url or url.startswith(("place:", "javascript:", "about:")):
                continue
            saved_at = None
            add_date = attrs.get("ADD_DATE", "")
            if add_date.isdigit() and int(add_date) > 0:
                saved_at = (
                    datetime.fromtimestamp(int(add_date), tz=timezone.utc)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
            records.append(
                {
                    "url": url,
                    "title": html.unescape(match.group(2)).strip(),
                    "note": "",
                    "saved_at": saved_at,
                    "tags": [],
                    "folder": "/".join(stack) if stack else None,
                    "unread": False,
                    "source": "browser",
                }
            )
    return records


def merge(batches: list[list[dict]]) -> list[dict]:
    """Fold records onto one entry per canonical URL, keeping the richer fields."""
    merged: dict[str, dict] = {}
    for batch in batches:
        for rec in batch:
            key = make_id(rec["url"])
            existing = merged.get(key)
            if existing is None:
                merged[key] = {
                    "id": key,
                    "url": rec["url"],
                    "canonical_url": canonical_url(rec["url"]),
                    "title": rec["title"],
                    "note": rec["note"],
                    "first_saved": rec["saved_at"],
                    "last_saved": rec["saved_at"],
                    "tags": list(rec["tags"]),
                    "folders": [rec["folder"]] if rec["folder"] else [],
                    "unread": rec["unread"],
                    "sources": [rec["source"]],
                }
                continue

            # Prefer the longest title — the Netscape export sometimes stores a
            # truncated one, and Pinboard sometimes stores just the bare domain.
            if len(rec["title"]) > len(existing["title"]):
                existing["title"] = rec["title"]
            if rec["note"] and not existing["note"]:
                existing["note"] = rec["note"]
            for date_field, pick in (("first_saved", min), ("last_saved", max)):
                if rec["saved_at"]:
                    current = existing[date_field]
                    existing[date_field] = (
                        pick(current, rec["saved_at"]) if current else rec["saved_at"]
                    )
            for tag in rec["tags"]:
                if tag not in existing["tags"]:
                    existing["tags"].append(tag)
            if rec["folder"] and rec["folder"] not in existing["folders"]:
                existing["folders"].append(rec["folder"])
            existing["unread"] = existing["unread"] or rec["unread"]
            if rec["source"] not in existing["sources"]:
                existing["sources"].append(rec["source"])

    return sorted(merged.values(), key=lambda r: (r["first_saved"] or "", r["url"]))


def main() -> int:
    batches, summary = [], []
    for path in sorted(RAW.glob("*")):
        if path.suffix == ".json":
            batch = load_pinboard(path)
        elif path.suffix in (".html", ".htm"):
            batch = load_netscape(path)
        else:
            continue
        batches.append(batch)
        summary.append(f"  {path.name}: {len(batch)} links")

    if not batches:
        print(f"No exports found in {RAW}", file=sys.stderr)
        return 1

    merged = merge(batches)
    total_in = sum(len(b) for b in batches)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("Parsed:")
    print("\n".join(summary))
    print(f"\n{total_in} links in -> {len(merged)} unique out "
          f"({total_in - len(merged)} duplicates folded)")
    print(f"Wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
