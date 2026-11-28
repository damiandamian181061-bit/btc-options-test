"""The formula sheet's metrics (docs/formulas.md, signed off 18 Nov 2026), on daily equity.

Equity is cut at 00:00 UTC; everything is annualised over 365 days, with a risk-free rate of 0.
VaR and Expected Shortfall are historical, on the daily simple returns, and losses are positive.
A figure that can't be computed (too few days, no variation) is None.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise

from optlab.domain.clock import MS_PER_DAY, floor_ms
from optlab.forecasts.physical import tail_count
from optlab.simulator.records import EquityRecord

DAYS_PER_YEAR = 365.0


@dataclass(frozen=True)
class RiskMetrics:
    days: int  # daily returns behind the figures
    total_return: float | None = None
    mean_daily: float | None = None
    volatility: float | None = None  # annualised
    sharpe: float | None = None
    sortino: float | None = None
    cagr: float | None = None
    max_drawdown: float | None = None
    calmar: float | None = None
    var95: float | None = None
    es95: float | None = None
    var975: float | None = None
    es975: float | None = None
    var99: float | None = None
    es99: float | None = None
    worst_day: float | None = None


def daily_equity(
    rows: Sequence[EquityRecord], start_ms: int, end_ms: int, capital: Decimal
) -> list[float]:
    """The starting capital, the equity at each 00:00 UTC inside the run, and at its end (the
    last minute). A cut with nothing recorded since the one before repeats it."""
    out = [float(capital)]
    last = float(capital)
    i = 0
    cut = floor_ms(start_ms, MS_PER_DAY) + MS_PER_DAY
    while cut < end_ms:
        while i < len(rows) and rows[i].ts_ms <= cut:
            last = float(rows[i].equity)
            i += 1
        out.append(last)
        cut += MS_PER_DAY
    if rows:
        out.append(float(rows[-1].equity))
    return out


def risk_metrics(equity: Sequence[float]) -> RiskMetrics:
    """From daily equity: the starting value, then one value a day."""
    returns = [b / a - 1 for a, b in pairwise(equity)]
    n = len(returns)
    if n == 0:
        return RiskMetrics(days=0)
    growth = equity[-1] / equity[0]
    mean = sum(returns) / n
    root = math.sqrt(DAYS_PER_YEAR)
    sd = math.sqrt(sum((r - mean) ** 2 for r in returns) / (n - 1)) if n > 1 else None
    downside = math.sqrt(sum(min(r, 0.0) ** 2 for r in returns) / n)
    peak = equity[0]
    drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak)
    cagr = growth ** (DAYS_PER_YEAR / n) - 1 if growth > 0 else -1.0
    ordered = sorted(returns)
    tails: dict[float, tuple[float, float]] = {}
    for alpha in (0.95, 0.975, 0.99):
        k = tail_count(n, alpha)
        tails[alpha] = (-ordered[k - 1], -sum(ordered[:k]) / k)
    varies = sd is not None and sd > 1e-12
    return RiskMetrics(
        days=n,
        total_return=growth - 1,
        mean_daily=mean,
        volatility=None if sd is None else sd * root,
        sharpe=mean / sd * root if sd is not None and varies else None,
        sortino=mean / downside * root if downside > 1e-12 else None,
        cagr=cagr,
        max_drawdown=drawdown,
        calmar=cagr / drawdown if drawdown > 1e-12 else None,
        var95=tails[0.95][0],
        es95=tails[0.95][1],
        var975=tails[0.975][0],
        es975=tails[0.975][1],
        var99=tails[0.99][0],
        es99=tails[0.99][1],
        worst_day=-ordered[0],
    )
