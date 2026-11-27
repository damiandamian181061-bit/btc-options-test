# Liquidity report: BTC_USDC against inverse BTC options (Phase 2)

Generated 2026-11-27 23:17 UTC by `research/liquidity_report.py` in 261 s.

- Data: 14 exported UTC days, 2026-11-13 to 2026-11-26 (dataset version d81189213fcfff63).
- Snapshot minutes: 19,064 recorded, 19,036 usable after the data-quality skips, every 5th sampled: 3,808 minutes from 2026-11-13 16:33 to 2026-11-26 23:59 UTC.
- Candidate spreads follow the v1 entry rules: 7 to 30 days to expiry; short put delta -0.30 to -0.15 (bull put) or short call delta 0.15 to 0.30 (bear call), Deribit's delta; long leg the nearest further strike 2% to 6% of the forward away.
- Liquidity rule (v1): both legs two-sided, bid-ask at most 10% of mid, quotes under 2 minutes old, top-of-book size at least the order size. Order size: maximum loss (width minus credit) at most 2% of 100,000 USDC. Inverse premiums in USD at the index price; credit before fees.

## Results

| Measure | BTC_USDC (linear) | BTC (inverse) |
| --- | --- | --- |
| Expiries in the 7-30 day window | 2026-11-27, 2026-12-04, 2026-12-11, 2026-12-25 | 2026-11-27, 2026-12-04, 2026-12-11, 2026-12-18, 2026-12-25 |
| Minutes with any candidate spread | 100% (3,808 of 3,808) | 100% (3,808 of 3,808) |
| **Minutes with a spread passing the liquidity rule** | 99% (3,763 of 3,808) | 99% (3,774 of 3,808) |
| ... bull put side | 95% (3,609 of 3,808) | 97% (3,679 of 3,808) |
| ... bear call side | 97% (3,709 of 3,808) | 89% (3,392 of 3,808) |
| ... and credit at least 20% of width (before fees) | 36% (1,371 of 3,808) | 25% (968 of 3,808) |
| Candidate spreads (spread-minutes) | 25,069 | 47,026 |
| Share of spreads: both legs two-sided | 100% | 100% |
| Share of spreads: both legs bid-ask at most 10% of mid | 93% | 56% |
| Share of spreads: both quotes under 2 minutes old | 100% | 100% |
| Share of spreads: top-of-book size covers the order | 98% | 95% |
| Share of spreads: **all four (liquidity rule)** | 91% | 53% |
| Share of spreads: credit at least 20% of width | 8% | 3% |
| Median bid-ask of short leg (of mid) | 3% | 6% |
| 90th percentile, short leg | 5% | 11% |
| Median bid-ask of long leg (of mid) | 5% | 9% |
| 90th percentile, long leg | 9% | 15% |
| Median short-leg bid size (BTC) | 10.00 | 100.00 |
| Median long-leg ask size (BTC) | 10.00 | 70.70 |
| Median order size allowed by sizing (BTC) | 1.15 | 1.14 |
| Median width (of forward) | 3% | 3% |
| Median credit per BTC (USD, before fees) | 300 | 288 |
| Trades on candidate legs | 2,262 (6,026.5 BTC, 468 instruments) | 35,335 (219,489.7 BTC, 995 instruments) |
| All option trades in the book | 12,071 | 142,895 |

## Recommendation

Written by hand after the run above; the script keeps this section when it regenerates the
report. Choosing the book is Damian's call (he chose BTC_USDC on 15 Nov 2026).

**Re-run for Phase 5 (27 Nov 2026) on 14 days, 13 to 26 Nov: the choice still holds. BTC_USDC
(linear) stays the main book, inverse the recorded fallback.** Compared with the first run on
15 Nov (31 hours, 13-14 Nov):

| Measure (BTC_USDC) | 15 Nov run | 27 Nov run |
| --- | --- | --- |
| Spreads passing the full liquidity rule | 88% | 91% |
| Median bid-ask, short / long leg (of mid) | 4% / 6% | 3% / 5% |
| Minutes with a spread passing the rule | 100% | 99% |
| Spreads with credit at least 20% of width (before fees) | 10% | 8% |
| Minutes with such a spread | 46% | 36% |
| Expiries in the 7-30 day window over the period | 27 Nov only | 27 Nov, 4, 11, 25 Dec |
| Option trades in the book, per day | about 1,090 | about 900 |

- **Quotes stay tighter on BTC_USDC.** 91% of USDC candidate spreads pass the full liquidity
  rule against 53% for inverse; the inverse failures are still mostly "bid-ask at most 10% of
  mid" (56% of inverse spreads pass it).
- **Enough size.** Top-of-book size covers the order the sizing rule allows (median 1.15 BTC)
  on 98% of USDC spreads.
- **The minimum credit binds, not liquidity.** Only 8% of USDC candidate spreads offer a credit
  of at least 20% of the width before fees, in 36% of sampled minutes; after fees, fewer. This
  is the rule that decides how often v1 trades. It stays at 20% for v1 (Damian, 15 Nov);
  alternatives are tested on validation data only.
- **Expiries.** Deribit added BTC_USDC expiries (4 Dec listed on 19 Nov, 11 Dec later), so the
  5-day hole feared on 15 Nov did not happen.

Caveats:

- **USDC trades much less** than inverse (12,071 option trades against 142,895 over the 14
  days). The quotes are tight and deep, but fills beyond the top of the book are untested, and
  testnet fills will differ from the live book.
- **Still little data**: two weeks, one market regime (BTC fell from about 68,000 on 14 Nov
  to about 59,000 on 20 Nov, and implied and realised vol rose). Re-run monthly as the data
  grows.
