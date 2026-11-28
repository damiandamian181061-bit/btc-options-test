"""The physical measure behind the ranking objective (optlab.forecasts.physical)."""

import numpy as np
import pytest

from optlab.forecasts.physical import expected_and_shortfall, spread_pnl, terminal_prices
from optlab.pricing import black76 as b76


def test_prices_are_lognormal_around_spot_with_the_given_vol() -> None:
    prices = terminal_prices(62_000.0, 0.5, 14 / 365)
    assert len(prices) == 10_000
    assert np.all(np.diff(prices) > 0)  # sorted, one per quantile
    assert prices.mean() == pytest.approx(62_000.0, rel=1e-4)  # no drift
    log = np.log(prices / 62_000.0)
    assert log.std() == pytest.approx(0.5 * np.sqrt(14 / 365), rel=1e-3)


@pytest.mark.parametrize(
    ("side", "short", "long_"),
    [("bear call", 66_000.0, 68_000.0), ("bull put", 58_000.0, 56_000.0)],
)
def test_expected_pnl_is_the_credit_less_black76_at_the_realised_vol(
    side: str, short: float, long_: float
) -> None:
    spot, sigma, tau = 62_000.0, 0.45, 14 / 365
    prices = terminal_prices(spot, sigma, tau)
    pnl = spread_pnl(prices, side, short, long_, 500.0, delivery_rate=0.0, delivery_cap=0.125)
    call = side == "bear call"
    value = float(b76.greeks(spot, short, tau, sigma, call).price) - float(
        b76.greeks(spot, long_, tau, sigma, call).price
    )
    assert pnl.mean() == pytest.approx(500.0 - value, abs=0.5)
    assert pnl.max() == 500.0  # both legs expire worthless
    assert pnl.min() == 500.0 - 2_000.0  # the width, past the long strike


def test_delivery_fees_are_charged_on_each_leg_that_finishes_in_the_money() -> None:
    prices = np.array([55_000.0, 57_995.0, 60_000.0])
    pnl = spread_pnl(prices, "bull put", 58_000.0, 56_000.0, 500.0, delivery_rate=0.00015,
                     delivery_cap=0.125)  # fmt: skip
    # 55,000: both in the money, 0.015% of 55,000 = 8.25 a leg (value caps 375 and 125).
    # 57,995: the short leg is worth 5, so its fee is capped at 12.5% x 5 = 0.625.
    np.testing.assert_allclose(pnl, [500 - 2_000 - 16.5, 500 - 5 - 0.625, 500])


def test_expected_value_and_shortfall_by_the_formula_sheet() -> None:
    pnl = np.arange(100, 0, -1, dtype=float) - 50.0  # -49 .. 50
    mean, shortfall = expected_and_shortfall(pnl, 0.95)
    assert mean == pytest.approx(0.5)
    assert shortfall == pytest.approx(47.0)  # minus the mean of -49..-45 (5 of 100)
    # 97.5% of 100: the worst 3 (ceiling of 2.5).
    assert expected_and_shortfall(pnl, 0.975)[1] == pytest.approx(48.0)
    assert expected_and_shortfall(np.array([3.0, -1.0]), 0.975)[1] == 1.0
