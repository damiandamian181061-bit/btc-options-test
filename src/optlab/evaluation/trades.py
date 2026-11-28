"""The v1 trade list: entry, exit, P&L and whether each thesis was met.

A spread is closed when its short leg is bought back (any exit) or settles. Its P&L is realised
P&L less every fee it paid; if only the short was bought back and the long still runs, the long
counts at its last mark.

Thesis (PROPOSED 28 Nov 2026, waiting for Damian), "BTC stays above (below) the short strike
until expiry; buy back at half the credit":

- take profit: met; stop loss: not met;
- time exit: met if the index is still on the safe side of the short strike at the exit;
- settled at expiry: met if the short leg expired worthless.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from optlab.domain.checks import need
from optlab.simulator.engine import BacktestResult
from optlab.simulator.market import InstrumentInfo
from optlab.simulator.records import FillRecord, GroupRecord
from optlab.strategy.exits import STOP_LOSS, TAKE_PROFIT, TIME_EXIT
from optlab.strategy.rules import Side

SETTLED = "settled at expiry"
ENTRY_PREFIX = "v1 entry"


@dataclass(frozen=True)
class Trade:
    group_id: str
    side: Side
    opened_ms: int
    closed_ms: int | None
    short: str
    long: str
    short_strike: Decimal
    long_strike: Decimal
    size: Decimal  # BTC
    credit_per_btc: Decimal  # at the fills, before fees
    fees: Decimal
    exit_reason: str | None  # None while open
    pnl: Decimal | None  # after fees; None while open
    thesis: str
    thesis_met: bool | None


def trades(result: BacktestResult, instruments: Mapping[str, InstrumentInfo]) -> list[Trade]:
    """Every v1 spread of a run, in opening order."""
    fills: dict[str, list[FillRecord]] = {}
    for f in result.fills:
        if f.group_id is not None:
            fills.setdefault(f.group_id, []).append(f)
    closes: dict[str, tuple[int, str]] = {}
    for o in result.orders:
        if o.intent == "close" and o.status in ("filled", "partial") and o.group_id is not None:
            closes.setdefault(o.group_id, (o.ts_ms, o.reason))
    last_mark = {h.instrument: h.mark for h in result.holdings}
    out = [
        _trade(g, fills.get(g.group_id, []), closes.get(g.group_id), instruments, last_mark)
        for g in result.groups
        if g.reason.startswith(ENTRY_PREFIX)
    ]
    return sorted(out, key=lambda t: (t.opened_ms, t.group_id))


def _trade(
    group: GroupRecord,
    fills: list[FillRecord],
    close: tuple[int, str] | None,
    instruments: Mapping[str, InstrumentInfo],
    last_mark: Mapping[str, Decimal],
) -> Trade:
    opening = [f for f in fills if f.kind == "trade" and f.ts_ms == group.opened_ms]
    sell = next(f for f in opening if f.direction == "sell")
    buy = next(f for f in opening if f.direction == "buy")
    short, long_ = instruments[sell.instrument], instruments[buy.instrument]
    short_strike = need(short.strike, short.name)
    side: Side = "bull put" if short.option_type == "put" else "bear call"
    settled = [f for f in fills if f.kind == "settlement" and f.instrument == sell.instrument]
    reason: str | None = None
    closed_ms: int | None = None
    if close is not None:
        closed_ms, reason = close
    elif settled:
        closed_ms, reason = settled[0].ts_ms, SETTLED
    met: bool | None = None
    pnl: Decimal | None = None
    if reason is not None:
        pnl = group.realised - group.fees
        later = [f for f in fills if f.instrument == buy.instrument and f is not buy]
        if not later and buy.instrument in last_mark:  # the long still runs: at its mark
            pnl += buy.amount * (last_mark[buy.instrument] - buy.price)
        if reason == TAKE_PROFIT:
            met = True
        elif reason == STOP_LOSS:
            met = False
        elif reason == TIME_EXIT:
            at_exit = next(f for f in fills if f.ts_ms == closed_ms and f.kind == "trade")
            index = need(at_exit.index_price, "index at the exit")
            met = index > short_strike if side == "bull put" else index < short_strike
        elif reason == SETTLED:
            met = settled[0].price == 0
    return Trade(
        group_id=group.group_id,
        side=side,
        opened_ms=group.opened_ms,
        closed_ms=closed_ms,
        short=sell.instrument,
        long=buy.instrument,
        short_strike=short_strike,
        long_strike=need(long_.strike, long_.name),
        size=sell.amount,
        credit_per_btc=sell.price - buy.price,
        fees=group.fees,
        exit_reason=reason,
        pnl=pnl,
        thesis=group.thesis,
        thesis_met=met,
    )


def thesis_hit_rate(found: Iterable[Trade]) -> tuple[int, int]:
    """(theses met, trades judged): every closed or settled trade once."""
    judged = [t.thesis_met for t in found if t.thesis_met is not None]
    return sum(judged), len(judged)
