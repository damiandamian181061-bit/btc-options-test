"""The v1 market filters and exits (optlab.strategy.filters, optlab.strategy.exits)."""

from collections.abc import Callable
from decimal import Decimal

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, MS_PER_MINUTE
from optlab.simulator.market import Quote
from optlab.strategy.exits import buyback_price, exit_reason
from optlab.strategy.filters import ShockFilter, event_block, trend_side, volatility_ok
from optlab.volatility.signals import SignalRow
from tests.strategy.helpers import StubSignals, every, row, rules
from tests.strategy.market import START

D = Decimal
M = MS_PER_MINUTE
H = MS_PER_HOUR


@pytest.mark.parametrize(
    ("iv", "rv", "ok"),
    [(0.48, 0.45, True), (0.4801, 0.45, True), (0.479, 0.45, False), (0.40, 0.45, False),
     (None, 0.45, False), (0.60, None, False)],
)  # fmt: skip
def test_implied_vol_must_be_3_points_over_realised(
    iv: float | None, rv: float | None, ok: bool
) -> None:
    assert volatility_ok(row(START, atm_iv_30d=iv, rv_30d=rv), rules()) is ok


def test_the_trend_picks_the_side() -> None:
    assert trend_side(row(START, index=62_000.0, average=61_999.0)) == "bull put"
    assert trend_side(row(START, index=61_000.0, average=61_999.0)) == "bear call"
    assert trend_side(row(START, index=61_999.0, average=61_999.0)) is None
    assert trend_side(row(START, average=None)) is None
    assert trend_side(row(START, index=None)) is None


def test_no_entries_in_the_24_hours_before_an_event() -> None:
    event = START + 2 * MS_PER_DAY
    assert not event_block(event - 24 * H - M, (event,), 24)
    assert event_block(event - 24 * H, (event,), 24)
    assert event_block(event - M, (event,), 24)
    assert not event_block(event, (event,), 24)  # the announcement itself is out


def shock(make: Callable[[int], SignalRow], until: int, step: int = 15) -> list[bool]:
    """Whether entries are blocked at each minute from a day after the start to ``until``."""
    times = every(START, until, step)
    filt = ShockFilter(rules(), StubSignals(times, make))
    return [filt.blocked(t) for t in times if t >= START + MS_PER_DAY]


def moved(at: int, *, index: float = 62_010.0, iv: float = 0.60) -> Callable[[int], SignalRow]:
    return lambda t: row(t, index=index, atm_iv_30d=iv) if t >= at else row(t)


def test_a_calm_market_blocks_nothing() -> None:
    assert not any(shock(lambda t: row(t), START + 3 * MS_PER_DAY))


@pytest.mark.parametrize(
    ("index", "iv", "is_shock"),
    [
        (62_010.0 * 1.081, 0.60, True),  # up 8.1% in a day
        (62_010.0 * 0.919, 0.60, True),  # down 8.1%
        (62_010.0 * 1.079, 0.60, False),
        (62_010.0, 0.701, True),  # implied vol up 10.1 points
        (62_010.0, 0.699, False),
        (62_010.0, 0.45, False),  # a fall in implied vol is not a shock
    ],
)
def test_a_shock_is_8_percent_or_10_vol_points_in_24_hours(
    index: float, iv: float, is_shock: bool
) -> None:
    at = START + 30 * H
    assert any(shock(moved(at, index=index, iv=iv), START + 40 * H)) is is_shock


def test_the_pause_lasts_24_hours_from_the_last_minute_the_shock_held() -> None:
    at = START + 30 * H
    blocked = shock(moved(at, index=70_000.0), START + 4 * MS_PER_DAY)
    times = every(START + MS_PER_DAY, START + 4 * MS_PER_DAY, 15)
    on = [t for t, b in zip(times, blocked, strict=True) if b]
    assert on[0] == at
    # The jump shows against the price 24 h before until 23 h 45 after it (the last such
    # minute); the pause then lasts 24 h, so the last blocked minute is 47 h 30 after the jump.
    assert on == every(at, at + 48 * H - 30 * M + 1, 15)


def test_without_data_24_hours_earlier_no_entry() -> None:
    times = [t for t in every(START, START + 2 * MS_PER_DAY, 15)
             if not START + 2 * H <= t < START + 5 * H]  # fmt: skip
    filt = ShockFilter(rules(), StubSignals(times, lambda t: row(t)))
    assert filt.blocked(START + 2 * H)  # the first day has nothing to compare with
    assert not filt.blocked(START + 24 * H)
    assert not filt.blocked(START + 26 * H + 45 * M)  # reference within the hour (01:45)
    assert filt.blocked(START + 28 * H)  # 24 h earlier fell in a 3-hour gap


def test_flagged_minutes_are_not_used_to_find_or_measure_a_shock() -> None:
    def make(t: int) -> SignalRow:
        if t == START + 30 * H:
            return row(t, index=99_000.0, flags=("stale_index:btc_usdc",))
        return row(t)

    assert not any(shock(make, START + 40 * H))


def quote(bid: str | None, ask: str | None, *, age_s: int = 0, state: str = "open") -> Quote:
    return Quote(
        name="X",
        bid=None if bid is None else D(bid),
        bid_size=D(1),
        ask=None if ask is None else D(ask),
        ask_size=D(1),
        mark=D("100"),
        index_price=D(62_000),
        exchange_ts_ms=START - age_s * 1000,
        state=state,
    )


def test_buying_back_costs_the_shorts_ask_less_the_longs_bid() -> None:
    price, why = buyback_price(quote("295", "300"), quote("90", "95"), START, 120)
    assert (price, why) == (D("210"), "")


def test_a_long_leg_nobody_bids_for_leaves_only_the_short_to_buy_back() -> None:
    for long_ in (quote(None, "5"), quote(None, None)):
        price, why = buyback_price(quote("295", "300"), long_, START, 120, short_alone=True)
        assert (price, why) == (D("300"), "")
    price, why = buyback_price(quote("295", "300"), quote(None, "5"), START, 120)
    assert price is None
    assert "no bid" in why


@pytest.mark.parametrize(
    ("short", "long_"),
    [
        (None, quote("90", "95")),
        (quote("295", None), quote("90", "95")),
        (quote("295", "300"), quote(None, "95")),
        (quote("295", "300"), quote(None, "95", state="locked")),
        (quote("295", "300", age_s=120), quote("90", "95")),
        (quote("295", "300"), quote("90", "95", state="locked")),
        (quote("301", "300"), quote("90", "95")),
    ],
)
def test_no_exit_price_from_quotes_that_could_not_fill(
    short: Quote | None, long_: Quote | None
) -> None:
    price, why = buyback_price(short, long_, START, 120)
    assert price is None
    assert why


EXPIRY = START + 10 * MS_PER_DAY


@pytest.mark.parametrize(
    ("t", "buyback", "expected"),
    [
        (START, "200", None),  # credit 300: halfway is 150, the stop 600
        (START, "150", "take profit"),
        (START, "150.5", None),
        (START, "600", "stop loss"),
        (START, "599.5", None),
        (START, None, None),
        (EXPIRY - 24 * H - M, "200", None),
        (EXPIRY - 24 * H, "200", "time exit"),
        (EXPIRY - 24 * H, None, "time exit"),
        (EXPIRY - 2 * H, "100", "take profit"),
        (EXPIRY - 2 * H, "700", "stop loss"),
    ],
)
def test_take_profit_stop_and_time_exit(t: int, buyback: str | None, expected: str | None) -> None:
    price = None if buyback is None else D(buyback)
    assert exit_reason(t, EXPIRY, D("300"), price, rules()) == expected


@pytest.mark.parametrize(
    ("buyback", "stop_value", "expected"),
    [
        ("900", "400", None),  # a wide quote alone: the mark says the spread hasn't doubled
        ("900", "600", "stop loss"),
        ("900", None, None),  # no mark: no stop this minute
        ("150", "700", "take profit"),  # the take profit is always on the executable price
    ],
)
def test_the_stop_can_be_judged_on_another_value(
    buyback: str, stop_value: str | None, expected: str | None
) -> None:
    value = None if stop_value is None else D(stop_value)
    got = exit_reason(START, EXPIRY, D("300"), D(buyback), rules(), stop_value=value,
                      stop_on_value=True)  # fmt: skip
    assert got == expected


def test_each_exit_can_be_switched_off() -> None:
    for price in ("10", "900"):
        got = exit_reason(
            EXPIRY - H, EXPIRY, D("300"), D(price), rules(),
            take_profit=False, stop_loss=False, time_exit=False,
        )  # fmt: skip
        assert got is None
    assert exit_reason(EXPIRY - H, EXPIRY, D("300"), D("10"), rules(), take_profit=False) == (
        "time exit"
    )
