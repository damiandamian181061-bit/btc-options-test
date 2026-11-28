# Phase 5 report: v1 against the benchmarks

Generated 28 Nov 2026 01:30 UTC by `research/phase5_report.py` at commit `cb34664`. Dataset hash `2f75deb512f65e5506894dae9dac5de7d4ea2fcbceb3b12840c48825f6bb6280`. Rules: `configs/strategies/v1.yaml`; experiments: `configs/evaluation/phase5.yaml`; FOMC dates: `configs/events/fomc.yaml`.

## NOT ENOUGH DATA YET

The locked test needs at least 150 recorded days (20% of them, a month) and 20 closed v1 spreads inside it. Now: 14 full days, 3 in the locked test, 0 closed v1 spreads there. Earliest possible: **13 Apr 2027**; at the rate so far (3 closed in 14 days) the trade count would be reached about **27 Feb 2028**.

**Nothing below is a result.** The tables show that the code runs, on the days there are. No rule, benchmark or setting may be judged or tuned from them.

## The split

Full recorded UTC days in time order, 60 / 20 / 20. Warm-up only: 13 Nov 2026.

| Period | Days | From | To |
| --- | --- | --- | --- |
| all | 14 | 14 Nov 2026 | 27 Nov 2026 |
| train | 8 | 14 Nov 2026 | 21 Nov 2026 |
| validation | 3 | 22 Nov 2026 | 24 Nov 2026 |
| test | 3 | 25 Nov 2026 | 27 Nov 2026 |
| fold1 | 2 | 19 Nov 2026 | 20 Nov 2026 |
| fold2 | 2 | 21 Nov 2026 | 22 Nov 2026 |
| fold3 | 2 | 23 Nov 2026 | 24 Nov 2026 |

Each period starts flat with 100,000 USDC; positions still open at its end are valued at mark. P&L is after fees, at executable bid/ask. Returns and risk figures are on daily equity cut at 00:00 UTC (docs/formulas.md): with this few days they say very little.

## Locked test (3 days)

| Set | Strategy | P&L USDC | Return | Sharpe | Sortino | Calmar | Max DD | ES 95 | Worst day | Spreads opened / closed (other: trades) | Thesis met | Fees | Slippage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | v1 rules | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | No trade (also Set B cash) | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, held to expiry | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, take profit and stop only | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | Volatility filter only: sell the 0.20 delta, either side | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 rules, random valid spread (median of 10 seeds) | +0.00 (+0 to +0) | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| H3 | v1 without the volatility filter | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| H4 | v1 selling both sides every time | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| events | v1 skipping the 24 h before FOMC | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| B | BTC held in the perpetual | +190.45 | 0.19% | 1.21 | 2.13 | 24.95 | 1.04% | 1.04% | 1.04% | 2 | - | 34.99 | 1.28 |
| B | Long straddle | -444.62 | -0.44% | -35.67 | -17.50 | -94.13 | 0.44% | 0.20% | 0.20% | 1 | - | 17.92 | 17.11 |
| B | Long straddle, delta-hedged | -239.80 | -0.24% | -14.16 | -12.84 | -105.63 | 0.24% | 0.20% | 0.20% | 5 | - | 22.10 | 17.25 |
| B | Implied against realised (hedged straddle) | -239.80 | -0.24% | -14.16 | -12.84 | -105.63 | 0.24% | 0.20% | 0.20% | 5 | - | 22.10 | 17.25 |
| B | Call calendar | +143.68 | 0.14% | 7.77 | 53.98 | 747.83 | 0.03% | 0.03% | 0.03% | 1 | - | 45.84 | 31.00 |

### Risk

| Strategy | Days | CAGR | Volatility | VaR 95 | ES 95 | VaR 99 | ES 99 | Worst drawdown (every minute) | Largest open max loss | Largest delta | Largest margin | Rejected tickets |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 rules | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| No trade (also Set B cash) | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 entries, held to expiry | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 entries, take profit and stop only | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| Volatility filter only: sell the 0.20 delta, either side | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 rules, random valid spread | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 without the volatility filter | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 selling both sides every time | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 skipping the 24 h before FOMC | 3 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| BTC held in the perpetual | 3 | 26.05% | 20.24% | 1.04% | 1.04% | 1.04% | 1.04% | 5.23% | 0.00% | 100.2% | 2.0% | 0 |
| Long straddle | 3 | -41.85% | 1.52% | 0.20% | 0.20% | 0.20% | 0.20% | 0.81% | 2.00% | 12.4% | 0.0% | 0 |
| Long straddle, delta-hedged | 3 | -25.33% | 2.06% | 0.20% | 0.20% | 0.20% | 0.20% | 0.70% | 1.99% | 13.2% | 0.2% | 0 |
| Implied against realised (hedged straddle) | 3 | -25.33% | 2.06% | 0.20% | 0.20% | 0.20% | 0.20% | 0.70% | 1.99% | 13.2% | 0.2% | 0 |
| Call calendar | 3 | 19.09% | 2.25% | 0.03% | 0.03% | 0.03% | 0.03% | 0.85% | 2.03% | 7.0% | 15.7% | 0 |

### P&L attribution (USDC)

| Strategy | P&L | Options at mark | Hedge | Slippage | Fees | Funding | of options: delta | gamma | vega | theta | residual |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BTC held in the perpetual | +190.45 | +0.00 | +243.23 | -1.28 | -34.99 | -16.51 | +0.00 | +0.00 | +0.00 | +0.00 | +0.00 |
| Long straddle | -444.62 | -409.60 | +0.00 | -17.11 | -17.92 | +0.00 | -555.31 | +557.18 | -78.67 | -335.71 | +2.91 |
| Long straddle, delta-hedged | -239.80 | -409.60 | +209.12 | -17.25 | -22.10 | +0.02 | -555.31 | +557.18 | -78.67 | -335.71 | +2.91 |
| Implied against realised (hedged straddle) | -239.80 | -409.60 | +209.12 | -17.25 | -22.10 | +0.02 | -555.31 | +557.18 | -78.67 | -335.71 | +2.91 |
| Call calendar | +143.68 | +220.52 | +0.00 | -31.00 | -45.84 | +0.00 | +385.33 | -387.83 | +20.14 | +211.16 | -8.27 |

### Stress tests (worst minute stressed: USDC and share of equity)

| Strategy | BTC -20% | BTC -10% | BTC +10% | BTC +20% | IV -20 points | IV +10 points | IV +30 points | spreads x2 | spreads x5 | BTC -20% and IV +30 points | Minutes stressed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BTC held in the perpetual | -20,253 (-20.00%) | -10,126 (-10.00%) | +6,779 (6.78%) | +13,558 (13.56%) | +0 (0.00%) | +0 (0.00%) | +0 (0.00%) | -0 (0.00%) | -0 (0.00%) | -20,253 (-20.00%) | 4 |
| Long straddle | +3,912 (3.91%) | +1,123 (1.12%) | +1,276 (1.28%) | +3,964 (3.97%) | -763 (-0.76%) | +338 (0.34%) | +1,016 (1.02%) | -16 (-0.02%) | -65 (-0.07%) | +4,022 (4.02%) | 3 |
| Long straddle, delta-hedged | +3,496 (3.50%) | +915 (0.92%) | +987 (0.99%) | +3,586 (3.59%) | -763 (-0.76%) | +316 (0.32%) | +962 (0.96%) | -136 (-0.14%) | -545 (-0.54%) | +3,606 (3.61%) | 7 |
| Implied against realised (hedged straddle) | +3,496 (3.50%) | +915 (0.92%) | +987 (0.99%) | +3,586 (3.59%) | -763 (-0.76%) | +316 (0.32%) | +962 (0.96%) | -136 (-0.14%) | -545 (-0.54%) | +3,606 (3.61%) | 7 |
| Call calendar | -1,892 (-1.89%) | -874 (-0.87%) | -720 (-0.72%) | -1,505 (-1.50%) | -844 (-0.84%) | +392 (0.39%) | +1,173 (1.17%) | -48 (-0.05%) | -192 (-0.19%) | -860 (-0.86%) | 3 |

## All full days (14 days)

| Set | Strategy | P&L USDC | Return | Sharpe | Sortino | Calmar | Max DD | ES 95 | Worst day | Spreads opened / closed (other: trades) | Thesis met | Fees | Slippage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | v1 rules | -469.96 | -0.47% | -4.26 | -4.93 | -13.72 | 0.84% | 0.37% | 0.37% | 3 / 3 | 2/3 | 279.51 | 219.30 |
| A | No trade (also Set B cash) | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, held to expiry | +1,047.31 | 1.05% | 7.64 | 15.03 | 66.18 | 0.47% | 0.28% | 0.28% | 3 / 2 | 2/2 | 139.67 | 19.11 |
| A | v1 entries, take profit and stop only | -469.96 | -0.47% | -4.26 | -4.93 | -13.72 | 0.84% | 0.37% | 0.37% | 3 / 3 | 2/3 | 279.51 | 219.30 |
| A | Volatility filter only: sell the 0.20 delta, either side | -1,170.72 | -1.17% | -5.57 | -5.72 | -17.16 | 1.54% | 0.96% | 0.96% | 4 / 4 | 2/4 | 365.27 | 291.33 |
| A | v1 rules, random valid spread (median of 10 seeds) | -469.96 (-470 to -470) | -0.47% | -4.26 | -4.93 | -13.72 | 0.84% | 0.37% | 0.37% | 3 / 3 | 2/3 | 279.51 | 219.30 |
| H3 | v1 without the volatility filter | -286.53 | -0.29% | -2.78 | -3.37 | -10.72 | 0.67% | 0.37% | 0.37% | 4 / 4 | 3/4 | 366.63 | 263.80 |
| H4 | v1 selling both sides every time | -469.96 | -0.47% | -4.26 | -4.93 | -13.72 | 0.84% | 0.37% | 0.37% | 3 / 3 | 2/3 | 279.51 | 219.30 |
| events | v1 skipping the 24 h before FOMC | -469.96 | -0.47% | -4.26 | -4.93 | -13.72 | 0.84% | 0.37% | 0.37% | 3 / 3 | 2/3 | 279.51 | 219.30 |
| B | BTC held in the perpetual | -12,367.28 | -12.37% | -6.89 | -7.20 | -6.96 | 13.91% | 6.10% | 6.10% | 1 | - | 35.00 | 15.28 |
| B | Long straddle | +1,104.28 | 1.10% | 2.54 | 5.01 | 23.56 | 1.41% | 0.59% | 0.59% | 2 | - | 35.68 | 39.38 |
| B | Long straddle, delta-hedged | +431.22 | 0.43% | 3.09 | 9.76 | 34.05 | 0.35% | 0.17% | 0.17% | 14 | - | 62.61 | 38.95 |
| B | Implied against realised (hedged straddle) | -64.04 | -0.06% | -0.59 | -0.84 | -3.14 | 0.53% | 0.24% | 0.24% | 14 | - | 57.24 | 20.51 |
| B | Call calendar | -1,283.53 | -1.28% | -6.45 | -7.13 | -22.28 | 1.28% | 0.53% | 0.53% | 2 | - | 116.03 | 291.80 |

### Risk

| Strategy | Days | CAGR | Volatility | VaR 95 | ES 95 | VaR 99 | ES 99 | Worst drawdown (every minute) | Largest open max loss | Largest delta | Largest margin | Rejected tickets |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 rules | 14 | -11.56% | 2.87% | 0.37% | 0.37% | 0.37% | 0.37% | 1.09% | 4.00% | 21.8% | 20.9% | 0 |
| No trade (also Set B cash) | 14 | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.00% | 0.0% | 0.0% | 0 |
| v1 entries, held to expiry | 14 | 31.21% | 3.57% | 0.28% | 0.28% | 0.28% | 0.28% | 1.57% | 6.02% | 22.4% | 33.0% | 0 |
| v1 entries, take profit and stop only | 14 | -11.56% | 2.87% | 0.37% | 0.37% | 0.37% | 0.37% | 1.09% | 4.00% | 21.8% | 20.9% | 0 |
| Volatility filter only: sell the 0.20 delta, either side | 14 | -26.44% | 5.48% | 0.96% | 0.96% | 0.96% | 0.96% | 1.83% | 4.00% | 21.8% | 20.9% | 0 |
| v1 rules, random valid spread | 14 | -11.56% | 2.87% | 0.37% | 0.37% | 0.37% | 0.37% | 1.09% | 4.00% | 21.8% | 20.9% | 0 |
| v1 without the volatility filter | 14 | -7.21% | 2.68% | 0.37% | 0.37% | 0.37% | 0.37% | 1.12% | 4.01% | 21.8% | 20.9% | 0 |
| v1 selling both sides every time | 14 | -11.56% | 2.87% | 0.37% | 0.37% | 0.37% | 0.37% | 1.09% | 4.00% | 21.8% | 20.9% | 0 |
| v1 skipping the 24 h before FOMC | 14 | -11.56% | 2.87% | 0.37% | 0.37% | 0.37% | 0.37% | 1.09% | 4.00% | 21.8% | 20.9% | 0 |
| BTC held in the perpetual | 14 | -96.80% | 48.13% | 6.10% | 6.10% | 6.10% | 6.10% | 19.19% | 0.00% | 101.1% | 2.0% | 0 |
| Long straddle | 14 | 33.15% | 11.50% | 0.59% | 0.59% | 0.59% | 0.59% | 4.12% | 1.99% | 30.0% | 0.0% | 0 |
| Long straddle, delta-hedged | 14 | 11.87% | 3.65% | 0.17% | 0.17% | 0.17% | 0.17% | 1.13% | 1.99% | 28.6% | 0.6% | 0 |
| Implied against realised (hedged straddle) | 14 | -1.66% | 2.76% | 0.24% | 0.24% | 0.24% | 0.24% | 1.07% | 1.98% | 24.0% | 10.4% | 0 |
| Call calendar | 14 | -28.59% | 5.20% | 0.53% | 0.53% | 0.53% | 0.53% | 1.60% | 2.07% | 17.1% | 14.4% | 0 |

### P&L attribution (USDC)

| Strategy | P&L | Options at mark | Hedge | Slippage | Fees | Funding | of options: delta | gamma | vega | theta | residual |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 rules | -469.96 | +28.85 | +0.00 | -219.30 | -279.51 | +0.00 | +102.04 | -334.97 | +94.26 | +157.63 | +9.89 |
| v1 entries, held to expiry | +1,047.31 | +1,206.09 | +0.00 | -19.11 | -139.67 | +0.00 | +1,544.11 | -1,044.76 | +111.66 | +559.93 | +35.15 |
| v1 entries, take profit and stop only | -469.96 | +28.85 | +0.00 | -219.30 | -279.51 | +0.00 | +102.04 | -334.97 | +94.26 | +157.63 | +9.89 |
| Volatility filter only: sell the 0.20 delta, either side | -1,170.72 | -514.12 | +0.00 | -291.33 | -365.27 | +0.00 | -325.76 | -358.30 | -2.29 | +165.66 | +6.57 |
| v1 rules, random valid spread | -469.96 | +28.85 | +0.00 | -219.30 | -279.51 | +0.00 | +102.04 | -334.97 | +94.26 | +157.63 | +9.89 |
| v1 without the volatility filter | -286.53 | +343.90 | +0.00 | -263.80 | -366.63 | +0.00 | +472.26 | -363.80 | +51.63 | +168.25 | +15.56 |
| v1 selling both sides every time | -469.96 | +28.85 | +0.00 | -219.30 | -279.51 | +0.00 | +102.04 | -334.97 | +94.26 | +157.63 | +9.89 |
| v1 skipping the 24 h before FOMC | -469.96 | +28.85 | +0.00 | -219.30 | -279.51 | +0.00 | +102.04 | -334.97 | +94.26 | +157.63 | +9.89 |
| BTC held in the perpetual | -12,367.28 | +0.00 | -12,267.86 | -15.28 | -35.00 | -49.15 | +0.00 | +0.00 | +0.00 | +0.00 | +0.00 |
| Long straddle | +1,104.28 | +1,179.34 | +0.00 | -39.38 | -35.68 | +0.00 | +598.88 | +1,180.44 | +61.78 | -613.44 | -48.32 |
| Long straddle, delta-hedged | +431.22 | +1,178.50 | -633.37 | -38.95 | -62.61 | -12.35 | +598.88 | +1,180.40 | +61.37 | -613.42 | -48.72 |
| Implied against realised (hedged straddle) | -64.04 | +479.40 | -472.61 | -20.51 | -57.24 | +6.92 | +874.66 | -1,418.11 | +199.45 | +780.11 | +43.29 |
| Call calendar | -1,283.53 | -875.70 | +0.00 | -291.80 | -116.03 | +0.00 | -1,035.70 | -189.52 | +124.85 | +236.71 | -12.04 |

### Stress tests (worst minute stressed: USDC and share of equity)

| Strategy | BTC -20% | BTC -10% | BTC +10% | BTC +20% | IV -20 points | IV +10 points | IV +30 points | spreads x2 | spreads x5 | BTC -20% and IV +30 points | Minutes stressed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 rules | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 9 |
| v1 entries, held to expiry | +119 (0.12%) | +119 (0.12%) | -2,424 (-2.42%) | -6,054 (-6.00%) | +117 (0.12%) | -222 (-0.22%) | -518 (-0.52%) | -93 (-0.09%) | -370 (-0.37%) | +118 (0.12%) | 16 |
| v1 entries, take profit and stop only | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 9 |
| Volatility filter only: sell the 0.20 delta, either side | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 10 |
| v1 rules, random valid spread | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 9 |
| v1 without the volatility filter | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +152 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 10 |
| v1 selling both sides every time | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 9 |
| v1 skipping the 24 h before FOMC | +432 (0.43%) | +414 (0.41%) | -2,336 (-2.33%) | -3,701 (-3.70%) | +151 (0.15%) | -216 (-0.22%) | -502 (-0.50%) | -71 (-0.07%) | -283 (-0.28%) | +415 (0.41%) | 9 |
| BTC held in the perpetual | -19,996 (-20.01%) | -9,998 (-10.00%) | +8,616 (10.01%) | +17,232 (20.02%) | +0 (0.00%) | +0 (0.00%) | +0 (0.00%) | -0 (0.00%) | -0 (0.00%) | -19,996 (-20.01%) | 14 |
| Long straddle | +1,901 (1.88%) | +501 (0.49%) | -2,765 (-2.72%) | -2,294 (-2.24%) | -1,011 (-1.01%) | +0 (0.00%) | +0 (0.00%) | -89 (-0.09%) | -358 (-0.35%) | +2,356 (2.33%) | 15 |
| Long straddle, delta-hedged | +70 (0.07%) | +29 (0.03%) | +160 (0.16%) | +1,785 (1.78%) | -1,011 (-1.01%) | +0 (0.00%) | +0 (0.00%) | -178 (-0.18%) | -711 (-0.71%) | +70 (0.07%) | 27 |
| Implied against realised (hedged straddle) | -4,565 (-4.55%) | -1,927 (-1.92%) | -1,885 (-1.89%) | -6,197 (-6.20%) | -820 (-0.82%) | -406 (-0.41%) | -1,218 (-1.22%) | -134 (-0.13%) | -538 (-0.54%) | -4,587 (-4.58%) | 27 |
| Call calendar | -1,714 (-1.74%) | -1,176 (-1.18%) | -653 (-0.66%) | -1,364 (-1.38%) | -1,108 (-1.11%) | +373 (0.38%) | +1,115 (1.13%) | -102 (-0.10%) | -406 (-0.41%) | -880 (-0.88%) | 15 |

## Train (8 days)

| Set | Strategy | P&L USDC | Return | Sharpe | Sortino | Calmar | Max DD | ES 95 | Worst day | Spreads opened / closed (other: trades) | Thesis met | Fees | Slippage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | v1 rules | +46.95 | 0.05% | 0.77 | 1.14 | 6.61 | 0.33% | 0.27% | 0.27% | 3 / 2 | 2/2 | 233.56 | 54.80 |
| A | No trade (also Set B cash) | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, held to expiry | +652.07 | 0.65% | 7.92 | 15.34 | 124.04 | 0.28% | 0.28% | 0.28% | 3 / 0 | - | 139.67 | 19.11 |
| A | v1 entries, take profit and stop only | +46.95 | 0.05% | 0.77 | 1.14 | 6.61 | 0.33% | 0.27% | 0.27% | 3 / 2 | 2/2 | 233.56 | 54.80 |
| A | Volatility filter only: sell the 0.20 delta, either side | -653.80 | -0.65% | -4.19 | -4.53 | -25.22 | 1.03% | 0.97% | 0.97% | 4 / 3 | 2/3 | 319.31 | 126.83 |
| A | v1 rules, random valid spread (median of 10 seeds) | +46.95 (+47 to +47) | 0.05% | 0.77 | 1.14 | 6.61 | 0.33% | 0.27% | 0.27% | 3 / 2 | 2/2 | 233.56 | 54.80 |
| H3 | v1 without the volatility filter | +234.60 | 0.23% | 4.80 | 9.42 | 73.65 | 0.15% | 0.15% | 0.15% | 4 / 3 | 3/3 | 320.30 | 97.97 |
| H4 | v1 selling both sides every time | +46.95 | 0.05% | 0.77 | 1.14 | 6.61 | 0.33% | 0.27% | 0.27% | 3 / 2 | 2/2 | 233.56 | 54.80 |
| events | v1 skipping the 24 h before FOMC | +46.95 | 0.05% | 0.77 | 1.14 | 6.61 | 0.33% | 0.27% | 0.27% | 3 / 2 | 2/2 | 233.56 | 54.80 |
| B | BTC held in the perpetual | -12,046.60 | -12.05% | -9.83 | -9.70 | -7.17 | 13.91% | 6.10% | 6.10% | 1 | - | 35.00 | 15.28 |
| B | Long straddle | +1,964.51 | 1.96% | 7.00 | 17.12 | 244.21 | 0.59% | 0.57% | 0.57% | 1 | - | 20.06 | 28.17 |
| B | Long straddle, delta-hedged | +535.73 | 0.54% | 5.07 | 16.81 | 79.18 | 0.35% | 0.17% | 0.17% | 9 | - | 35.10 | 27.59 |
| B | Implied against realised (hedged straddle) | -152.48 | -0.15% | -1.93 | -2.72 | -12.73 | 0.53% | 0.24% | 0.24% | 9 | - | 29.04 | 9.96 |
| B | Call calendar | -889.25 | -0.89% | -6.59 | -7.45 | -26.39 | 1.27% | 0.53% | 0.53% | 1 | - | 45.45 | 64.07 |

## Validation (3 days)

| Set | Strategy | P&L USDC | Return | Sharpe | Sortino | Calmar | Max DD | ES 95 | Worst day | Spreads opened / closed (other: trades) | Thesis met | Fees | Slippage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 | v1 rules | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | No trade (also Set B cash) | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, held to expiry | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | v1 entries, take profit and stop only | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| A | Volatility filter only: sell the 0.20 delta, either side | -791.67 | -0.79% | -20.40 | -15.18 | -78.29 | 0.79% | 0.49% | 0.49% | 1 / 1 | 0/1 | 90.57 | 130.36 |
| A | v1 rules, random valid spread (median of 10 seeds) | +0.00 (+0 to +0) | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| H3 | v1 without the volatility filter | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| H4 | v1 selling both sides every time | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| events | v1 skipping the 24 h before FOMC | +0.00 | 0.00% | - | - | - | 0.00% | 0.00% | 0.00% | 0 | - | 0.00 | 0.00 |
| B | BTC held in the perpetual | -595.77 | -0.60% | -1.69 | -2.56 | -21.66 | 2.38% | 2.38% | 2.38% | 2 | - | 35.00 | 2.11 |
| B | Long straddle | -479.02 | -0.48% | -35.75 | -17.51 | -92.37 | 0.48% | 0.23% | 0.23% | 1 | - | 14.06 | 14.75 |
| B | Long straddle, delta-hedged | -270.89 | -0.27% | -14.78 | -13.19 | -96.72 | 0.29% | 0.21% | 0.21% | 4 | - | 19.46 | 13.93 |
| B | Implied against realised (hedged straddle) | +202.69 | 0.20% | 8.97 | 27.89 | 348.33 | 0.08% | 0.08% | 0.08% | 4 | - | 19.46 | 15.34 |
| B | Call calendar | -26.84 | -0.03% | -1.46 | -2.15 | -23.40 | 0.14% | 0.14% | 0.14% | 1 | - | 47.59 | 67.83 |

## Cost sensitivity (all full days)

The same v1 trades (3 spreads) with fees (rows) and the cost of crossing the spread against the mark (columns) multiplied; P&L in USDC.

| Fees \ slippage | x0.5 | x1 | x1.5 | x2 | x3 |
| --- | --- | --- | --- | --- | --- |
| x0.5 | -220.56 | -330.21 | -439.86 | -549.51 | -768.80 |
| x1 | -360.32 | -469.96 | -579.61 | -689.26 | -908.56 |
| x1.5 | -500.07 | -609.72 | -719.37 | -829.02 | -1,048.32 |
| x2 | -639.83 | -749.48 | -859.13 | -968.78 | -1,188.08 |
| x3 | -919.34 | -1,028.99 | -1,138.64 | -1,248.29 | -1,467.59 |

Run again with the fees changed, so that the entry rules see them too:

| Run | P&L USDC | Spreads opened | Fees |
| --- | --- | --- | --- |
| v1 rules | -469.96 | 3 | 279.51 |
| v1, fees x0.5 | -340.04 | 3 | 142.74 |
| v1, fees x2 | +0.00 | 0 | 0.00 |
| v1, fees x3 | +0.00 | 0 | 0.00 |

## What v1 did (all full days)

v1's spreads:

| Opened (UTC) | Side | Short / long strike | BTC | Credit a BTC | Closed | Exit | P&L USDC | Thesis |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 14 Nov 20:40 | bear call | 69,000 / 71,000 | 1.22 | 440 | 16 Nov 09:02 | take profit | +173.39 | met |
| 14 Nov 21:06 | bear call | 68,000 / 70,000 | 1.24 | 475 | 17 Nov 15:53 | take profit | +202.41 | met |
| 20 Nov 18:42 | bear call | 62,000 / 64,000 | 1.23 | 450 | 23 Nov 13:57 | stop loss | -845.76 | not met |

Why v1 did or did not open a spread, minute by minute (first rule that stopped it):

| Outcome | Minutes | Share |
| --- | --- | --- |
| volatility | 14,941 | 74.7% |
| shock | 4,018 | 20.1% |
| no signals | 556 | 2.8% |
| no candidate | 292 | 1.5% |
| pace | 173 | 0.9% |
| risk limits | 10 | 0.1% |
| entered | 3 | 0.0% |

Candidate spreads rejected, by failed check (one spread can fail several; counted in every minute screened):

| Failed check | Spread-minutes |
| --- | --- |
| credit after fees under the minimum | 857 |
| future: data flag empty_book | 375 |
| long leg: bid-ask over 10% of mid | 147 |
| short leg: bid-ask over 10% of mid | 14 |
| short leg: not two-sided | 5 |
| top of book under the order size | 4 |
| long leg: not two-sided | 3 |
| short leg: data flag empty_book | 2 |
| long leg: data flag empty_book | 1 |

Minutes in which candidates were screened: 305. With no passing spread 292; with exactly one 13; with two or more 0 (only then can the ranking, or random selection, choose differently).

## The hypotheses' variants (all full days)

| Run | P&L USDC | Opened / closed | Thesis met | Max DD | Sortino | ES 95 |
| --- | --- | --- | --- | --- | --- | --- |
| v1 rules | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| v1 without the volatility filter | -286.53 | 4 / 4 | 3/4 | 0.67% | -3.37 | 0.37% |
| v1 selling both sides every time | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| v1 skipping the 24 h before FOMC | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |

### H5: exits against holding to expiry (all full days)

| Run | P&L USDC | Opened / closed | Thesis met | Max DD | Sortino | ES 95 |
| --- | --- | --- | --- | --- | --- | --- |
| v1 rules | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| v1 entries, held to expiry | +1,047.31 | 3 / 2 | 2/2 | 0.47% | 15.03 | 0.28% |
| v1 entries, take profit and stop only | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |

## What the proposed definitions change (all full days)

| Run | P&L USDC | Opened / closed | Thesis met | Max DD | Sortino | ES 95 |
| --- | --- | --- | --- | --- | --- | --- |
| v1 rules | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| Score ranks only (no expected-value gate) | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| Score must be positive | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |
| Exits need both legs (no short-only close) | -469.96 | 3 / 3 | 2/3 | 0.84% | -4.93 | 0.37% |
| Exits wait for tight quotes | -291.25 | 3 / 3 | 2/3 | 0.67% | -3.33 | 0.35% |
| Exits on any bid/ask (rules table as written) | -1,691.13 | 3 / 3 | 2/3 | 2.06% | -4.17 | 2.06% |
| The same spread may be opened twice | -1,350.85 | 4 / 4 | 2/4 | 1.69% | -7.16 | 0.73% |

## Walk-forward validation blocks

| Fold | Days | Strategy | P&L USDC | Spreads opened / closed |
| --- | --- | --- | --- | --- |
| fold1 | 19 Nov 2026 to 20 Nov 2026 | v1 rules | -57.34 | 1 / 0 |
| fold1 | 19 Nov 2026 to 20 Nov 2026 | No trade (also Set B cash) | +0.00 | 0 / 0 |
| fold2 | 21 Nov 2026 to 22 Nov 2026 | v1 rules | +0.00 | 0 / 0 |
| fold2 | 21 Nov 2026 to 22 Nov 2026 | No trade (also Set B cash) | +0.00 | 0 / 0 |
| fold3 | 23 Nov 2026 to 24 Nov 2026 | v1 rules | +0.00 | 0 / 0 |
| fold3 | 23 Nov 2026 to 24 Nov 2026 | No trade (also Set B cash) | +0.00 | 0 / 0 |

## Settings tried on validation only (3 days; nothing is changed from this)

| Run | P&L USDC | Opened / closed | Thesis met | Max DD | Sortino | ES 95 |
| --- | --- | --- | --- | --- | --- | --- |
| v1 rules | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |
| Minimum credit 15% of width | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |
| Minimum credit 25% of width | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |
| Ranking lambda 0 | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |
| Ranking lambda 2 | +0.00 | 0 / 0 | - | 0.00% | - | 0.00% |

## H1: implied vol against what followed

### 30-day (the hypothesis)

No complete 30-day observation yet.

### 7-day (context only, not H1)

| Day | Read at | Implied (7-day) | Realised, next 7 days | Implied - realised |
| --- | --- | --- | --- | --- |
| 14 Nov 2026 | 08:05 | 42.20% | 64.54% | -22.34 pts |
| 15 Nov 2026 | 08:05 | 51.60% | 56.47% | -4.87 pts |
| 16 Nov 2026 | 08:05 | 43.42% | 62.02% | -18.61 pts |
| 17 Nov 2026 | 08:05 | 43.68% | 63.10% | -19.43 pts |
| 18 Nov 2026 | 08:05 | 41.42% | 66.37% | -24.95 pts |
| 19 Nov 2026 | 08:05 | 43.05% | 68.64% | -25.59 pts |
| 20 Nov 2026 | 08:05 | 47.17% | 66.51% | -19.33 pts |

Mean implied minus realised: **-19.30 points**; implied above realised on 0 of 7 days (overlapping windows: not independent observations).

## Runs

| Run | Result hash |
| --- | --- |
| `p5-all-v1` | `8a87845cc9f0a9f5` |
| `p5-all-no_trade` | `b3d1becc43ee33db` |
| `p5-all-hold_to_expiry` | `9f669f3c6e676a0b` |
| `p5-all-tp_stop` | `8a87845cc9f0a9f5` |
| `p5-all-vol_threshold` | `bccd975abddf9963` |
| `p5-all-random-s1` | `8a87845cc9f0a9f5` |
| `p5-all-random-s2` | `8a87845cc9f0a9f5` |
| `p5-all-random-s3` | `8a87845cc9f0a9f5` |
| `p5-all-random-s4` | `8a87845cc9f0a9f5` |
| `p5-all-random-s5` | `8a87845cc9f0a9f5` |
| `p5-all-random-s6` | `8a87845cc9f0a9f5` |
| `p5-all-random-s7` | `8a87845cc9f0a9f5` |
| `p5-all-random-s8` | `8a87845cc9f0a9f5` |
| `p5-all-random-s9` | `8a87845cc9f0a9f5` |
| `p5-all-random-s10` | `8a87845cc9f0a9f5` |
| `p5-all-no_vol_filter` | `d973e0ca78076293` |
| `p5-all-both_sides` | `8a87845cc9f0a9f5` |
| `p5-all-event_skip` | `8a87845cc9f0a9f5` |
| `p5-all-btc_hold` | `0924ccdd52d887e2` |
| `p5-all-long_straddle` | `ef1f83a46ae936c0` |
| `p5-all-hedged_straddle` | `79d64d52a8ff0b3c` |
| `p5-all-iv_vs_rv` | `3f548eecaaa556ef` |
| `p5-all-calendar` | `ef54ab5b6f8a8ad2` |
| `p5-all-gate_rank_only` | `8a87845cc9f0a9f5` |
| `p5-all-gate_score_positive` | `b3d1becc43ee33db` |
| `p5-all-both_legs_only` | `8a87845cc9f0a9f5` |
| `p5-all-exits_liquid` | `dba7071b7dbc7c7b` |
| `p5-all-exits_literal` | `c9c7c4f26683d163` |
| `p5-all-duplicates_allowed` | `453e691e4cf30a41` |
| `p5-all-v1_fees_0.5x` | `25286c454085d13f` |
| `p5-all-v1_fees_2x` | `b3d1becc43ee33db` |
| `p5-all-v1_fees_3x` | `b3d1becc43ee33db` |
| `p5-train-v1` | `b2cb20a5722566f6` |
| `p5-train-no_trade` | `9d0a2f22e3db6ce8` |
| `p5-train-hold_to_expiry` | `b8f7222d3ab26bae` |
| `p5-train-tp_stop` | `b2cb20a5722566f6` |
| `p5-train-vol_threshold` | `1361596a82aa64f3` |
| `p5-train-random-s1` | `b2cb20a5722566f6` |
| `p5-train-random-s2` | `b2cb20a5722566f6` |
| `p5-train-random-s3` | `b2cb20a5722566f6` |
| `p5-train-random-s4` | `b2cb20a5722566f6` |
| `p5-train-random-s5` | `b2cb20a5722566f6` |
| `p5-train-random-s6` | `b2cb20a5722566f6` |
| `p5-train-random-s7` | `b2cb20a5722566f6` |
| `p5-train-random-s8` | `b2cb20a5722566f6` |
| `p5-train-random-s9` | `b2cb20a5722566f6` |
| `p5-train-random-s10` | `b2cb20a5722566f6` |
| `p5-train-no_vol_filter` | `6ae77f38fe01520f` |
| `p5-train-both_sides` | `b2cb20a5722566f6` |
| `p5-train-event_skip` | `b2cb20a5722566f6` |
| `p5-train-btc_hold` | `836c1480e71d988b` |
| `p5-train-long_straddle` | `3535ac88ef262ba0` |
| `p5-train-hedged_straddle` | `f439e58d4ec36a30` |
| `p5-train-iv_vs_rv` | `e3e1cfd1255e4497` |
| `p5-train-calendar` | `d4ff76fa50bce959` |
| `p5-validation-v1` | `019e003a53ad1cc2` |
| `p5-validation-no_trade` | `019e003a53ad1cc2` |
| `p5-validation-hold_to_expiry` | `019e003a53ad1cc2` |
| `p5-validation-tp_stop` | `019e003a53ad1cc2` |
| `p5-validation-vol_threshold` | `396e2200f4d95cdc` |
| `p5-validation-random-s1` | `019e003a53ad1cc2` |
| `p5-validation-random-s2` | `019e003a53ad1cc2` |
| `p5-validation-random-s3` | `019e003a53ad1cc2` |
| `p5-validation-random-s4` | `019e003a53ad1cc2` |
| `p5-validation-random-s5` | `019e003a53ad1cc2` |
| `p5-validation-random-s6` | `019e003a53ad1cc2` |
| `p5-validation-random-s7` | `019e003a53ad1cc2` |
| `p5-validation-random-s8` | `019e003a53ad1cc2` |
| `p5-validation-random-s9` | `019e003a53ad1cc2` |
| `p5-validation-random-s10` | `019e003a53ad1cc2` |
| `p5-validation-no_vol_filter` | `019e003a53ad1cc2` |
| `p5-validation-both_sides` | `019e003a53ad1cc2` |
| `p5-validation-event_skip` | `019e003a53ad1cc2` |
| `p5-validation-btc_hold` | `b020d7c85f27e61d` |
| `p5-validation-long_straddle` | `bd426357031a54a0` |
| `p5-validation-hedged_straddle` | `42a261f01720ed27` |
| `p5-validation-iv_vs_rv` | `7d6b3ff45f5737d2` |
| `p5-validation-calendar` | `517b6854e2786d1c` |
| `p5-validation-min_credit_15` | `019e003a53ad1cc2` |
| `p5-validation-min_credit_25` | `019e003a53ad1cc2` |
| `p5-validation-lambda_0` | `019e003a53ad1cc2` |
| `p5-validation-lambda_2` | `019e003a53ad1cc2` |
| `p5-test-v1` | `7bd0d49d07cc0c20` |
| `p5-test-no_trade` | `7bd0d49d07cc0c20` |
| `p5-test-hold_to_expiry` | `7bd0d49d07cc0c20` |
| `p5-test-tp_stop` | `7bd0d49d07cc0c20` |
| `p5-test-vol_threshold` | `7bd0d49d07cc0c20` |
| `p5-test-random-s1` | `7bd0d49d07cc0c20` |
| `p5-test-random-s2` | `7bd0d49d07cc0c20` |
| `p5-test-random-s3` | `7bd0d49d07cc0c20` |
| `p5-test-random-s4` | `7bd0d49d07cc0c20` |
| `p5-test-random-s5` | `7bd0d49d07cc0c20` |
| `p5-test-random-s6` | `7bd0d49d07cc0c20` |
| `p5-test-random-s7` | `7bd0d49d07cc0c20` |
| `p5-test-random-s8` | `7bd0d49d07cc0c20` |
| `p5-test-random-s9` | `7bd0d49d07cc0c20` |
| `p5-test-random-s10` | `7bd0d49d07cc0c20` |
| `p5-test-no_vol_filter` | `7bd0d49d07cc0c20` |
| `p5-test-both_sides` | `7bd0d49d07cc0c20` |
| `p5-test-event_skip` | `7bd0d49d07cc0c20` |
| `p5-test-btc_hold` | `f2b0ed22b067d7d0` |
| `p5-test-long_straddle` | `298d71f1e0c6a4cf` |
| `p5-test-hedged_straddle` | `15cecc74727c18af` |
| `p5-test-iv_vs_rv` | `15cecc74727c18af` |
| `p5-test-calendar` | `02600584901695fc` |
| `p5-fold1-v1` | `873722829cfe5caa` |
| `p5-fold1-no_trade` | `5310da8ceee79e39` |
| `p5-fold2-v1` | `c4eb0652e8da3fb3` |
| `p5-fold2-no_trade` | `c4eb0652e8da3fb3` |
| `p5-fold3-v1` | `79ba86990e851b46` |
| `p5-fold3-no_trade` | `79ba86990e851b46` |
