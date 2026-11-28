# Strategies and evaluation (Phase 5)

How v1, its variants and the benchmarks decide, and how their results are measured. The rules
are the brief's "Trading rules v1"; the engine is `docs/backtest.md`; the formulas are
`docs/formulas.md`. Settings: `configs/strategies/v1.yaml`, `configs/evaluation/phase5.yaml`,
`configs/events/fomc.yaml`.

**Decided 28 Nov 2026** marks a definition the brief didn't settle; Damian accepted each one as
recommended on 28 Nov 2026 ("Yes, all five", `docs/progress.md`). Each is a setting, so a
different choice later is a config change and a re-run.

## Running it

```bash
uv run optlab-data sync --from 2026-11-13 --to <yesterday>   # the recorded days
uv run python research/phase5_report.py                      # every run, research/phase5_report.md
uv run optlab-backtest run CONFIG                            # one strategy by config, as before
```

## Signals (`optlab.volatility.signals`)

Every snapshot minute, from data at or before it:

| Signal | Definition |
| --- | --- |
| index | `btc_usdc` at the minute |
| 30- and 7-day implied vol | ATM IV of the Phase 3 surface (same forwards, smiles and interpolation; a test checks the numbers are equal) |
| 30- and 7-day realised vol | `docs/formulas.md`: our 08:00 UTC index closes, Deribit's delivery price for days before recording |
| 20-day average | mean of the last 20 of the same daily closes (Damian, 27 Nov) |
| data flags | the global checks of `configs/data_quality.yaml`, computed at the minute |

They are computed once per exported day and cached under `data/signals/`; a cached day is used
only while the code version, the settings and the data of that day and every earlier day are
unchanged.

## Data-quality flags at the decision minute (`optlab.market_data.flags`)

The hourly checks run after the hour, so decisions use the same checks computed at the minute (a
test compares the two on a damaged made-up market). Damian's scope rule: an option's flag blocks
only spreads using it; a flag on the expiry's future (crossed or empty book, stale ticker, no
mark) blocks that expiry; global flags block every entry. Minutes the hourly checks mark to skip
get no decisions at all (the engine).

## v1 (`optlab.strategy.v1`)

Every minute, first the exits, then at most one new entry:

1. The risk monitors allow trading, and no global data flag is on.
2. Fewer than 2 spreads opened this UTC day.
3. Shock filter (decided 28 Nov 2026): every unflagged minute is compared with the latest
   unflagged minute at or before 24 hours earlier (at most 60 minutes older). The index moving
   more than 8% either way, or 30-day implied vol up more than 10 points, is a shock; entries
   pause for 24 hours after the last minute it held. A minute with nothing to compare with
   allows no entry.
4. Volatility filter: 30-day implied minus realised at least 3 points.
5. Trend: bull put above the 20-day average, bear call below, nothing if equal.
6. A side stopped out in the last 24 hours is paused.
7. Candidates (`optlab.strategy.spreads`): expiry 7 to 30 days; short |delta| 0.15 to 0.30; long
   leg the nearest listed strike 2% to 6% of the forward further out; both legs two-sided, books
   open, bid-ask at most 10% of mid, quotes under 2 minutes old, no data flag; credit after fees
   at least 20% of the width; size from the 2% rule counted as the risk gateway counts it
   (fees included); the top of the book at least that size. Decided 28 Nov 2026: not the same two strikes
   as a spread already open.
8. Ranking (`optlab.selector.fixed`): E[P&L] - lambda x ES(97.5%) - kappa x turnover on the
   sized spread (lambda 1, kappa 0, mu 0), delta closest to 0.20 breaking ties. Decided 28 Nov 2026: the
   outcomes are BTC at expiry lognormal around today's index, no drift, at 30-day realised vol,
   spread held to expiry with delivery fees; and a spread is traded only if its expected P&L is
   positive ("no trade" otherwise). The ES of a 7 to 30 day credit spread is nearly always its
   whole maximum loss, so a rule requiring the full score to be positive never trades.
9. The best candidate the risk limits allow is sent.

Thesis: "BTC stays above (below) K until expiry on ...; buy back at half the credit."

### Exits (`optlab.strategy.exits`)

On quotes that can fill (both sides needed, books open, not crossed, under 2 minutes old):

- take profit when the buy-back (short ask - long bid) is at most 50% of the credit;
- stop loss when the cost is at least 2 times the credit. Decided 28 Nov 2026 (`exit_protection:
  mark_stop`): judged on the spread's value at Deribit's mark, filled at bid/ask; and no exit is
  sent while it would cost more than the width, the most the spread can cost at expiry;
- time exit 24 hours before expiry;
- Decided 28 Nov 2026: if nobody bids for the long leg, the short is bought back alone and the long runs to
  expiry;
- once part of an exit has filled, the rest closes whatever the price does next.

### Thesis outcome (decided 28 Nov 2026, `optlab.evaluation.trades`)

Take profit: met. Stop: not met. Time exit: met if the index is still on the safe side of the
short strike at the exit. Settled: met if the short leg expired worthless.

## Variants and Set A (decided 28 Nov 2026)

| Run | What differs from v1 |
| --- | --- |
| no trade | never trades (also Set B's cash: paper USDC earns nothing) |
| hold to expiry | no take profit, stop or time exit (H2, H5) |
| take profit and stop | no time exit |
| volatility threshold | only the volatility filter: no trend or shock filter; the passing spread with delta nearest 0.20, either side |
| random valid | all v1 filters; any passing spread at random (10 seeds) |
| no volatility filter | H3 |
| both sides | H4: at each entry, one spread on each side |
| event skip | no entry in the 24 hours before a US rate decision (a variant beside v1) |

## Set B (decided 28 Nov 2026, `optlab.strategy.benchmarks`)

v1's limits off (`configs/risk/benchmark.yaml`), margin on; the same fills, fees and data checks.

| Run | Definition |
| --- | --- |
| BTC hold | buy the BTC_USDC perpetual worth the starting capital at the start; fees and funding paid |
| long straddle | ATM call and put of the latest expiry 7 to 30 days away, premium plus fees 2% of equity, held to expiry, then replaced |
| delta-hedged straddle | the same, with the perpetual offsetting delta the minute after entry and daily from 08:00 UTC |
| implied against realised | the hedged straddle, sold when implied is 3 points or more over realised, bought when 3 or more under, otherwise none |
| calendar | sell the ATM call of the nearest expiry 7 to 30 days away, buy the same strike on the first expiry 14 or more days later; net premium plus fees 2% of equity; close both 24 hours before the near expiry |

## Split and locked test (`optlab.evaluation.split`)

Full UTC days from 14 Nov (13 Nov is partial: it only warms the filters up), in time order 60%
train, 20% validation, 20% locked test. The locked test counts once the recording is at least
150 days (so the test is at least a month) and holds at least 20 closed v1 spreads; the earliest
is 13 April 2027. Walk-forward: three expanding folds inside train and validation. Each period
starts flat with 100,000 USDC.

## Measures

- Metrics: `docs/formulas.md` on daily equity (`optlab.evaluation.metrics`).
- Attribution (`optlab.evaluation.attribution`): equity change = options at mark + hedge at mark
  - slippage (cost against the mark) - fees + funding, exactly; the options' part by our
  Black-76 Greeks (delta, gamma, vega, theta, residual).
- Stress (`optlab.evaluation.stress`): full Black-76 revaluation at each entry minute and each
  00:00 UTC with positions: BTC -20/-10/+10/+20%, IV -20/+10/+30 points, spreads x2 and x5,
  and BTC -20% with IV +30.
- Costs: the same trades with fees and slippage at 0.5 to 3 times, and runs where the entry rules
  see the changed fees.

## What it does not do

- No tuning has been done. Settings tried on validation only are reported, not adopted.
- The ranking's outcome distribution understates BTC's tails (Phase 7 and 10 improve on it).
- One book (BTC_USDC); no combo orders; fills only at the top of the book.
