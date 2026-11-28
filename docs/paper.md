# Paper trading on Deribit testnet (Phase 8)

The `paper-v1` service trades v1 on paper every minute and copies each trade to Deribit
**testnet**. Paper only: `LIVE_TRADING` is false, the service runs only with `DERIBIT_ENV=test`,
and the one client that can send an order talks to `test.deribit.com` and nothing else.

## Two ledgers (Damian, 28 Nov 2026: option 1)

- **The paper ledger** decides and books. It is the backtest engine run forward on the
  recorder's production snapshots: v1 through the same code as Phase 5, every fill at that
  minute's production bid/ask, the same risk gateway, margin and settlement
  (`docs/backtest.md`). Tables `paper_*`.
- **The testnet ledger** records what testnet filled when the same trades were sent there, at
  the production prices. Tables `testnet_*`. Checked every hour against testnet's positions
  and trades; a mismatch alerts. Its gap to the paper ledger is reported and never changes a
  decision.

## A minute

1. Read once complete: at least 5 s old, and both snapshot tables written (or 2 minutes old).
2. Commands given before it are applied (kill, resume).
3. Flagged with the data checks computed at the minute (`optlab.market_data.flags`); flagged
   minutes get no decisions, as in a backtest.
4. The engine steps; its records, the minute's hash, the signals it computed and any applied
   command are saved in one transaction.
5. If it was processed within 3 minutes of its time, the testnet copy follows. If not, an
   opening trade is recorded as missed and not sent.

A restart replays the run's minutes from the start, using the saved signals, and must get the
same hash for every minute. If not (data, code or rules changed), the run is marked
**diverged**: nothing more is processed or traded, and the healthcheck fails.

## The testnet copy (Damian, 28 Nov 2026)

- **Opening a spread:** one combo order for the whole spread, if testnet makes the combo; the
  part that doesn't fill goes leg by leg, the **protective (long) leg first**, then the short
  only for the amount the long filled. An unmatched long is **sold straight back**. Tried
  **once**; not at all if the service is late or the kill switch is on.
- **Closing:** combo first, then **buy back the short before selling the long**, never selling
  a long whose short is still open. **Retried every minute** until testnet matches the paper
  ledger, or the options expire.
- Every order is a limit at the production bid or ask, immediate-or-cancel (nothing rests),
  rounded to testnet's tick away from crossing further.
- A lost reply is looked up by the order's label before anything else is done for that spread,
  so nothing is sent twice.
- Expired options are booked at testnet's own delivery price (the delivery fee there is our
  fee schedule's estimate).

## Kill switch and resume (Damian, 28 Nov 2026)

```bash
infra/kill-switch "why"                                  # on the server
infra/dc exec -T paper-v1 optlab-paper resume "why"      # new spreads again
```

- **Kill:** no new spreads; exits (take profit, stop loss, time exit, settlement) keep
  running; testnet's open orders are cancelled. It stays on, across restarts and new runs,
  until a resume.
- **Resume:** lifts it, and also the 10% drawdown stop; after a drawdown stop the peak restarts
  from equity at that minute. The daily loss limit still ends at 00:00 UTC.
- Each command is applied at the first minute processed at or after it, recorded in
  `paper_controls` and `risk_events`, and replayed by the gate at that same minute.

The brief's daily loss limit (3%) and drawdown kill switch (10%) are the risk gateway's, as in
backtests. A fired drawdown stop also fails the healthcheck until it is reviewed and resumed.

## Health and checks

- healthchecks.io (`HC_PING_URL_PAPER`) every 5 minutes: success while the service is up to
  date and the last testnet check passed; a failure ping when it is more than 10 minutes
  behind, a check finds a mismatch (at once), the drawdown stop has fired, or the run stopped.
- Hourly: testnet's positions per option against our testnet ledger, and every trade on testnet
  since the run began (testnet serves the last 24 hours) against the ledger. Testnet's equity
  and margin are recorded beside our paper equity and margin estimate.

## Commands

```bash
infra/dc exec -T paper-v1 optlab-paper status
infra/dc run --rm --no-deps -T paper-v1 optlab-paper testnet-check              # read only
infra/dc run --rm --no-deps -T paper-v1 optlab-paper testnet-check --roundtrip  # 0.01 BTC in and out
infra/dc run --rm --no-deps -T paper-v1 optlab-paper testnet-check --resting    # for the kill test
infra/dc exec -T paper-v1 optlab-paper end-run "why"   # then: infra/dc up -d --no-deps paper-v1
```

`--roundtrip` refuses while a run is active (the hourly check would call its trades a
mismatch).

## The gate: replay on the laptop

```bash
uv run optlab-data sync --from FIRST_DAY --to LAST_DAY
uv run optlab-paper replay --out research/phase8_replay.md
```

It replays the run's minutes with the backtest engine from the exported market data, with the
run's commands, and compares every minute's records by hash; differing minutes are shown order
by order. The report also lists the trades with both P&Ls, testnet's cash per trade, orders not
sent and the hourly checks. The nightly export carries the paper and testnet ledgers, so a
day's ledger reaches R2 with that day's market data.

## Known limits

- Testnet's books are test books: fills there say whether orders work, not what a real market
  would give. Combo books are often empty, so most copies go leg by leg.
- Testnet nets positions per option across spreads; the testnet ledger keeps them per spread.
- A minute is flagged from data known at that minute; the hourly checks write the same
  findings later, and the replay reads theirs. A difference would show as a differing minute.
- Funding and the perpetual are not traded by v1.
