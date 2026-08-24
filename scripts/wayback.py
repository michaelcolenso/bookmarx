#!/usr/bin/env python3
"""Find Wayback Machine snapshots for the bookmarks that did not survive.

Reads data/linkcheck.jsonl, asks the Internet Archive availability API for a
snapshot of every rotted URL, and writes data/wayback.jsonl. Resumable in the
same way as the link checker.

Usage:
    python3 scripts/wayback.py [--limit N] [--concurrency N] [--verdicts a,b,c]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp
import certifi

ROOT = Path(__file__).resolve().parent.parent
LINKCHECK = ROOT / "data" / "linkcheck.jsonl"
RESULTS = ROOT / "data" / "wayback.jsonl"

# The /wayback/available endpoint is aggressively rate-limited per egress IP and
# starts refusing everything once a run of any size hits it. The CDX index
# answers the same question, tolerates far more volume, and lets the query ask
# directly for the most recent snapshot that returned a 200.
API = ("https://web.archive.org/cdx/search/cdx?url={}&output=json"
       "&limit=-1&filter=statuscode:200&fl=timestamp,original")
SNAPSHOT_URL = "https://web.archive.org/web/{timestamp}/{url}"
UA = "Mozilla/5.0 (compatible; bookmarx-wayback/1.0)"
TIMEOUT = aiohttp.ClientTimeout(total=40, connect=10)
MAX_RETRIES = 4
BACKOFF_BASE = 2.0
PACE_SECONDS = 0.3

# Verdicts worth looking up. "blocked" is excluded by default: those pages are
# most likely still live and merely refusing an automated request.
DEFAULT_VERDICTS = ("dead", "probably_dead", "dns_error", "conn_error",
                    "tls_error", "server_error", "timeout")


async def lookup(session: aiohttp.ClientSession, rec: dict) -> dict:
    out = {"id": rec["id"], "url": rec["url"], "verdict": rec["verdict"]}
    payload = None

    # The availability API sheds load with 429s under any real volume. Without
    # a backoff the run "completes" with almost every lookup an error, which
    # would read as "nothing is archived" — the opposite of the truth.
    for attempt in range(MAX_RETRIES):
        try:
            async with session.get(API.format(quote(rec["url"], safe="")),
                                   headers={"User-Agent": UA}) as resp:
                if resp.status == 200:
                    body = (await resp.text()).strip()
                    # CDX answers a URL it has never captured with an empty body.
                    payload = json.loads(body) if body else []
                    break
                if resp.status in (429, 500, 502, 503, 504):
                    retry_after = resp.headers.get("Retry-After")
                    delay = (float(retry_after) if retry_after and retry_after.isdigit()
                             else BACKOFF_BASE * (2 ** attempt))
                    await asyncio.sleep(min(delay, 60))
                    continue
                out.update(archived=False, error=f"api status {resp.status}")
                return out
        except Exception as exc:  # noqa: BLE001 - one bad lookup must not stop the run
            if attempt == MAX_RETRIES - 1:
                out.update(archived=False,
                           error=f"{type(exc).__name__}: {str(exc)[:150]}")
                return out
            await asyncio.sleep(BACKOFF_BASE * (2 ** attempt))

    if payload is None:
        out.update(archived=False, error="rate limited after retries")
        return out

    # CDX returns a header row followed by one row per snapshot; an empty list
    # (or a lone header) means nothing was ever captured.
    rows = payload[1:] if isinstance(payload, list) and payload else []
    if rows and len(rows[-1]) >= 2:
        timestamp, original = rows[-1][0], rows[-1][1]
        out.update(
            archived=True,
            wayback_url=SNAPSHOT_URL.format(timestamp=timestamp, url=original),
            snapshot_timestamp=timestamp,
        )
    else:
        out.update(archived=False)
    return out


async def run(records: list[dict], concurrency: int) -> None:
    sem = asyncio.Semaphore(concurrency)
    done, total = 0, len(records)
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    connector = aiohttp.TCPConnector(limit=concurrency, ssl=ssl_ctx)

    with RESULTS.open("a", encoding="utf-8") as fh:
        async with aiohttp.ClientSession(timeout=TIMEOUT, connector=connector,
                                         trust_env=True) as session:
            async def worker(rec: dict) -> None:
                nonlocal done
                async with sem:
                    result = await lookup(session, rec)
                    # The availability API is rate-limited; pace the workers.
                    await asyncio.sleep(PACE_SECONDS)
                fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                done += 1
                if done % 25 == 0 or done == total:
                    fh.flush()
                    print(f"  {done}/{total}", file=sys.stderr, flush=True)

            await asyncio.gather(*(worker(r) for r in records))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--verdicts", default=",".join(DEFAULT_VERDICTS))
    args = ap.parse_args()

    if not LINKCHECK.exists():
        print("Run scripts/linkcheck.py first.", file=sys.stderr)
        return 1

    wanted = {v.strip() for v in args.verdicts.split(",") if v.strip()}
    rotted = []
    with LINKCHECK.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("verdict") in wanted:
                rotted.append(rec)

    # Only a lookup that actually reached the API counts as done. A record that
    # errored out (rate limiting, a dropped connection) is retried on the next
    # run rather than being frozen in as "not archived".
    seen: set[str] = set()
    if RESULTS.exists():
        keep: list[str] = []
        with RESULTS.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("error"):
                    continue
                if "id" in rec:
                    seen.add(rec["id"])
                    keep.append(line)
        # Rewrite without the failed attempts so they do not pile up.
        RESULTS.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")

    pending = [r for r in rotted if r["id"] not in seen]
    if args.limit:
        pending = pending[: args.limit]

    print(f"{len(rotted)} rotted links, {len(seen)} already looked up, "
          f"{len(pending)} to go", file=sys.stderr)
    if not pending:
        return 0

    started = time.time()
    asyncio.run(run(pending, args.concurrency))
    print(f"Done in {time.time() - started:.0f}s -> {RESULTS.relative_to(ROOT)}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
