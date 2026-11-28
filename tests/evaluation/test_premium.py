"""H1: implied vol against the realised vol that followed."""

import math
from datetime import date, timedelta

import pytest

from optlab.domain.clock import MS_PER_HOUR, MS_PER_MINUTE
from optlab.evaluation.premium import observations
from optlab.volatility.realised import CloseSource, DailyClose, close_ms
from optlab.volatility.signals import SignalRow
from tests.strategy.helpers import StubSignals, row

FIRST = date(2026, 11, 14)


def closes(n: int, daily: float = 0.02) -> list[DailyClose]:
    return [
        DailyClose(FIRST + timedelta(days=i), 60_000 * math.exp(daily * (i % 2)), CloseSource.INDEX)
        for i in range(n)
    ]


def signals(days: int, flagged: tuple[int, ...] = ()) -> StubSignals:
    times = [
        close_ms(FIRST + timedelta(days=i)) + m * MS_PER_MINUTE
        for i in range(days)
        for m in (0, 5, 6)
    ]

    def make(t: int) -> SignalRow:
        iv = 0.9 if t % (24 * MS_PER_HOUR) == 8 * MS_PER_HOUR else 0.5  # the 08:00 artefact
        flags = ("partial_snapshot",) if t in flagged else ()
        return row(t, atm_iv_7d=iv, atm_iv_30d=iv, flags=flags)

    return StubSignals(times, make)


def test_each_day_compares_implied_vol_with_the_next_days_realised() -> None:
    found = observations(signals(14), closes(14), horizon=7, first=FIRST)
    assert len(found) == 7  # days 0 to 6 have seven later closes
    first = found[0]
    assert first.day == FIRST
    assert first.implied == 0.5  # read at 08:05, after the expiry minute
    assert first.realised == pytest.approx(math.sqrt(365 * 0.02**2))
    assert first.premium == pytest.approx(0.5 - first.realised)


def test_flagged_minutes_move_the_reading_and_missing_days_drop_out() -> None:
    at = close_ms(FIRST) + 5 * MS_PER_MINUTE
    found = observations(signals(10, flagged=(at,)), closes(10), horizon=7, first=FIRST)
    assert found[0].ts_ms == at + MS_PER_MINUTE
    gap = [c for c in closes(10) if c.day != FIRST + timedelta(days=3)]
    assert observations(signals(10), gap, horizon=7, first=FIRST) == []
    assert observations(signals(14), closes(14), horizon=30, first=FIRST) == []
