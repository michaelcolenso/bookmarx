#!/usr/bin/env python3
"""Check every bookmark for link rot and write the verdicts to data/linkcheck.jsonl.

Resumable: results are appended per-URL, and a re-run skips anything already
recorded. Delete the file (or pass --recheck) to start over.

Usage:
    python3 scripts/linkcheck.py [--limit N] [--concurrency N] [--recheck]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
import certifi

ROOT = Path(__file__).resolve().parent.parent
BOOKMARKS = ROOT / "data" / "bookmarks.json"
RESULTS = ROOT / "data" / "linkcheck.jsonl"

UA = "Mozilla/5.0 (compatible; bookmarx-linkcheck/1.0; +link rot audit)"
TIMEOUT = aiohttp.ClientTimeout(total=25, connect=10, sock_read=15)

# This container reaches the network through an agent proxy that intercepts
# some hosts and answers with its own JSON instead of relaying. Those replies
# say nothing about whether the real page is alive, so they get their own
# verdict rather than being counted as dead.
PROXY_GATED_HOSTS = {"github.com", "gist.github.com", "raw.githubusercontent.com"}
PROXY_FINGERPRINTS = (
    "docs.anthropic.com/en/docs/claude-code",
    "Request path could not be canonicalized",
    "is not enabled for this session",
)

# Hosts that answer 200 for absolutely any path. A 200 from these proves the
# service is up, not that the bookmarked page survived.
SOFT_404_HOSTS = {
    "vine.co", "plus.google.com", "myfav.es", "hypem.com", "go.microsoft.com",
}

# Phrases that mark a 200 response as a parking page or a "this is gone" notice.
GONE_MARKERS = (
    "domain is for sale", "buy this domain", "domain for sale",
    "this domain may be for sale", "page not found", "404 not found",
    "no longer available", "has been discontinued", "account suspended",
    "site can’t be reached", "expired domain",
)


def classify(status: int) -> str:
    if status in (401, 403, 429):
        return "blocked"
    if status == 404 or status == 410:
        return "dead"
    if 200 <= status < 300:
        return "alive"
    if 300 <= status < 400:
        return "alive"
    if 400 <= status < 500:
        return "dead"
    return "server_error"


async def check_one(session: aiohttp.ClientSession, rec: dict) -> dict:
    url = rec["url"]
    host = urlsplit(url).netloc.lower().removeprefix("www.")
    out = {
        "id": rec["id"],
        "url": url,
        "host": host,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    if host in PROXY_GATED_HOSTS:
        out.update(verdict="proxy_gated", status=None,
                   detail="host intercepted by the sandbox proxy; not checked")
        return out

    if not url.lower().startswith(("http://", "https://")):
        out.update(verdict="unsupported_scheme", status=None,
                   detail=urlsplit(url).scheme or "(none)")
        return out

    try:
        # HEAD is cheap, but plenty of servers mishandle it — fall back to a
        # ranged GET so a bad HEAD never gets reported as a dead link.
        resp = await session.head(url, allow_redirects=True, headers={"User-Agent": UA})
        body = b""
        if resp.status in (400, 403, 404, 405, 406, 409, 501) or resp.status >= 500:
            resp.release()
            resp = await session.get(
                url, allow_redirects=True,
                headers={"User-Agent": UA, "Range": "bytes=0-40000"},
            )
            body = await resp.content.read(40000)

        final_url = str(resp.url)
        final_host = urlsplit(final_url).netloc.lower().removeprefix("www.")
        text = body.decode("utf-8", "replace").lower() if body else ""
        resp.release()

        out.update(
            status=resp.status,
            final_url=final_url if final_url != url else None,
            redirected_offsite=final_host != host,
            verdict=classify(resp.status),
        )

        if any(fp.lower() in text for fp in PROXY_FINGERPRINTS):
            out.update(verdict="proxy_gated",
                       detail="sandbox proxy answered instead of the origin")
        elif out["verdict"] == "alive":
            if host in SOFT_404_HOSTS:
                out.update(verdict="probably_dead",
                           detail=f"{host} answers 200 for any path; page itself unverifiable")
            elif any(marker in text for marker in GONE_MARKERS):
                out.update(verdict="probably_dead", detail="parking or 'gone' page")
            elif out["redirected_offsite"]:
                out.update(verdict="redirected",
                           detail=f"now lands on {final_host}")
        return out

    except asyncio.TimeoutError:
        out.update(verdict="timeout", status=None, detail="no response in 25s")
    except aiohttp.ClientSSLError as exc:
        out.update(verdict="tls_error", status=None, detail=str(exc)[:200])
    except aiohttp.ClientConnectorDNSError as exc:
        out.update(verdict="dns_error", status=None, detail=str(exc)[:200])
    except aiohttp.ClientHttpProxyError as exc:
        # The sandbox proxy itself failed. This says nothing about the origin,
        # so it must never be scored as a dead link.
        out.update(verdict="proxy_error", status=None,
                   detail=f"sandbox proxy returned {exc.status}")
    except aiohttp.ClientResponseError as exc:
        # aiohttp's own parser rejected the reply — an oversized header, a
        # missing status line, a gzip body where the status line belongs. The
        # server answered, so the page is not gone; it just speaks HTTP badly.
        out.update(verdict="protocol_error", status=None,
                   detail=f"malformed HTTP response: {str(exc)[:160]}")
    except aiohttp.ClientError as exc:
        kind = type(exc).__name__
        detail = str(exc)[:200]
        low = detail.lower()
        if ("name or service not known" in low
                or "nodename nor servname" in low
                or "temporary failure in name resolution" in low):
            verdict = "dns_error"
        elif "connect to host localhost" in low or "connect to host 127.0.0.1" in low:
            # A bookmark to someone's own dev server. Dead to everyone, but for
            # a reason that has nothing to do with the public web rotting.
            verdict = "localhost"
        else:
            verdict = "conn_error"
        out.update(verdict=verdict, status=None, detail=f"{kind}: {detail}")
    except Exception as exc:  # noqa: BLE001 - a checker must never abort the run
        out.update(verdict="conn_error", status=None,
                   detail=f"{type(exc).__name__}: {str(exc)[:200]}")
    return out


async def run(records: list[dict], concurrency: int) -> None:
    sem = asyncio.Semaphore(concurrency)
    done = 0
    total = len(records)
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    connector = aiohttp.TCPConnector(limit=concurrency, ssl=ssl_ctx, force_close=True)

    with RESULTS.open("a", encoding="utf-8") as fh:
        async with aiohttp.ClientSession(timeout=TIMEOUT, connector=connector,
                                         trust_env=True) as session:
            async def worker(rec: dict) -> None:
                nonlocal done
                async with sem:
                    result = await check_one(session, rec)
                fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                done += 1
                if done % 50 == 0 or done == total:
                    fh.flush()
                    print(f"  {done}/{total}", file=sys.stderr, flush=True)

            await asyncio.gather(*(worker(r) for r in records))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="check only the first N unchecked links")
    ap.add_argument("--concurrency", type=int, default=24)
    ap.add_argument("--recheck", action="store_true", help="discard prior results")
    args = ap.parse_args()

    if not BOOKMARKS.exists():
        print("Run scripts/ingest.py first.", file=sys.stderr)
        return 1

    records = json.loads(BOOKMARKS.read_text(encoding="utf-8"))

    if args.recheck and RESULTS.exists():
        RESULTS.unlink()

    seen: set[str] = set()
    if RESULTS.exists():
        with RESULTS.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        seen.add(json.loads(line)["id"])
                    except (json.JSONDecodeError, KeyError):
                        continue

    pending = [r for r in records if r["id"] not in seen]
    if args.limit:
        pending = pending[: args.limit]

    print(f"{len(records)} bookmarks, {len(seen)} already checked, "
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
