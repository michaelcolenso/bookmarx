# bookmarx

A 13-year personal bookmark archive, and the tooling to find out how much of it
still exists.

Two exports go in — a Pinboard JSON dump and a Netscape-format browser bookmarks
file — and come out merged, deduplicated, and checked for link rot, with
Wayback Machine snapshots located for whatever has died.

## The archive

| | |
|---|---|
| Pinboard export | 2,697 links, tagged, Feb 2011 – Nov 2023 |
| Browser export | 1,579 links in 113 folders, Mar 2012 – Oct 2024 |
| After merging | 3,415 unique URLs (861 duplicates folded together) |

Latest audit results: **[reports/link-rot.md](reports/link-rot.md)**.

## Layout

```
data/raw/         the original exports, unmodified
data/bookmarks.json    merged + deduplicated (generated)
data/linkcheck.jsonl   one verdict per URL (generated, resumable)
data/wayback.jsonl     snapshot URLs for rotted links (generated, resumable)
reports/          the human-readable audit
scripts/          the four steps below
```

## Running it

No dependencies beyond `aiohttp` and `certifi`:

```sh
pip install aiohttp certifi

python3 scripts/ingest.py      # data/raw/* -> data/bookmarks.json
python3 scripts/linkcheck.py   # -> data/linkcheck.jsonl
python3 scripts/wayback.py     # -> data/wayback.jsonl
python3 scripts/report.py      # -> reports/
```

`linkcheck.py` and `wayback.py` append their results per-URL and skip anything
already recorded, so an interrupted run picks up where it stopped. Pass
`--recheck` to start over, `--limit N` to try a small batch first.

## How a link is judged

`HEAD` first, falling back to a ranged `GET` when a server mishandles it, so a
bad `HEAD` never gets reported as a dead link. Redirects are followed and the
final host compared against the original.

| Verdict | Meaning |
|---|---|
| `alive` | 2xx, and the response looks like the real page |
| `redirected` | resolves, but now lands on a different host |
| `dead` | 4xx/410 — the page is gone |
| `probably_dead` | 200 from a parking page, or from a host that answers 200 for any path |
| `dns_error` | the domain no longer resolves |
| `conn_error` / `tls_error` | refused, dropped, or an invalid certificate |
| `server_error` / `timeout` | 5xx, or no response within 25s |
| `blocked` | 401/403/429 — likely alive but refusing an automated request |
| `proxy_gated` | not checkable from this sandbox; counted as unknown, never as dead |

Alongside them, `proxy_error` (the sandbox's own proxy failed) and
`protocol_error` (the server answered, but with malformed HTTP) exist for the
same reason: none of these are evidence that a page is gone. A 403 from a bot
wall and a 404 from a deleted page look similar to a crawler and mean opposite
things, so the report separates what it established from what it could not
reach, and computes the rot rate only over the former.

`probably_dead` exists because some hosts return 200 for every possible path —
a bookmark to a specific Vine video and a bookmark to nonsense on the same
domain both "succeed." Those are flagged rather than trusted.

## Known gaps

The link check is complete; the Wayback pass is not.

`archive.org` rate-limits per egress IP, and the shared address this was run
from is exhausted against both the availability API and the CDX index — only 26
of 852 rotted links got a real answer before the rest started erroring. Of
those 26, 21 had a snapshot. That is too small a sample to quote as a recovery
rate, and `reports/link-rot.md` omits the section rather than publishing it.
Re-running `wayback.py` from a residential connection should complete it; the
script resumes from what is already recorded and retries only the failures.
