# Link rot audit

**3,415 unique bookmarks checked.**

| Bucket | Count | Share |
|---|---:|---:|
| Alive | 1,428 | 41.8% |
| Degraded (redirected / erroring) | 467 | 13.7% |
| Rotted | 638 | 18.7% |
| Unknown (blocked / unreachable from sandbox) | 882 | 25.8% |

Excluding the 882 links whose state could not be established, **25.2% of the 2,533 conclusively-checked links are rotted**.

## Verdict breakdown

| Verdict | Count | Meaning |
|---|---:|---|
| `alive` | 1,428 | responded 2xx and looks like the real page |
| `blocked` | 452 | 401/403/429 — likely alive but refusing an automated request |
| `proxy_gated` | 369 | not checkable from this sandbox; verdict unknown |
| `dead` | 348 | 4xx/410 — the page is gone |
| `redirected` | 306 | resolves, but now lands on a different host |
| `dns_error` | 177 | the domain no longer resolves |
| `timeout` | 90 | no response within 25 seconds |
| `probably_dead` | 65 | 200, but from a parking page or a host that answers anything |
| `proxy_error` | 52 | the sandbox proxy failed; says nothing about the origin |
| `server_error` | 42 | 5xx — broken or overloaded |
| `tls_error` | 35 | certificate is expired or invalid |
| `protocol_error` | 29 | answered, but with malformed HTTP — alive, speaking badly |
| `unsupported_scheme` | 9 | not an http(s) URL |
| `conn_error` | 7 | the host refused or dropped the connection |
| `localhost` | 6 | points at a local dev server; dead to anyone else |

## Rot by year saved

| Year | Checked | Alive | Degraded | Rotted | Rot rate |
|---|---:|---:|---:|---:|---:|
| 2011 | 265 | 103 | 46 | 75 | 33.5% |
| 2012 | 425 | 140 | 54 | 139 | 41.7% |
| 2013 | 317 | 117 | 65 | 69 | 27.5% |
| 2014 | 252 | 102 | 37 | 59 | 29.8% |
| 2015 | 543 | 150 | 76 | 122 | 35.1% |
| 2016 | 417 | 146 | 66 | 64 | 23.2% |
| 2017 | 111 | 39 | 13 | 26 | 33.3% |
| 2018 | 120 | 57 | 17 | 12 | 14.0% |
| 2019 | 267 | 149 | 28 | 32 | 15.3% |
| 2020 | 290 | 152 | 30 | 15 | 7.6% |
| 2021 | 77 | 53 | 6 | 8 | 11.9% |
| 2022 | 102 | 75 | 8 | 4 | 4.6% |
| 2023 | 178 | 114 | 12 | 12 | 8.7% |
| 2024 | 51 | 31 | 9 | 1 | 2.4% |

## Hosts that lost the most links

| Host | Rotted | Saved | Rot rate |
|---|---:|---:|---:|
| `plus.google.com` | 32 | 32 | 100.0% |
| `vine.co` | 17 | 17 | 100.0% |
| `go.microsoft.com` | 16 | 17 | 94.1% |
| `image-store.slidesharecdn.com` | 10 | 10 | 100.0% |
| `lni.wa.gov` | 5 | 5 | 100.0% |
| `geekli.st` | 5 | 5 | 100.0% |
| `data.seattle.gov` | 4 | 4 | 100.0% |
| `teamcoco.com` | 4 | 4 | 100.0% |
| `angel.co` | 4 | 5 | 80.0% |
| `twitter.github.com` | 3 | 3 | 100.0% |
| `railsapps.github.com` | 3 | 3 | 100.0% |
| `comcast.com` | 3 | 3 | 100.0% |
| `google.com` | 3 | 27 | 11.1% |
| `michaelcolenso.com` | 3 | 3 | 100.0% |
| `devops.sys-con.com` | 3 | 3 | 100.0% |
| `sb-seattlesp` | 3 | 3 | 100.0% |
| `okfnlabs.org` | 3 | 3 | 100.0% |
| `macworld.com` | 2 | 3 | 66.7% |
| `vim.runpaint.org` | 2 | 2 | 100.0% |
| `mislav.uniqpath.com` | 2 | 2 | 100.0% |
| `nihilogic.dk` | 2 | 2 | 100.0% |
| `hip.hca.wa.gov` | 2 | 2 | 100.0% |
| `job.com` | 2 | 2 | 100.0% |
| `howtogeek.com` | 2 | 3 | 66.7% |
| `finder.healthcare.gov` | 2 | 2 | 100.0% |

## Wayback Machine recovery

Looked up 50 rotted links; **19 (38.0%) have a snapshot** in the Internet Archive.

Snapshot URLs are in `data/wayback.jsonl`.

## Reproducing this

```sh
python3 scripts/ingest.py      # data/raw/* -> data/bookmarks.json
python3 scripts/linkcheck.py   # -> data/linkcheck.jsonl (resumable)
python3 scripts/wayback.py     # -> data/wayback.jsonl
python3 scripts/report.py      # -> reports/
```
