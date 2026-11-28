# Phase 5 checks: determinism and leakage on real data

Run 28 Nov 2026 10:53 UTC at commit `87762ee` (with uncommitted changes). Days 2026-11-19 to 2026-11-21, dataset hash up to 2026-11-21 `bc8494e91f4842183d4cd454b1aa83d82b309ea0559e4c1ba91aade4f870afd0`; 32 runs (4219 minutes each).

1. **Determinism:** 32 of 32 runs gave the same result hash twice: **PASS**.
2. **Leakage** (data after 20 Nov 21:00 UTC changed): 10,261 signal minutes up to the cut **identical**, later ones changed; 32 of 32 runs identical up to the cut (65 orders, 65 fills, 65 positions, 83,680 equity, 0 risk_events, 24,456 holdings); 32 runs differ afterwards: **PASS**.

| Run | Result hash | Identical up to the cut | Differs after | Fills before the cut |
| --- | --- | --- | --- | --- |
| `p5-check-v1` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-no_trade` | `3fb62dcef471f14a` | yes | yes | 0 |
| `p5-check-hold_to_expiry` | `31e8f516bed82df6` | yes | yes | 2 |
| `p5-check-tp_stop` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-vol_threshold` | `aeaa60442850ba27` | yes | yes | 2 |
| `p5-check-random-s1` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s2` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s3` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s4` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s5` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s6` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s7` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s8` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s9` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-random-s10` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-no_vol_filter` | `01ba70a569448c26` | yes | yes | 4 |
| `p5-check-both_sides` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-event_skip` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-btc_hold` | `4f2dfde4c70e67a0` | yes | yes | 1 |
| `p5-check-long_straddle` | `afc98021b6a5229f` | yes | yes | 2 |
| `p5-check-hedged_straddle` | `7ab2dae7cefc8f88` | yes | yes | 7 |
| `p5-check-iv_vs_rv` | `e25a3825e2fc7fe2` | yes | yes | 3 |
| `p5-check-calendar` | `0a4184477608077a` | yes | yes | 2 |
| `p5-check-gate_rank_only` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-gate_score_positive` | `3fb62dcef471f14a` | yes | yes | 0 |
| `p5-check-both_legs_only` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-exits_liquid` | `5525e1251864d2c7` | yes | yes | 2 |
| `p5-check-exits_literal` | `b5e4b760e1506871` | yes | yes | 2 |
| `p5-check-duplicates_allowed` | `df4cf93ca89151c7` | yes | yes | 4 |
| `p5-check-v1_fees_0.5x` | `d2074df9d8bcac5d` | yes | yes | 2 |
| `p5-check-v1_fees_2x` | `3fb62dcef471f14a` | yes | yes | 0 |
| `p5-check-v1_fees_3x` | `3fb62dcef471f14a` | yes | yes | 0 |

Overall: **PASS**
