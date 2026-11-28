"""P&L attribution: by strategy part (exact) and by Greek (optlab.evaluation.attribution)."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, ms_to_datetime
from optlab.domain.orders import Order, Ticket
from optlab.evaluation.attribution import greek_attribution, strategy_attribution
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.engine import BacktestResult
from optlab.simulator.market import InstrumentCache, InstrumentInfo
from tests.backtest.market import PERP, FakeMarket, MemorySource
from tests.backtest.test_engine import Scripted, random_run, risk, run
from tests.strategy.market import EXPIRIES, START, V1Market, option_name
from tests.strategy.test_v1 import run as run_v1

D = Decimal
H = MS_PER_HOUR
DEC11 = EXPIRIES[1]


def infos(source: MemorySource) -> dict[str, InstrumentInfo]:
    return InstrumentCache().get(source.instruments(START + 40 * MS_PER_DAY))


def check_strategy_identity(result: BacktestResult) -> None:
    a = strategy_attribution(result)
    assert result.final is not None
    change = result.final.equity - result.capital
    assert a.strategy + a.hedge - a.slippage - a.fees + a.funding == change
    assert a.total == change
    assert a.fees == result.final.fees
    assert a.funding == result.final.funding


def test_strategy_attribution_adds_up_exactly_with_trades_settlements_and_hedges() -> None:
    source = FakeMarket(step_minutes=5).build()
    result = random_run(source)
    assert any(f.kind == "settlement" for f in result.fills)
    check_strategy_identity(result)
    script = {
        FakeMarket().start: [Ticket((Order(PERP, "buy", D("0.1")),), "open")],
        FakeMarket().start + 6 * H: [Ticket((Order(PERP, "sell", D("0.1")),), "close",
                                            group_id="g1")],
    }  # fmt: skip
    no_loss_limits = risk(max_loss_of_equity=None, max_total_loss_of_equity=None)
    hedged = run(FakeMarket(step_minutes=60).build(), Scripted(script), None, no_loss_limits)
    assert [o.status for o in hedged.orders] == ["filled", "filled"]
    a = strategy_attribution(hedged)
    check_strategy_identity(hedged)
    # Bought at mark + 5, sold at mark - 5: 10 a BTC of slippage on 0.1 BTC.
    assert a.slippage == D("1")
    assert a.hedge != 0
    assert a.funding < 0


def test_slippage_is_the_cost_of_crossing_from_the_mark() -> None:
    k = "BTC_USDC-20NOV26-90000-C"
    script = {FakeMarket().start: [Ticket((Order(k, "buy", D("0.2")),), "open")]}
    result = run(FakeMarket(step_minutes=60, half_spread=10.0).build(), Scripted(script))
    assert strategy_attribution(result).slippage == D("2.0")


def attribute(market: V1Market) -> tuple[Any, BacktestResult]:
    source = market.build()
    name = option_name(DEC11, 62_000, "call")
    script = {START: [Ticket((Order(name, "buy", D("0.1")),), "open")]}
    result = run(source, Scripted(script),
                 cfg=_config(market))  # fmt: skip
    return greek_attribution(result, infos(source)), result


def _config(market: V1Market) -> BacktestConfig:
    return BacktestConfig(
        name="a",
        start=ms_to_datetime(market.start),
        end=ms_to_datetime(market.end),
        strategy=StrategyConfig(name="scripted"),
    )


@pytest.mark.parametrize(
    ("spot", "iv", "main"),
    [
        (lambda t: 62_000.0 + (t - START) / H * 20, lambda t, e: 0.60, "delta"),
        (
            lambda t: 62_000.0 + (t - START) % (2 * H) / H,
            lambda t, e: 0.60 + (t - START) / H / 500,
            "vega",
        ),
        (lambda t: 62_000.0 + (t - START) % (2 * H) / H, lambda t, e: 0.60, "theta"),
    ],
)
def test_each_greek_explains_its_own_move(
    spot: Callable[[int], float], iv: Callable[[int, int], float], main: str
) -> None:
    market = V1Market(end=START + MS_PER_DAY, step_minutes=60, spot=spot, iv=iv)
    greeks, result = attribute(market)
    parts = {"delta": greeks.delta, "gamma": greeks.gamma, "vega": greeks.vega,
             "theta": greeks.theta, "residual": greeks.residual}  # fmt: skip
    total = sum(parts.values())
    exact = strategy_attribution(result)
    assert total == pytest.approx(float(exact.strategy), abs=1e-6)
    assert abs(parts[main]) == max(abs(v) for k, v in parts.items() if k != "residual")
    assert abs(parts["residual"]) < 0.05 * abs(parts[main]) + 0.5


def test_greeks_through_settlement_still_add_up() -> None:
    dec4 = EXPIRIES[0]
    market = V1Market(end=dec4 + 6 * H, step_minutes=240, expiries=(dec4,),
                      delivery={dec4: 50_000.0})  # fmt: skip
    source = market.build()
    result, _ = run_v1(market, variant={"take_profit": False, "stop_loss": False,
                                        "time_exit": False}, start=dec4 - 8 * MS_PER_DAY,
                       source=source)  # fmt: skip
    greeks = greek_attribution(result, infos(source))
    total = greeks.delta + greeks.gamma + greeks.vega + greeks.theta + greeks.residual
    assert total == pytest.approx(float(strategy_attribution(result).strategy), abs=1e-6)
    assert result.final is not None
    assert result.final.option_pnl < 0
