"""The data-quality checks as a decision at t sees them (optlab.market_data.flags).

They are the hourly checks' definitions and thresholds, from data at or before t only. The main
test runs both on the same damaged market and compares them minute by minute.
"""

from decimal import Decimal

import psycopg
import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_MINUTE
from optlab.market_data import flags, quality
from optlab.market_data.flags import future_flags, global_flags, option_flags
from optlab.market_data.view import DatabaseSource, MarketDataView
from optlab.simulator.market import Quote
from tests.market_data.synthetic import OPTIONS, populate, utc_ms
from tests.market_data.test_quality import _damage, config

M = MS_PER_MINUTE
T = utc_ms(2026, 11, 19, 12)
EXPIRY = T + 10 * MS_PER_DAY


def quote(
    bid: str | None = "100", ask: str | None = "105", *, age_s: int = 0, iv: float | None = 0.45,
    mark: str | None = "102",
) -> Quote:  # fmt: skip
    return Quote(
        name="X",
        bid=None if bid is None else Decimal(bid),
        bid_size=Decimal(1),
        ask=None if ask is None else Decimal(ask),
        ask_size=Decimal(1),
        mark=None if mark is None else Decimal(mark),
        index_price=Decimal(90000),
        mark_iv=iv,
        exchange_ts_ms=T - age_s * 1000,
    )


@pytest.mark.parametrize(
    ("q", "previous", "expected"),
    [
        (quote(), 0.45, ()),
        (quote(bid="105", ask="105"), 0.45, ("crossed_book",)),
        (quote(bid="110", ask="105"), 0.45, ("crossed_book",)),
        (quote(bid=None, ask=None), 0.45, ("empty_book",)),
        (quote(bid=None), 0.45, ()),  # one side only is not a data fault (liquidity rule)
        (quote(age_s=120), 0.45, ()),
        (quote(age_s=121), 0.45, ("stale_quote",)),
        (quote(iv=None), 0.45, ("iv_outlier",)),
        (quote(iv=0.049), 0.049, ("iv_outlier",)),
        (quote(iv=5.01), 5.01, ("iv_outlier",)),
        (quote(iv=0.56), 0.45, ("iv_outlier",)),  # up more than 10 points in a minute
        (quote(iv=0.34), 0.45, ("iv_outlier",)),  # or down
        (quote(iv=0.549), 0.45, ()),
        (quote(iv=0.45), None, ()),  # no previous minute: no jump to measure
    ],
)
def test_option_flags_use_the_configured_thresholds(
    q: Quote, previous: float | None, expected: tuple[str, ...]
) -> None:
    assert option_flags(q, EXPIRY, T, previous, config()) == expected


def test_an_iv_jump_close_to_expiry_is_not_flagged() -> None:
    near = T + 1 * MS_PER_DAY  # under iv_jump_min_days (2)
    assert option_flags(quote(iv=0.80), near, T, 0.45, config()) == ()


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        (quote(iv=None), ()),
        (None, ("missing",)),
        (quote(mark=None, iv=None), ("missing",)),
        (quote(bid=None, ask=None, iv=None), ("empty_book",)),
        (quote(bid="106", ask="105", iv=None), ("crossed_book",)),
        (quote(age_s=121, iv=None), ("stale_quote",)),
    ],
)
def test_future_flags(q: Quote | None, expected: tuple[str, ...]) -> None:
    assert future_flags(q, T, config()) == expected


START = utc_ms(2026, 11, 13, 22)
END = utc_ms(2026, 11, 14, 1)


@pytest.mark.db
def test_live_flags_agree_with_the_hourly_checks_minute_by_minute(database_url: str) -> None:
    populate(database_url, START, END)
    _damage(database_url)
    with psycopg.connect(database_url, autocommit=True) as conn:
        results = quality.run_checks(conn, config(), END + 40 * M)
    skip: dict[int, set[str]] = {}
    instrument: dict[tuple[int, str], set[str]] = {}
    for hour in results:
        for f in hour.findings:
            for t in range(f.start_ms, f.end_ms, M):
                if f.scope == "instrument":
                    instrument.setdefault((t, f.subject), set()).add(f.check_name)
                elif f.skip:
                    name = f.check_name + (f":{f.subject}" if f.subject else "")
                    skip.setdefault(t, set()).add(name)
    assert skip
    assert instrument

    source = DatabaseSource(database_url)
    expiry = {o.name: o.expiry_ms for o in OPTIONS}
    try:
        for t in source.snapshot_times(START, END - M):
            view = MarketDataView(source, t)
            assert set(global_flags(view, config())) == skip.get(t, set()), f"minute {t}"
            chain = view.option_chain()
            names = chain.column("instrument_name").to_pylist()
            previous = flags.previous_ivs(view, names, t)
            quotes = flags.quotes_by_name(chain)
            for name in names:
                found = option_flags(quotes[name], expiry[name], t, previous.get(name), config())
                assert set(found) == instrument.get((t, name), set()), f"{name} at {t}"
    finally:
        source.close()


@pytest.mark.db
def test_a_missing_minute_is_flagged(database_url: str) -> None:
    populate(database_url, START, START + 20 * M)
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(
            "DELETE FROM option_quotes WHERE ts = to_timestamp(%s)", ((START + 10 * M) / 1000,)
        )
    source = DatabaseSource(database_url)
    try:
        view = MarketDataView(source, START + 10 * M)
        assert global_flags(view, config()) == ("missing_snapshot",)
    finally:
        source.close()
