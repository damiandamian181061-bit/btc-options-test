"""The physical measure behind the ranking objective: what a spread may pay at expiry.

BTC at expiry is taken to be lognormal around today's index, with no drift, and with the
30-day realised vol: ``S = S0 x exp(-sigma^2 tau / 2 + sigma sqrt(tau) Z)``. The distribution is
represented by evenly spaced quantiles, so results are exact repeats (no random draws). It
understates BTC's fat tails; Phase 7's tail model and Phase 10's volatility forecasts are the
planned improvements.

A spread's outcome is its P&L if held to expiry, per BTC: the credit after entry fees, less what
it pays out at expiry, less the delivery fee on each leg that finishes in the money.
"""

import math

import numpy as np
import numpy.typing as npt
from scipy.special import ndtri

Floats = npt.NDArray[np.float64]


def terminal_prices(spot: float, sigma: float, tau: float, points: int = 10_000) -> Floats:
    """Quantile midpoints of the lognormal price at expiry, in ascending order."""
    if not (spot > 0 and sigma > 0 and tau > 0 and points > 0):
        raise ValueError("spot, sigma, tau and points must be positive")
    z = ndtri((np.arange(points) + 0.5) / points)
    out: Floats = spot * np.exp(-0.5 * sigma * sigma * tau + sigma * math.sqrt(tau) * z)
    return out


def spread_pnl(
    prices: Floats,
    side: str,
    short_strike: float,
    long_strike: float,
    net_credit: float,
    *,
    delivery_rate: float,
    delivery_cap: float,
) -> Floats:
    """P&L per BTC at each price of a credit spread held to expiry (``side``: bull put sells
    the higher put; bear call sells the lower call). ``delivery_rate`` 0 for exempt expiries."""
    sign = -1.0 if side == "bull put" else 1.0
    short = np.maximum(sign * (prices - short_strike), 0.0)
    long_ = np.maximum(sign * (prices - long_strike), 0.0)
    fees = np.minimum(delivery_rate * prices, delivery_cap * short) + np.minimum(
        delivery_rate * prices, delivery_cap * long_
    )
    out: Floats = net_credit - (short - long_) - fees
    return out


def tail_count(n: int, alpha: float) -> int:
    """k = max(1, ceiling(n x (1 - alpha))), docs/formulas.md section 4 (without the rounding
    error of 100 x (1 - 0.95) = 5.000000000000004)."""
    return max(1, math.ceil(n * (1 - alpha) - 1e-9))


def expected_and_shortfall(pnl: Floats, alpha: float) -> tuple[float, float]:
    """Mean P&L and Expected Shortfall (the mean loss of the worst outcomes, positive = loss)."""
    worst = np.sort(pnl)[: tail_count(len(pnl), alpha)]
    return float(pnl.mean()), float(-worst.mean())
