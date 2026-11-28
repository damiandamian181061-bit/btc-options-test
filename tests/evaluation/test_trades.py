"""The trade list and whether each thesis was met (optlab.evaluation.trades).

Thesis rule PROPOSED 28 Nov 2026 (waiting for Damian): met for a take profit; not met for a
stop; for a time exit, met if BTC is still on the safe side of the short strike at the exit;
at expiry, met if the short leg expires worthless.
"""

from decimal import Decimal

import pytest

from optlab.evaluation.trades import Trade, thesis_hit_rate, trades
from optlab.simulator.engine import BacktestResult
from optlab.simulator.market import InstrumentCache, InstrumentInfo
from optlab.strategy.rules import Side
from tests.backtest.market import MemorySource
from tests.strategy.helpers import row
from tests.strategy.market import EXPIRIES, START, V1Market, option_name
from tests.strategy.test_v1 import DAY, DEC4, H, falling, hourly, run

D = Decimal


def infos(source: MemorySource, ts: int = START) -> dict[str, InstrumentInfo]:
    return InstrumentCache().get(source.instruments(ts + 40 * DAY))


def listed(market: V1Market, result: BacktestResult) -> list[Trade]:
    return trades(result, infos(market.build()))


def test_a_take_profit_trade() -> None:
    calm = START + DAY + 5 * H
    market = hourly(3, iv=lambda t, e: 0.60 if t < calm else 0.30)
    result, _ = run(market)
    first = listed(market, result)[0]
    assert (first.side, first.exit_reason, first.thesis_met) == ("bull put", "take profit", True)
    assert first.closed_ms == calm
    assert first.pnl is not None
    assert first.pnl > 0
    opens = [f for f in result.fills if f.group_id == first.group_id and f.ts_ms == first.opened_ms]
    sell = next(f for f in opens if f.direction == "sell")
    buy = next(f for f in opens if f.direction == "buy")
    assert first.short == sell.instrument
    assert first.long == buy.instrument
    assert first.size == sell.amount
    assert first.credit_per_btc == sell.price - buy.price
    assert first.short_strike > first.long_strike
    group = next(g for g in result.groups if g.group_id == first.group_id)
    assert first.pnl == group.realised - group.fees
    assert first.fees == group.fees


def test_a_stop_loss_misses_its_thesis() -> None:
    crash = START + DAY + 5 * H
    market = hourly(3, spot=falling(crash, 55_000.0))
    result, _ = run(market, signals=lambda t: row(t, index=market.spot(t), average=40_000.0),
                    variant={"shock_filter": False})  # fmt: skip
    stopped = [t for t in listed(market, result) if t.exit_reason == "stop loss"]
    assert stopped
    assert all(t.thesis_met is False and (t.pnl or 0) < 0 for t in stopped)


@pytest.mark.parametrize(("spot", "met"), [(62_000.0, True), (50_000.0, False)])
def test_a_time_exit_is_judged_by_the_index_at_the_exit(spot: float, met: bool) -> None:
    market = V1Market(end=DEC4 + 6 * H, step_minutes=240, expiries=(DEC4,),
                      spot=lambda t: 62_010.0 if t < DEC4 - 2 * DAY else spot + 1)  # fmt: skip
    result, _ = run(market, variant={"take_profit": False, "stop_loss": False},
                    start=DEC4 - 8 * DAY,
                    rule_updates={"exit_protection": "none"})  # fmt: skip
    found = listed(market, result)
    assert found
    assert {(t.exit_reason, t.thesis_met) for t in found} == {("time exit", met)}
    assert all(t.closed_ms == DEC4 - DAY for t in found)


@pytest.mark.parametrize(("delivery", "met"), [(61_000.0, True), (50_000.0, False)])
def test_an_expiry_is_judged_by_the_short_leg(delivery: float, met: bool) -> None:
    market = V1Market(end=DEC4 + 6 * H, step_minutes=240, expiries=(DEC4,),
                      delivery={DEC4: delivery})  # fmt: skip
    result, _ = run(market, variant={"take_profit": False, "stop_loss": False,
                                     "time_exit": False}, start=DEC4 - 8 * DAY)  # fmt: skip
    found = listed(market, result)
    assert found
    assert {(t.exit_reason, t.thesis_met) for t in found} == {("settled at expiry", met)}


def test_open_trades_are_not_judged() -> None:
    market = hourly(2)
    result, _ = run(market)
    found = listed(market, result)
    assert found
    assert {(t.exit_reason, t.closed_ms, t.thesis_met, t.pnl) for t in found} == {
        (None, None, None, None)
    }
    assert thesis_hit_rate(found) == (0, 0)


def test_the_hit_rate_counts_closed_trades() -> None:
    def trade(met: bool | None, closed: int | None) -> Trade:
        side: Side = "bull put"
        return Trade("g", side, 0, closed, option_name(EXPIRIES[0], 57_000, "put"), "L", D(57_000),
                     D(55_000), D(1), D(500), D(40), None, None, "", met)  # fmt: skip

    found = [trade(True, 1), trade(False, 2), trade(True, 3), trade(None, None)]
    assert thesis_hit_rate(found) == (2, 3)
