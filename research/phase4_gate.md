# Phase 4 gate: the backtest engine on a real recorded week

Run 27 Nov 2026 22:23 UTC at commit `e1cb065`. Week 2026-11-14 to 2026-11-20 (UTC), 7 exported days, dataset hash `ef0f89756c6d6193672b88dacc86cc5d212f00f2b235f00b2882f1d035695ec0`.

## 1. Determinism

`configs/backtests/exercise.yaml` (seed 20261114) twice: 9978 minutes, 31 groups, 91 trade fills, 6 settlements, 19 rejected tickets (134 s and 144 s).

- result hash, run 1: `95b0db2f63852d416be13542b952f5c631bf57b3b7578bce1b34cd835e7e2608`
- result hash, run 2: `95b0db2f63852d416be13542b952f5c631bf57b3b7578bce1b34cd835e7e2608`
- **PASS**

## 2. Leakage

A copy of the week with every quote, index and delivery price after 17 Nov 12:00 UTC multiplied by 1.05 and every 8th minute after it removed.

- up to the cut: 72 order legs, 64 fills, 5040 equity minutes, 0 risk events: **identical**
- whole run: result hash `1289de940c22efc2aeb8e90cd8511504c76265fa1c49988f59f244dbdf7bbe3b`, **different** (the later data mattered)
- **PASS**

## 3. Reconciliation

Checked by the engine at every one of the 9978 minutes (it stops on any difference), and again here from the equity rows: 0 minutes where the change in equity differs from option P&L + hedge P&L - fees + funding; journal balances (960 entries).

| Part (whole week, exercise run) | USDC |
| --- | --- |
| Option P&L | -1017.197700000000 |
| Hedge P&L | 588.873420000000 |
| Fees | 334.672809765 |
| Funding | 0.439782205784 |
| Change in equity | -762.557307559216 |

- **PASS**

## 4. Smoke trade (for checking by hand)

- Thesis: smoke trade: hold BTC_USDC-20NOV26-68000-C to expiry on 20 Nov 2026 08:00 UTC (strike 68000.0, nearest the forward).
- **Entry** Sat 14 Nov 00:00 UTC: buy 0.1 BTC of `BTC_USDC-20NOV26-68000-C` at the ask **1600.0** USDC (mark 1550.74, mid 1570.0); btc_usdc index **68238.49**.
- Premium = 1600.0 x 0.1 = **160.00** USDC.
- Trading fee = min(0.03% x 68238.49 x 0.1 = 2.0471547, 12.5% x 1600.0 x 0.1 = 20.00000) = **2.0471547** USDC (the index part applies).
- Cash after entry = 100,000 - 160.00 - 2.0471547 = **99837.9528453** USDC.

Mark each day at 00:00 UTC (and the last minute before expiry):

| Time | Option mark | Value of 0.1 BTC at mark | Equity | Equity at the bid |
| --- | --- | --- | --- | --- |
| Sat 14 Nov 00:00 UTC | 1550.74 | 155.074 | 99993.0268453 | 99991.9528453 |
| Sun 15 Nov 00:00 UTC | 455.1 | 45.51 | 99883.4628453 | 99881.9528453 |
| Mon 16 Nov 00:00 UTC | 437.07 | 43.707 | 99881.6598453 | 99879.9528453 |
| Tue 17 Nov 00:00 UTC | 215.69 | 21.569 | 99859.5218453 | 99858.4528453 |
| Wed 18 Nov 00:00 UTC | 111.89 | 11.189 | 99849.1418453 | 99847.9528453 |
| Thu 19 Nov 00:00 UTC | 22.94 | 2.294 | 99840.2468453 | 99839.9528453 |
| Fri 20 Nov 00:00 UTC | 0.01 | 0.001 | 99837.9538453 | 99837.9538453 |
| Fri 20 Nov 08:01 UTC | 0.0 | 0.00 | 99837.9528453 | 99837.9528453 |

- **Settlement** Fri 20 Nov 08:02 UTC: Deribit's delivery price (07:30-08:00 average of the index) **61675.43**.
- Intrinsic value = max(61675.43 - 68000.0, 0) = **0** a BTC; for 0.1 BTC: **0.0** USDC, booked in two steps: the call became a long position in the expiry's future at the strike, which settled at the delivery price.
- Delivery fee = min(0.015% x 61675.43 x 0.1 = 0.92513145, 12.5% x 0 x 0.1 = 0.0000) = **0** USDC (none: out of the money).
- **Final cash** = 100,000 - 160.00 - 2.0471547 + 0.0 - 0 = **99837.9528453** USDC; P&L **-162.0471547** USDC (option -160.00, fees 2.0471547).

Journal:

| # | Time | Kind | Postings (debit +, credit -) |
| --- | --- | --- | --- |
| 0 | Sat 14 Nov 00:00 UTC | capital | `cash:USDC` 100000, `capital` -100000 |
| 1 | Sat 14 Nov 00:00 UTC | open | `position:BTC_USDC-20NOV26-68000-C` 160.00, `cash:USDC` -160.00 |
| 2 | Sat 14 Nov 00:00 UTC | fee | `fees:trading` 2.0471547, `cash:USDC` -2.0471547 |
| 3 | Fri 20 Nov 08:02 UTC | expiry | `pnl:options` 160.00, `position:BTC_USDC-20NOV26-68000-C` -160.00 |

Overall: **PASS** (the smoke trade waits for Damian).
