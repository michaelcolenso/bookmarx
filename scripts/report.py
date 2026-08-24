#!/usr/bin/env python3
"""Turn the link-check results into a health report.

Writes reports/link-rot.md (readable summary) and reports/link-rot.json
(the same numbers as data, for charts or a follow-up pass).

Usage:
    python3 scripts/report.py
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKMARKS = ROOT / "data" / "bookmarks.json"
LINKCHECK = ROOT / "data" / "linkcheck.jsonl"
WAYBACK = ROOT / "data" / "wayback.jsonl"
REPORT_MD = ROOT / "reports" / "link-rot.md"
REPORT_JSON = ROOT / "reports" / "link-rot.json"

# How each verdict rolls up in the headline numbers.
ROT = {"dead", "probably_dead", "dns_error", "conn_error", "tls_error", "localhost"}
DEGRADED = {"redirected", "server_error", "timeout", "protocol_error"}
OK = {"alive"}
# Nothing here is evidence either way: the sandbox refused, the proxy broke, or
# the host turned away an automated client. Counting these as rot would inflate
# the headline number with facts about the environment, not the archive.
UNKNOWN = {"blocked", "proxy_gated", "proxy_error", "unsupported_scheme"}

VERDICT_HELP = {
    "alive": "responded 2xx and looks like the real page",
    "redirected": "resolves, but now lands on a different host",
    "dead": "4xx/410 — the page is gone",
    "probably_dead": "200, but from a parking page or a host that answers anything",
    "dns_error": "the domain no longer resolves",
    "conn_error": "the host refused or dropped the connection",
    "tls_error": "certificate is expired or invalid",
    "server_error": "5xx — broken or overloaded",
    "timeout": "no response within 25 seconds",
    "protocol_error": "answered, but with malformed HTTP — alive, speaking badly",
    "localhost": "points at a local dev server; dead to anyone else",
    "blocked": "401/403/429 — likely alive but refusing an automated request",
    "proxy_gated": "not checkable from this sandbox; verdict unknown",
    "proxy_error": "the sandbox proxy failed; says nothing about the origin",
    "unsupported_scheme": "not an http(s) URL",
}


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def bucket(verdict: str) -> str:
    if verdict in ROT:
        return "rotted"
    if verdict in DEGRADED:
        return "degraded"
    if verdict in OK:
        return "alive"
    return "unknown"


def pct(n: int, total: int) -> str:
    return f"{(100 * n / total):.1f}%" if total else "—"


def main() -> int:
    bookmarks = {b["id"]: b for b in json.loads(BOOKMARKS.read_text(encoding="utf-8"))}
    results = load_jsonl(LINKCHECK)
    wayback = {w["id"]: w for w in load_jsonl(WAYBACK)}
    total = len(results)
    if not total:
        print("No results yet — run scripts/linkcheck.py.")
        return 1

    verdicts = Counter(r["verdict"] for r in results)
    buckets = Counter(bucket(r["verdict"]) for r in results)

    # Which years rot worst — the point of a 13-year archive.
    by_year: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        bm = bookmarks.get(r["id"])
        year = (bm or {}).get("first_saved") or ""
        by_year[year[:4] or "unknown"][bucket(r["verdict"])] += 1

    # Which hosts lost the most links.
    host_rot: Counter = Counter()
    host_total: Counter = Counter()
    for r in results:
        host_total[r["host"]] += 1
        if bucket(r["verdict"]) == "rotted":
            host_rot[r["host"]] += 1

    known = buckets["alive"] + buckets["degraded"] + buckets["rotted"]
    archived = sum(1 for w in wayback.values() if w.get("archived"))

    payload = {
        "checked": total,
        "buckets": dict(buckets),
        "verdicts": dict(verdicts),
        "known_total": known,
        "rot_rate_of_known": round(100 * buckets["rotted"] / known, 1) if known else None,
        "by_year": {y: dict(c) for y, c in sorted(by_year.items())},
        "worst_hosts": [
            {"host": h, "rotted": host_rot[h], "total": host_total[h]}
            for h, _ in host_rot.most_common(25)
        ],
        "wayback": {"looked_up": len(wayback), "recoverable": archived},
    }
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Link rot audit",
        "",
        f"**{total:,} unique bookmarks checked.**",
        "",
        "| Bucket | Count | Share |",
        "|---|---:|---:|",
        f"| Alive | {buckets['alive']:,} | {pct(buckets['alive'], total)} |",
        f"| Degraded (redirected / erroring) | {buckets['degraded']:,} | {pct(buckets['degraded'], total)} |",
        f"| Rotted | {buckets['rotted']:,} | {pct(buckets['rotted'], total)} |",
        f"| Unknown (blocked / unreachable from sandbox) | {buckets['unknown']:,} | {pct(buckets['unknown'], total)} |",
        "",
    ]
    if known:
        lines += [
            f"Excluding the {buckets['unknown']:,} links whose state could not be "
            f"established, **{pct(buckets['rotted'], known)} of the {known:,} "
            "conclusively-checked links are rotted**.",
            "",
        ]

    lines += ["## Verdict breakdown", "", "| Verdict | Count | Meaning |", "|---|---:|---|"]
    for verdict, count in verdicts.most_common():
        lines.append(f"| `{verdict}` | {count:,} | {VERDICT_HELP.get(verdict, '')} |")

    lines += ["", "## Rot by year saved", "",
              "| Year | Checked | Alive | Degraded | Rotted | Rot rate |", "|---|---:|---:|---:|---:|---:|"]
    for year, counts in sorted(by_year.items()):
        year_known = counts["alive"] + counts["degraded"] + counts["rotted"]
        checked = sum(counts.values())
        lines.append(
            f"| {year} | {checked:,} | {counts['alive']:,} | {counts['degraded']:,} | "
            f"{counts['rotted']:,} | {pct(counts['rotted'], year_known)} |"
        )

    lines += ["", "## Hosts that lost the most links", "",
              "| Host | Rotted | Saved | Rot rate |", "|---|---:|---:|---:|"]
    for host, rotted in host_rot.most_common(25):
        lines.append(f"| `{host}` | {rotted:,} | {host_total[host]:,} | "
                     f"{pct(rotted, host_total[host])} |")

    if wayback:
        lines += [
            "", "## Wayback Machine recovery", "",
            f"Looked up {len(wayback):,} rotted links; **{archived:,} "
            f"({pct(archived, len(wayback))}) have a snapshot** in the Internet Archive.",
            "", "Snapshot URLs are in `data/wayback.jsonl`.",
        ]

    lines += [
        "", "## Reproducing this", "",
        "```sh",
        "python3 scripts/ingest.py      # data/raw/* -> data/bookmarks.json",
        "python3 scripts/linkcheck.py   # -> data/linkcheck.jsonl (resumable)",
        "python3 scripts/wayback.py     # -> data/wayback.jsonl",
        "python3 scripts/report.py      # -> reports/",
        "```",
        "",
    ]

    REPORT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {REPORT_MD.relative_to(ROOT)} and {REPORT_JSON.relative_to(ROOT)}")
    print(f"  alive {buckets['alive']} / degraded {buckets['degraded']} / "
          f"rotted {buckets['rotted']} / unknown {buckets['unknown']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
