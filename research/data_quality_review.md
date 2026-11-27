# Data-quality thresholds: re-check on every recorded day (Phase 5)

Generated 2026-11-27 23:13 UTC by `research/data_quality_review.py` in 34 s. Days: 2026-11-13 to 2026-11-26 (14 exported UTC days, 19,064 snapshot minutes, 30,550,415 option rows). Thresholds from `configs/data_quality.yaml` (confirmed 15 Nov 2026 on the first 30 hours).

## What the hourly checks recorded

| Check | Findings | Minutes | Of which skip minutes |
| --- | --- | --- | --- |
| crossed_book | 203 | 1,945 | 0 |
| empty_book | 19,422 | 109,993 | 0 |
| missing_snapshot | 5 | 103 | 103 |
| partial_snapshot | 5 | 5 | 5 |
| server_reboot | 2 | 2 | 2 |
| stale_index | 18 | 258 | 258 |
| stale_quote | 5,893 | 42,953 | 0 |

## partial_snapshot (skip below 98% of listed options)

| Share of listed options with a row | Value |
| --- | --- |
| minimum | 74.1% |
| 0.1th percentile | 100.00% |
| 1st percentile | 100.00% |
| median | 100.00% |
| minutes under 99% | 5 |
| minutes under 98% | 5 |
| minutes under 95% | 5 |
| minutes under 90% | 5 |

## stale_quote (flag: Deribit's ticker older than 120 s; v1 liquidity rule: under 2 minutes)

| Quote age (s) | All options | v1-relevant legs (BTC_USDC, 7-30 days, abs delta 0.03-0.35) |
| --- | --- | --- |
| rows | 30,550,415 | 385,257 |
| median | 1.3 | 2.1 |
| 90th percentile | 3.1 | 4.8 |
| 99th percentile | 6.0 | 6.6 |
| 99.9th percentile | 205.9 | 126.3 |
| share over 60 s | 0.198% | 0.149% |
| share over 120 s | 0.141% | 0.104% |
| share over 300 s | 0.079% | 0.056% |

## iv_outlier (mark IV outside [0.05, 5.0], or a one-minute move over 0.1 with at least 2 days to expiry)

| Mark IV (decimal) | Value |
| --- | --- |
| minimum | 0.179 |
| 0.1th percentile | 0.290 |
| median | 0.538 |
| 99.9th percentile | 1.686 |
| maximum | 1.942 |
| rows outside [0.05, 5.0] | 0 |

| One-minute change in mark IV (abs) | Value |
| --- | --- |
| pairs measured | 25,450,792 |
| median | 0.0001 |
| 99th percentile | 0.0039 |
| 99.99th percentile | 0.0272 |
| maximum | 0.0800 |
| moves over 0.02 | 7,003 |
| moves over 0.05 | 30 |
| moves over 0.1 | 0 |
| options with a move over 0.1 | 0 (most: ) |

## stale_index (skip: missing, older than 60 s, or unchanged for 5 minutes)

| Index | Ticks | Median age (s) | 99.9th pct age (s) | Max age (s) | Minutes missing | Longest unchanged run (minutes) | Minutes in runs of 5+ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| btc_usd | 19,061 | 0.5 | 112.2 | 451.7 | 3 | 3 | 0 |
| btc_usdc | 19,061 | 0.5 | 112.2 | 451.7 | 3 | 3 | 0 |
