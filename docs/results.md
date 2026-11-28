# Results

Paper-trading research, not investment advice. Updated 28 Nov 2026 (Phase 5, first run).
Numbers: `research/phase5_report.md`. Rules and definitions: `docs/strategies.md`.

## The answer so far: not enough data yet

The locked test needs at least 150 recorded days and 20 closed v1 spreads inside the last 20% of
them (Damian, 27 Nov). There are 14 full days (14 to 27 Nov); the locked test is 25 to 27 Nov
and v1 closed nothing in it. The earliest the test can count is **13 April 2027**; at the rate
so far (3 closed spreads in 14 days) 20 closed spreads inside it would take until about
**27 February 2028**. That rate comes from one fortnight and will move.

Nothing below is a result. No rule, benchmark or setting was tuned or changed because of it.

## The period

One regime: a fall, then a calm.

| | 14 to 27 Nov 2026 |
| --- | --- |
| `btc_usdc` index | 68,238 at the start, low 55,309 (21 Nov 06:17), 59,862 at the end |
| Against the 20-day average | below it in every minute, so v1 could only sell bear call spreads |
| 30-day ATM implied vol | daily medians 40% to 54%; minutes up to 64% on 21 Nov, and 67% on 20 Nov from absurd quotes |
| 30-day realised vol | 41% rising to 55% |
| Implied at least 3 points over realised | 2,186 minutes, nearly all on 14, 15, 20, 21 and 22 Nov |

## All 14 days, after costs (not a result)

| Strategy | P&L USDC | Spreads opened / closed | Thesis met | Largest drawdown |
| --- | --- | --- | --- | --- |
| **v1** | **-469.96** | 3 / 3 | 2 of 3 | 0.84% |
| No trade (cash) | 0.00 | 0 | | 0.00% |
| v1 entries, held to expiry | +1,047.31 | 3 / 2 | 2 of 2 | 0.47% |
| v1 entries, take profit and stop only | -469.96 | 3 / 3 | 2 of 3 | 0.84% |
| Volatility filter only | -1,170.72 | 4 / 4 | 2 of 4 | 1.54% |
| Random valid spread (10 seeds, all the same) | -469.96 | 3 / 3 | 2 of 3 | 0.84% |
| Without the volatility filter | -286.53 | 4 / 4 | 3 of 4 | 0.67% |
| Selling both sides | -469.96 | 3 / 3 | 2 of 3 | 0.84% |
| Skipping the 24 h before FOMC (no meeting in the period) | -469.96 | 3 / 3 | 2 of 3 | 0.84% |
| BTC held in the perpetual | -12,367.28 | | | 13.91% |
| Long straddle | +1,104.28 | | | 1.41% |
| Long straddle, delta-hedged | +431.22 | | | 0.35% |
| Implied against realised | -64.04 | | | 0.53% |
| Call calendar | -1,283.53 | | | 1.28% |

The held-to-expiry run's third spread was still open at the end and is counted at mark.

### v1's three spreads (all bear calls)

| Opened | Strikes | Credit a BTC | Exit | P&L USDC |
| --- | --- | --- | --- | --- |
| 14 Nov 20:40 | 69,000 / 71,000, 27 Nov | 440 | take profit, 16 Nov | +173.39 |
| 14 Nov 21:06 | 68,000 / 70,000, 27 Nov | 475 | take profit, 17 Nov | +202.41 |
| 20 Nov 18:42 | 62,000 / 64,000, 4 Dec | 450 | stop loss, 23 Nov (BTC back to 62,265) | -845.76 |

Where the -469.96 came from: the options gained **+28.85 at mark**; fees took 279.51 and trading
away from the mark 219.30. At mark the three trades together earned almost nothing; costs made
the loss. Two of three theses held, and the one that failed lost more than the two winners made:
the reason both measures are reported.

## The hypotheses

| # | Hypothesis | What the data shows |
| --- | --- | --- |
| H1 | 30-day implied vol is above the realised vol that follows | **No observation yet**: it needs 30 days after each reading; the first is complete on 14 Dec. Context only, not H1: 7-day implied was *below* the next 7 days' realised on all 7 readings (14 to 20 Nov), by 19 points on average. Option sellers were underpaid in the week of the fall. |
| H2 | v1 earns positive P&L after fees and bid-ask | **Not testable** (no closed trade in the locked test). Over all 14 days v1 did not beat no-trade after costs: -469.96 against 0. Holding the same entries to expiry made +1,047.31. Three trades. |
| H3 | The volatility filter adds value | **Not testable.** Without it v1 made one more trade and lost less (-286.53). One trade of difference. |
| H4 | The trend filter cuts losses | **Not testable.** BTC was below its average throughout, and no bull put passed the entry rules in any minute the volatility filter passed, so selling both sides gave the same trades. |
| H5 | The 50% take profit and 2x stop beat holding to expiry, risk-adjusted | **Not testable**, and so far the opposite: holding made +1,047.31 (Sortino 15.0, ES 95 0.28%) against -469.96 (Sortino -4.9, ES 95 0.37%). The stop realised a loss on a spread that was still open when the held run ended. The time exit never came into play. Three trades. |
| H6 | Tail losses stay inside the risk budget under stress | **Inside it on the 9 minutes stressed**: v1's worst was BTC +20%, -3,701 USDC (-3.70% of equity), with two spreads open; IV +30 points -502; spreads 5x wider -283. For bear calls the danger is a rally; BTC -20% was a gain. A credit spread cannot lose more than its maximum (2% each, 10% in all), so this holds by construction and says more about sizing than about the edge. Portfolio delta is checked when a spread opens (the Phase 4 gateway; v1 makes no adjustments): with spreads open it drifted to at most 21.8% of equity, above the 20% entry limit. |

## Costs

On the same three trades, fees and slippage both halved lose 220.56; both tripled lose
1,467.59. With fees doubled and the rules re-run, v1 never trades: no spread's credit after fees
reaches 20% of its width. Trading costs (498.81) were seventeen times the options' P&L at mark.

## How rarely v1 could trade

- The volatility filter stopped 74.7% of minutes and the shock filter 20.1%.
- When a spread passed every rule, it was the only one: the ranking never had two to choose
  between, so neither the ranking nor random selection has been tested.
- The minimum credit was the usual failing check. The empty book on the 4 Dec future blocked
  that expiry in many minutes (the data-flag rule).

## What did not work, and what to distrust

- **Too little data**: one regime, 14 days, three trades.
- **Quotes that could not fill**: Deribit showed books as locked or halted at times (for
  example 20 Nov 09:00 to 09:05) while still showing prices; the fill simulator now refuses
  them. The rough paper service's only trade (20 Nov 09:00) filled in such a minute.
- **Absurd quotes**: on 20 Nov at 21:34, just after a lock, the 62,000 call was offered at 2,420
  against a mark of 941. A stop acting on bid/ask would have paid 2,060 a BTC to close a spread
  that can cost at most 2,000 (run `exits_literal`: -1,691.13 against v1's -469.96).
- **Implied vol jumps** on wide books (that minute 30-day IV read 66.7%; some 08:00 expiry
  minutes jump 6 to 8 points) and feeds the volatility and shock filters (`docs/later.md`).
- **The ranking's model** (lognormal at realised vol) understates BTC's tails.
- **Settings tried on validation only** (minimum credit 15% and 25%, ranking weight 0 and 2):
  v1 had no trade in the 3 validation days with any of them, so nothing was learned.

## Next run

Monthly, from the synced recording: `uv run python research/phase5_report.py`. The first complete
H1 observation is on 14 December; the earliest date the locked test can count is 13 April 2027.
