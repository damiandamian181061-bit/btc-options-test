"""docs/formulas.md, checked on its worked example (signed off by Damian, 18 Nov 2026)."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, datetime_to_ms
from optlab.evaluation.metrics import daily_equity, risk_metrics
from optlab.simulator.records import EquityRecord

EXAMPLE = [100_000, 100_400, 100_150, 99_600, 99_900, 100_700, 100_500, 98_900, 99_400,
           100_100, 100_600]  # fmt: skip


def test_the_worked_example() -> None:
    m = risk_metrics([float(x) for x in EXAMPLE])
    assert m.days == 10
    assert m.total_return == pytest.approx(0.006)
    assert m.mean_daily == pytest.approx(0.0006225, abs=5e-7)
    assert m.volatility == pytest.approx(0.13941, abs=5e-6)
    assert m.sharpe == pytest.approx(1.630, abs=5e-4)
    assert m.sortino == pytest.approx(2.194, abs=5e-4)
    assert m.cagr == pytest.approx(0.2440, abs=5e-5)
    assert m.max_drawdown == pytest.approx(1_800 / 100_700)
    assert m.calmar == pytest.approx(13.65, abs=5e-3)
    for value in (m.var95, m.es95, m.var975, m.es975, m.var99, m.es99, m.worst_day):
        assert value == pytest.approx(0.01592, abs=5e-6)


def test_tail_counts_at_100_days() -> None:
    equity = [100_000.0]
    for i in range(100):
        equity.append(equity[-1] * (1 - (i % 100) / 10_000))  # returns 0, -1, -2 ... -99 bp
    m = risk_metrics(equity)
    assert m.var95 == pytest.approx(0.0095)  # the 5th worst: -99, -98, -97, -96, -95
    assert m.es95 == pytest.approx(0.0097)
    assert m.es975 == pytest.approx(0.0098)  # the 3 worst
    assert m.var99 == m.es99 == pytest.approx(0.0099)


def test_figures_that_cannot_be_computed_are_missing() -> None:
    flat = risk_metrics([100_000.0] * 5)
    assert (flat.sharpe, flat.sortino, flat.calmar) == (None, None, None)
    assert (flat.max_drawdown, flat.worst_day, flat.total_return) == (0.0, 0.0, 0.0)
    one = risk_metrics([100_000.0, 101_000.0])
    assert one.volatility is None
    assert one.sharpe is None
    assert one.var95 == pytest.approx(-0.01)  # a gain: a negative loss
    none = risk_metrics([100_000.0])
    assert none.days == 0
    assert none.cagr is None


def _row(ts: int, equity: float) -> EquityRecord:
    zero = Decimal(0)
    blank = EquityRecord(ts, Decimal(str(equity)), zero, zero, zero, zero, zero, zero, zero,
                         zero, 0, zero, zero, zero, zero, zero, 0)  # fmt: skip
    return replace(blank)


def test_equity_is_cut_at_midnight_utc() -> None:
    start = datetime_to_ms(datetime(2026, 11, 14, 12, tzinfo=UTC))
    d15 = datetime_to_ms(datetime(2026, 11, 15, tzinfo=UTC))
    rows = [
        _row(start, 100_000), _row(d15 - 60_000, 101_000), _row(d15, 102_000),
        _row(d15 + MS_PER_HOUR, 90_000),  # then nothing until the 17th
        _row(d15 + 2 * MS_PER_DAY, 103_000), _row(d15 + 2 * MS_PER_DAY + MS_PER_HOUR, 104_000),
    ]  # fmt: skip
    end = d15 + 2 * MS_PER_DAY + 2 * MS_PER_HOUR
    cuts = daily_equity(rows, start, end, Decimal(100_000))
    # Capital; 15 Nov 00:00; 16 Nov 00:00 (nothing new: the last known); 17 Nov 00:00; the end.
    assert cuts == [100_000.0, 102_000.0, 90_000.0, 103_000.0, 104_000.0]
    exact = daily_equity(rows[:3], start, d15, Decimal(100_000))
    assert exact == [100_000.0, 102_000.0]
    # A run ending just before midnight has the last minute as that day's cut.
    assert daily_equity(rows[:2], start, d15, Decimal(100_000)) == [100_000.0, 101_000.0]
