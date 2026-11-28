"""The v1 strategy inside the backtest engine: filters, pace, sizing, exits and variants."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, ms_to_datetime
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.engine import Backtest, BacktestResult
from optlab.simulator.records import GroupRecord
from optlab.strategy.base import make_strategy
from optlab.strategy.v1 import V1Strategy, V1Variant
from optlab.volatility.signals import SignalRow, SignalStore
from tests.backtest.market import MemorySource
from tests.strategy.helpers import CONFIGS, FEES, QUALITY, StubSignals, every, row, rules
from tests.strategy.market import EXPIRIES, SPOT, START, V1Market

D = Decimal
H = MS_PER_HOUR
DAY = MS_PER_DAY
DEC4 = EXPIRIES[0]


def run(
    market: V1Market,
    *,
    signals: Callable[[int], SignalRow] | None = None,
    variant: dict[str, Any] | None = None,
    start: int = START + DAY,
    seed: int = 1,
    events: tuple[int, ...] = (),
    source: MemorySource | None = None,
    rule_updates: dict[str, Any] | None = None,
) -> tuple[BacktestResult, V1Strategy]:
    source = source or market.build()
    times = every(market.start, market.end, market.step_minutes)
    make = signals or (lambda t: row(t, index=market.spot(t)))
    strategy = V1Strategy(
        rules(**(rule_updates or {})), V1Variant(**(variant or {})), FEES, QUALITY,
        signals=StubSignals(times, make), seed=seed, events=events,
    )  # fmt: skip
    cfg = BacktestConfig(
        name="v1", start=ms_to_datetime(start), end=ms_to_datetime(market.end),
        strategy=StrategyConfig(name="v1"), seed=seed,
    )  # fmt: skip
    return Backtest(cfg, source, strategy=strategy, config_dir=CONFIGS).run(), strategy


def hourly(days: float, **kw: Any) -> V1Market:
    return V1Market(end=START + int(days * DAY), step_minutes=60, **kw)


def entries(result: BacktestResult) -> list[GroupRecord]:
    return sorted(result.groups, key=lambda g: g.opened_ms)


def sides(result: BacktestResult) -> list[str]:
    out = []
    for g in entries(result):
        legs = {o.instrument for o in result.orders if o.group_id == g.group_id}
        (kind,) = {name[-1] for name in legs}
        out.append("bull put" if kind == "P" else "bear call")
    return out


def test_an_uptrend_sells_bull_put_spreads_two_a_day() -> None:
    result, strategy = run(hourly(4))
    groups = entries(result)
    assert sides(result) == ["bull put"] * len(groups)
    assert [o.status for o in result.orders if o.intent == "open"] == ["filled"] * 2 * len(groups)
    first = groups[0]
    assert first.opened_ms == START + DAY
    assert first.reason == "v1 entry: bull put"
    assert "BTC stays above " in first.thesis
    assert "buy back at half the credit" in first.thesis
    per_day: dict[int, int] = {}
    for g in groups:
        per_day[g.opened_ms // DAY] = per_day.get(g.opened_ms // DAY, 0) + 1
    assert max(per_day.values()) == 2
    # Never the same two strikes twice while one is open.
    open_pairs: list[frozenset[str]] = []
    for g in groups:
        pair = frozenset(o.instrument for o in result.orders if o.group_id == g.group_id)
        assert pair not in open_pairs
        open_pairs.append(pair)
    assert strategy.blocked["entered"] == len(groups)
    assert not [e for e in result.risk_events if e.action == "rejected"]


def test_each_spread_risks_at_most_2_percent() -> None:
    result, _ = run(hourly(2))
    row_after = next(r for r in result.equity if r.open_groups == 1)
    assert row_after.max_loss is not None
    assert D("1900") < row_after.max_loss <= D("0.02") * D("100000")


# This flat made-up smile pays bear call spreads less than 20% of the width, so the tests that
# need them use a 10% minimum.
CALLS_PAY = {"min_credit_of_width": D("0.10")}


def test_a_downtrend_sells_bear_call_spreads() -> None:
    result, _ = run(hourly(2), signals=lambda t: row(t, average=70_000.0), rule_updates=CALLS_PAY)
    assert sides(result)
    assert set(sides(result)) == {"bear call"}


@pytest.mark.parametrize(
    ("signals", "reason"),
    [
        (lambda t: row(t, atm_iv_30d=0.47), "volatility"),
        (lambda t: row(t, average=62_010.0, index=62_010.0), "trend"),
        (lambda t: row(t, flags=("partial_snapshot",)), "data flags"),
        (lambda t: row(t, rv_30d=None), "no signals"),
        (lambda t: row(t, index=62_010.0 if t < START + DAY else 69_000.0), "shock"),
    ],
)
def test_each_filter_stops_entries_and_is_counted(
    signals: Callable[[int], SignalRow], reason: str
) -> None:
    result, strategy = run(hourly(2), signals=signals)
    assert result.groups == []
    assert strategy.blocked[reason] == 24


def test_without_the_volatility_filter_the_same_day_trades() -> None:
    result, _ = run(hourly(2), signals=lambda t: row(t, atm_iv_30d=0.47),
                    variant={"vol_filter": False})  # fmt: skip
    assert result.groups


def test_the_event_variant_stands_aside_for_24_hours() -> None:
    event = START + DAY + 30 * H
    result, strategy = run(hourly(3), variant={"event_skip": True}, events=(event,))
    times = [g.opened_ms for g in entries(result)]
    assert not [t for t in times if event - DAY <= t < event]
    assert [t for t in times if t >= event]
    assert strategy.blocked["event"] > 0
    base, _ = run(hourly(3), events=(event,))
    assert [g for g in base.groups if event - DAY <= g.opened_ms < event]


def falling(after: int, to: float) -> Callable[[int], float]:
    return lambda t: (SPOT + 10 + (t // H) % 3) if t < after else to + (t // H) % 3


def test_a_stop_loss_closes_the_spread_and_pauses_that_side_for_a_day() -> None:
    crash = START + DAY + 5 * H
    market = hourly(4, spot=falling(crash, 55_000.0))

    def signals(t: int) -> SignalRow:
        return row(t, index=market.spot(t), average=40_000.0)  # still an uptrend

    result, strategy = run(market, signals=signals, variant={"shock_filter": False})
    stopped = [g for g in result.groups if g.exit_reason == "stop loss"]
    assert stopped
    first_stop = min(g.closed_ms or 0 for g in stopped)
    assert first_stop == crash
    reopened = [g.opened_ms for g in result.groups if g.opened_ms >= crash]
    assert reopened
    assert min(reopened) >= max(g.closed_ms or 0 for g in stopped) + DAY
    assert strategy.blocked["cooldown"] > 0


def _blown_out_quotes(at: int, ask_times: float = 3.0) -> V1Market:
    """At one minute the puts' asks jump (a market just reopened), marks unchanged."""

    def edit(table: str, r: dict[str, Any]) -> dict[str, Any]:
        if r["ts_ms"] == at and str(r["instrument_name"]).endswith("-P") and r.get("ask"):
            return {**r, "ask": r["ask"] * ask_times}
        return r

    return hourly(2, edit=edit)


@pytest.mark.parametrize(
    ("protection", "stopped"), [("mark_stop", False), ("liquid_quotes", False), ("none", True)]
)
def test_a_wide_quote_alone_triggers_a_stop_only_without_protection(
    protection: str, stopped: bool
) -> None:
    """Seen on 20 Nov 2026 21:34: asks far above the mark just after Deribit unlocked."""
    at = START + DAY + 5 * H
    result, _ = run(_blown_out_quotes(at), rule_updates={"exit_protection": protection})
    stops = [o for o in result.orders if o.reason == "stop loss"]
    assert bool(stops) is stopped
    if stopped:
        assert {o.ts_ms for o in stops} == {at}


def test_with_the_mark_stop_no_exit_pays_more_than_the_width() -> None:
    crash = START + DAY + 5 * H

    def edit(table: str, r: dict[str, Any]) -> dict[str, Any]:
        # From the crash, puts at 57,000 and above are offered far above any value.
        name = str(r["instrument_name"])
        if r["ts_ms"] >= crash and name.endswith("-P") and float(name.split("-")[-2]) >= 57_000:
            return {**r, "ask": (r["ask"] or 0) + 9_000.0}
        return r

    market = hourly(3, spot=falling(crash, 55_000.0), edit=edit)

    def signals(t: int) -> SignalRow:
        return row(t, index=market.spot(t), average=40_000.0)

    capped, _ = run(market, signals=signals, variant={"shock_filter": False})
    assert not [o for o in capped.orders if o.intent == "close" and o.ts_ms >= crash]
    literal, _ = run(
        market,
        signals=signals,
        variant={"shock_filter": False},
        rule_updates={"exit_protection": "none"},
    )
    assert [o for o in literal.orders if o.reason == "stop loss"]


def test_take_profit_when_the_spread_halves() -> None:
    calm = START + DAY + 5 * H
    market = hourly(3, iv=lambda t, e: 0.60 if t < calm else 0.30)
    result, _ = run(market)
    first = entries(result)[0]
    assert (first.exit_reason, first.closed_ms) == ("take profit", calm)
    assert first.realised > 0


def test_the_time_exit_closes_24_hours_before_expiry() -> None:
    market = V1Market(end=DEC4 + 6 * H, step_minutes=240, expiries=(DEC4,))
    result, _ = run(market, variant={"take_profit": False, "stop_loss": False},
                    start=DEC4 - 8 * DAY)  # fmt: skip
    assert result.groups
    closes = [o for o in result.orders if o.intent == "close" and o.leg == 0]
    assert {(o.group_id, o.reason, o.ts_ms) for o in closes} == {
        (g.group_id, "time exit", DEC4 - DAY) for g in result.groups
    }
    assert max(g.opened_ms for g in result.groups) <= DEC4 - 7 * DAY


def _no_long_bids_after(when: int) -> V1Market:
    def edit(table: str, r: dict[str, Any]) -> dict[str, Any]:
        name = str(r["instrument_name"])
        far = name.endswith("-P") and r["ts_ms"] >= when and float(name.split("-")[-2]) <= 57_000
        return {**r, "bid": None, "bid_size": 0.0} if far else r

    return V1Market(end=DEC4 + 6 * H, step_minutes=240, expiries=(DEC4,), edit=edit)


@pytest.mark.parametrize("alone", [True, False])
def test_an_exit_whose_long_leg_has_no_bid(alone: bool) -> None:
    """Near expiry the far leg often has no buyer. Proposed rule: buy back the short alone and
    let the long expire; without it the spread cannot be closed."""
    market = _no_long_bids_after(DEC4 - 2 * DAY)
    result, _ = run(
        market, variant={"take_profit": False, "stop_loss": False}, start=DEC4 - 8 * DAY,
        rule_updates={"close_short_alone_when_long_unbid": alone},
    )  # fmt: skip
    closes = [o for o in result.orders if o.intent == "close"]
    if not alone:
        assert closes == []
        assert {g.exit_reason for g in result.groups} == {"settled at expiry"}
        return
    assert closes
    assert {(o.direction, o.reason, o.status) for o in closes} == {("buy", "time exit", "filled")}
    assert {o.ts_ms for o in closes} == {DEC4 - DAY}
    # One order per spread: the short only. The long stays until it expires worthless.
    assert len(closes) == len(result.groups)
    settled = [f for f in result.fills if f.kind == "settlement"]
    assert settled
    assert {(f.direction, f.price, f.fee) for f in settled} == {("sell", D(0), D(0))}


def test_a_stop_on_the_short_alone_still_pauses_that_side() -> None:
    crash = START + DAY + 5 * H

    def edit(table: str, r: dict[str, Any]) -> dict[str, Any]:
        name = str(r["instrument_name"])
        if name.endswith("-P") and r["ts_ms"] >= crash and float(name.split("-")[-2]) <= 56_000:
            return {**r, "bid": None, "bid_size": 0.0}
        return r

    market = hourly(4, spot=falling(crash, 58_000.0), edit=edit)

    def signals(t: int) -> SignalRow:
        return row(t, index=market.spot(t), average=40_000.0)

    # Judged on bid/ask here: with a drop this small the mark has not yet doubled.
    result, strategy = run(market, signals=signals, variant={"shock_filter": False},
                           rule_updates={"exit_protection": "none"})  # fmt: skip
    stops = [o for o in result.orders if o.reason == "stop loss"]
    assert stops
    first = min(o.ts_ms for o in stops)
    assert not [g for g in result.groups if first <= g.opened_ms < first + DAY]
    assert strategy.blocked["cooldown"] > 0


def test_holding_to_expiry_settles_every_spread() -> None:
    market = V1Market(end=DEC4 + 6 * H, step_minutes=240, expiries=(DEC4,))
    result, _ = run(market, variant={"take_profit": False, "stop_loss": False,
                                     "time_exit": False}, start=DEC4 - 8 * DAY)  # fmt: skip
    assert result.groups
    assert {g.exit_reason for g in result.groups} == {"settled at expiry"}


def test_selling_both_sides_opens_one_spread_each_way_together() -> None:
    result, _ = run(hourly(2), variant={"sides": "both"}, rule_updates=CALLS_PAY)
    first_two = entries(result)[:2]
    assert {g.opened_ms for g in first_two} == {START + DAY}
    assert sorted(sides(result)[:2]) == ["bear call", "bull put"]
    assert len([g for g in result.groups if g.opened_ms < START + 2 * DAY]) == 2


def test_random_selection_is_repeatable_by_seed() -> None:
    market = hourly(3)
    source = market.build()
    picks = []
    for seed in (1, 1, 2, 3, 4):
        result, _ = run(market, variant={"selector": "random"}, seed=seed, source=source)
        picks.append(result.result_hash)
    assert picks[0] == picks[1]
    assert len(set(picks)) > 1


def test_the_whole_strategy_never_looks_ahead() -> None:
    cut = START + DAY + 6 * H

    def scramble(table: str, r: dict[str, Any]) -> dict[str, Any] | None:
        if r["ts_ms"] <= cut:
            return r
        if r["ts_ms"] % H == 0:
            return None
        out = dict(r)
        for k in ("bid", "ask", "mark_price", "index_price", "underlying_price"):
            if out.get(k) is not None:
                out[k] = out[k] * 0.93
        if out.get("mark_iv") is not None:
            out["mark_iv"] = out["mark_iv"] * 0.7
        return out

    results = []
    for edit in (None, scramble):
        market = V1Market(end=START + DAY + 12 * H, step_minutes=15, edit=edit,
                          close_level=61_500.0)  # fmt: skip
        source = market.build()
        store = SignalStore(source, QUALITY)
        strategy = V1Strategy(rules(), V1Variant(), FEES, QUALITY, signals=store)
        cfg = BacktestConfig(
            name="v1", start=datetime(2026, 11, 21, tzinfo=UTC),
            end=datetime(2026, 11, 21, tzinfo=UTC) + timedelta(hours=12),
            strategy=StrategyConfig(name="v1"),
        )  # fmt: skip
        results.append(Backtest(cfg, source, strategy=strategy, config_dir=CONFIGS).run())
    a, b = results
    assert [g for g in a.groups if g.opened_ms <= cut], "it traded before the cut"
    for section, rows in a.sections().items():
        if section == "groups":
            continue
        other = b.sections()[section]
        assert [r for r in rows if r.ts_ms <= cut] == [  # type: ignore[attr-defined]
            r
            for r in other
            if r.ts_ms <= cut  # type: ignore[attr-defined]
        ], section
    assert a.result_hash != b.result_hash


def test_the_v1_strategy_can_be_made_from_a_backtest_config() -> None:
    strategy = make_strategy("v1", {"variant": {"sides": "both"}, "config_dir": str(CONFIGS)}, 3)
    assert isinstance(strategy, V1Strategy)
    assert strategy.variant.sides == "both"
    with pytest.raises(ValueError, match="no_such"):
        make_strategy("v1", {"variant": {"no_such": 1}, "config_dir": str(CONFIGS)}, 3)
