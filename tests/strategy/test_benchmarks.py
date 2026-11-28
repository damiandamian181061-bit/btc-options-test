"""The Set B benchmarks (optlab.strategy.benchmarks), through the engine."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, ms_to_datetime
from optlab.risk.limits import load_risk_config
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.engine import Backtest, BacktestResult
from optlab.strategy.base import Strategy, make_strategy
from optlab.strategy.benchmarks import BtcHold, Calendar, Straddle
from optlab.volatility.signals import SignalRow
from tests.strategy.helpers import CONFIGS, FEES, QUALITY, StubSignals, every, row, rules
from tests.strategy.market import EXPIRIES, PERP, START, V1Market, option_name

D = Decimal
H = MS_PER_HOUR
DAY = MS_PER_DAY
DEC4, DEC11, DEC25 = EXPIRIES


def run(strategy: Strategy, market: V1Market) -> BacktestResult:
    cfg = BacktestConfig(
        name="bench", start=ms_to_datetime(market.start), end=ms_to_datetime(market.end),
        strategy=StrategyConfig(name="bench"), risk="benchmark",
    )  # fmt: skip
    return Backtest(cfg, market.build(), strategy=strategy, config_dir=CONFIGS).run()


def hourly(days: float, **kw: Any) -> V1Market:
    return V1Market(end=START + int(days * DAY), step_minutes=60, **kw)


def stub(market: V1Market, make: Callable[[int], SignalRow] | None = None) -> StubSignals:
    return StubSignals(every(market.start, market.end, market.step_minutes),
                       make or (lambda t: row(t)))  # fmt: skip


def test_the_benchmark_risk_limits_are_off_but_margin_stays() -> None:
    risk = load_risk_config(CONFIGS, "benchmark")
    off = (
        risk.max_loss_of_equity, risk.max_open_groups, risk.max_open_per_expiry,
        risk.max_total_loss_of_equity, risk.max_delta_of_equity, risk.max_vega_of_equity,
        risk.daily_loss_limit, risk.kill_switch_drawdown,
    )  # fmt: skip
    assert off == (None,) * 8
    assert risk.margin == load_risk_config(CONFIGS, "v1").margin
    assert risk.starting_equity == D("100000")


def test_btc_hold_buys_the_starting_capital_in_the_perpetual_once() -> None:
    market = hourly(2)
    result = run(BtcHold(D("100000")), market)
    (fill,) = result.fills
    assert (fill.instrument, fill.direction, fill.kind) == (PERP, "buy", "trade")
    # 100,000 / the ask (62,010 + 2.5), floored to the perpetual's 0.001 BTC.
    assert fill.amount == D("1.612")
    assert result.final is not None
    assert result.final.open_groups == 1
    assert result.final.funding == 0  # the mark sits on the index: no funding


def test_btc_hold_keeps_buying_when_the_top_of_book_is_small() -> None:
    def thin(table: str, r: dict[str, Any]) -> dict[str, Any]:
        return {**r, "ask_size": 0.7} if r["instrument_name"] == PERP else r

    result = run(BtcHold(D("100000")), hourly(1, edit=thin))
    assert [f.amount for f in result.fills] == [D("0.7"), D("0.7"), D("0.212")]


def straddle(market: V1Market, **kw: Any) -> Straddle:
    return Straddle(rules(), FEES, QUALITY, signals=stub(market, kw.pop("signals", None)), **kw)


def test_a_long_straddle_buys_at_the_money_up_to_30_days_out() -> None:
    market = hourly(2)
    result = run(straddle(market, direction="long", hedged=False), market)
    call, put = result.fills
    # 4 Dec is 14 days away, 11 Dec 21, 25 Dec 35 (too far): 11 Dec, strike 62,000.
    assert {call.instrument, put.instrument} == {
        option_name(DEC11, 62_000, "call"), option_name(DEC11, 62_000, "put")
    }  # fmt: skip
    assert call.direction == put.direction == "buy"
    assert call.amount == put.amount
    premium = (call.price + put.price) * call.amount + call.fee + put.fee
    assert D("1900") < premium <= D("2000")
    assert len(result.groups) == 1  # one at a time, held


def test_a_straddle_is_replaced_after_it_expires() -> None:
    # On 20 Nov only 4 Dec is 7 to 30 days away; once it settles, 25 Dec is.
    market = V1Market(end=DEC4 + 2 * DAY, step_minutes=240, expiries=(DEC4, DEC25))
    result = run(straddle(market, direction="long", hedged=False), market)
    groups = sorted(result.groups, key=lambda g: g.opened_ms)
    assert [g.exit_reason for g in groups] == ["settled at expiry", ""]
    assert groups[1].opened_ms == DEC4 + 4 * H  # the first minute after the settlement


def test_the_hedged_straddle_keeps_delta_near_zero_each_day() -> None:
    market = hourly(4, spot=lambda t: 62_010.0 + (t - START) / H * 40)
    result = run(straddle(market, direction="long", hedged=True), market)
    perp = [f for f in result.fills if f.instrument == PERP]
    assert perp
    assert {ms_to_datetime(f.ts_ms).hour for f in perp[1:]} == {8}
    first_after_entry = result.fills[0].ts_ms + H
    assert perp[0].ts_ms == first_after_entry
    after = [r for r in result.equity if ms_to_datetime(r.ts_ms).hour == 8
             and r.ts_ms > first_after_entry]  # fmt: skip
    assert after
    assert all(abs(r.delta) < D("0.002") for r in after)


@pytest.mark.parametrize(
    ("iv", "direction"), [(0.50, "sell"), (0.40, "buy"), (0.46, None)]
)  # fmt: skip
def test_iv_against_rv_sells_rich_options_and_buys_cheap_ones(
    iv: float, direction: str | None
) -> None:
    market = hourly(2)
    result = run(
        straddle(market, direction="signal", hedged=True, signals=lambda t: row(t, atm_iv_30d=iv)),
        market,
    )
    options = [f for f in result.fills if f.instrument != PERP]
    if direction is None:
        assert result.fills == []
        return
    assert [f.direction for f in options] == [direction] * 2


def test_the_calendar_sells_the_near_call_and_buys_a_later_one() -> None:
    market = V1Market(end=DEC4 + 2 * DAY, step_minutes=240, start=DEC4 - 10 * DAY - 8 * H)
    result = run(Calendar(rules(), FEES, QUALITY, signals=stub(market)), market)
    sell, buy = result.fills[:2]
    assert (sell.direction, sell.instrument) == ("sell", option_name(DEC4, 62_000, "call"))
    # The first expiry at least 14 days after 4 Dec: 25 Dec.
    assert (buy.direction, buy.instrument) == ("buy", option_name(DEC25, 62_000, "call"))
    debit = (buy.price - sell.price) * buy.amount + buy.fee + sell.fee
    assert D("1900") < debit <= D("2000")
    first = sorted(result.groups, key=lambda g: g.opened_ms)[0]
    assert (first.exit_reason, first.closed_ms) == ("time exit", DEC4 - DAY)


def test_benchmarks_are_made_from_backtest_configs() -> None:
    cfg = str(CONFIGS)
    assert isinstance(make_strategy("btc_hold", {"config_dir": cfg}, 0), BtcHold)
    made = make_strategy("straddle", {"direction": "signal", "hedged": True, "config_dir": cfg}, 0)
    assert isinstance(made, Straddle)
    assert isinstance(make_strategy("calendar", {"config_dir": cfg}, 0), Calendar)
    assert make_strategy("no_trade", {}, 0).name == "no_trade"
