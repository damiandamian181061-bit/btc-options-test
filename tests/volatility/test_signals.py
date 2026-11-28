"""The per-minute signals the strategies decide on (optlab.volatility.signals)."""

import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, MS_PER_MINUTE
from optlab.domain.market import Book
from optlab.market_data.quality import load_quality_config
from optlab.volatility.realised import CloseSource, DailyClose
from optlab.volatility.signals import (
    SignalSpec,
    SignalStore,
    atm_ivs,
    average_close,
    daily_closes,
    load_rows,
    save_rows,
)
from optlab.volatility.surface import Bucket, build_surface
from optlab.volatility.worker import load_closes
from tests.conftest import REPO_ROOT
from tests.strategy.market import START, V1Market
from tests.volatility.helpers import T0, make_chain, make_futures

QUALITY = load_quality_config(REPO_ROOT / "configs")
M = MS_PER_MINUTE


@pytest.mark.parametrize(
    "days",
    [
        (2.0, 9.0, 37.0, 65.0),  # 30 days between two expiries
        (0.2, 12.0, 23.0),  # nothing past 30 days: flat from the last
        (44.0, 79.0),  # nothing before 30 days: flat from the first
        (30.0, 58.0),  # an expiry exactly at the tenor
        (0.3, 31.0),  # the near expiry is too close to count
    ],
)
def test_the_fast_atm_iv_is_the_surfaces_atm_iv(days: tuple[float, ...]) -> None:
    chain = make_chain(days=days, forwards=[65_000.0 + 40 * d for d in days])
    futures = make_futures(chain)
    surface = build_surface(chain, futures, Book.LINEAR, T0, index_price=65_000.0)
    fast = atm_ivs(chain, futures, Book.LINEAR, T0, 65_000.0, (7, 30))
    for tenor in (7, 30):
        assert fast[tenor] == surface.iv(tenor, Bucket.ATM), tenor


def test_an_expiry_that_cannot_be_fitted_is_passed_over() -> None:
    chain = make_chain(days=(9.0, 23.0, 37.0))
    futures = make_futures(chain)
    # Leave the 37-day expiry three quotes: too few to fit, so 30 days has nothing above it.
    expiry = sorted(chain["expiry_ms"].unique())[2]
    thin = chain[(chain["expiry_ms"] != expiry) | chain["strike"].isin([64_000, 65_000, 66_000])]
    surface = build_surface(thin, futures, Book.LINEAR, T0, index_price=65_000.0)
    fast = atm_ivs(thin, futures, Book.LINEAR, T0, 65_000.0, (30,))
    assert fast[30] == surface.iv(30, Bucket.ATM)
    assert fast[30] is not None


def test_no_chain_no_iv() -> None:
    chain = make_chain(days=(9.0,)).iloc[0:0]
    assert atm_ivs(chain, make_futures(make_chain()), Book.LINEAR, T0, 65_000.0, (30,)) == {
        30: None
    }


def test_daily_closes_are_the_surface_workers_closes() -> None:
    market = V1Market(end=START + 3 * MS_PER_DAY, step_minutes=60,
                      spot=lambda t: 62_000.0 + (t - START) / MS_PER_HOUR)  # fmt: skip
    source = market.build()
    for t in (START + 3 * MS_PER_HOUR, START + MS_PER_DAY + 8 * MS_PER_HOUR,
              START + 2 * MS_PER_DAY + 23 * MS_PER_HOUR):  # fmt: skip
        mine = daily_closes(source, t, days=31)
        theirs = load_closes(source, t, (Book.LINEAR,))[Book.LINEAR]
        assert mine == theirs, t
    assert {c.source for c in mine} == {CloseSource.INDEX, CloseSource.DELIVERY}


def _closes(*prices: float, gap_after: int | None = None) -> list[DailyClose]:
    first = date(2026, 10, 1)
    out = []
    for i, p in enumerate(prices):
        shift = 1 if gap_after is not None and i > gap_after else 0
        out.append(DailyClose(first + timedelta(days=i + shift), p, CloseSource.DELIVERY))
    return out


def test_the_average_is_the_mean_of_the_last_n_consecutive_daily_closes() -> None:
    closes = _closes(*range(1, 31))
    assert average_close(closes, 20) == sum(range(11, 31)) / 20
    assert average_close(closes[:19], 20) is None
    assert average_close(_closes(*range(1, 31), gap_after=25), 20) is None
    assert average_close(_closes(*range(1, 31), gap_after=5), 20) == sum(range(11, 31)) / 20


def test_a_row_on_the_made_up_market() -> None:
    market = V1Market(end=START + 10 * M)
    store = SignalStore(market.build(), QUALITY)
    row = store.at(START + 5 * M)
    assert row.index == market.spot(START + 5 * M)
    assert row.atm_iv_30d == pytest.approx(0.60, abs=2e-3)
    assert row.atm_iv_7d == pytest.approx(0.60, abs=2e-3)
    assert row.rv_30d == pytest.approx(0.45, rel=1e-4)
    assert row.rv_30d_delivery == 31
    twenty = [market.close_for(n) for n in range(1, 21)]
    assert row.average == pytest.approx(sum(twenty) / 20, abs=0.01)
    assert row.flags == ()
    assert row.ts_ms == START + 5 * M


def test_a_row_flags_bad_data_and_never_looks_ahead() -> None:
    cut = START + 10 * M

    def scramble(table: str, r: dict[str, Any]) -> dict[str, Any] | None:
        if r["ts_ms"] == START + 3 * M and r["instrument_name"] == "btc_usdc":
            return None  # the index is missing for one minute
        if r["ts_ms"] <= cut:
            return r
        out = dict(r)
        for k in ("bid", "ask", "mark_price", "index_price", "underlying_price"):
            if out.get(k) is not None:
                out[k] = out[k] * 1.2
        return out

    def only_gap(table: str, r: dict[str, Any]) -> dict[str, Any] | None:
        return None if (r["ts_ms"] == START + 3 * M and r["instrument_name"] == "btc_usdc") else r

    end = START + 20 * M
    a = SignalStore(V1Market(end=end, edit=only_gap).build(), QUALITY)
    b = SignalStore(V1Market(end=end, edit=scramble).build(), QUALITY)
    assert a.at(START + 3 * M).flags == ("stale_index:btc_usdc",)
    assert a.at(START + 3 * M).index is None
    for t in (START, START + 3 * M, cut):
        assert a.at(t) == b.at(t)
    assert a.at(cut + M) != b.at(cut + M)


def test_minutes_and_rows_up_to_a_time() -> None:
    store = SignalStore(V1Market(end=START + 30 * M, step_minutes=5).build(), QUALITY)
    assert store.minutes(START + 4 * M, START + 17 * M) == [START + 5 * M, START + 10 * M,
                                                            START + 15 * M]  # fmt: skip


def test_rows_round_trip_through_the_cache(tmp_path: Path) -> None:
    store = SignalStore(V1Market(end=START + 3 * M).build(), QUALITY, SignalSpec())
    rows = [store.at(START + i * M) for i in range(3)]
    rows.append(
        rows[0].__class__(START + 3 * M, None, None, None, None, 0, None, None,
                          ("missing_snapshot", "partial_snapshot"))
    )  # fmt: skip
    path = tmp_path / "rows.parquet"
    save_rows(path, rows)
    assert load_rows(path) == {r.ts_ms: r for r in rows}
    assert all(r.atm_iv_30d is None or math.isfinite(r.atm_iv_30d) for r in rows)
    preloaded = SignalStore(V1Market(end=START + M).build(), QUALITY, rows=load_rows(path))
    assert preloaded.at(START + 3 * M) == rows[3]  # served from the cache, not recomputed
