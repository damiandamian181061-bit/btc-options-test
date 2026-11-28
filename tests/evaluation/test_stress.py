"""Stress tests by full revaluation (optlab.evaluation.stress)."""

from decimal import Decimal

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, ms_to_datetime
from optlab.domain.orders import Order, Ticket
from optlab.evaluation.stress import SCENARIOS, Scenario, revalue, stress_test
from optlab.pricing import black76 as b76
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.market import InstrumentCache, InstrumentInfo
from optlab.simulator.records import HoldingRecord
from tests.backtest.test_engine import Scripted, run
from tests.strategy.market import EXPIRIES, PERP, START, V1Market, option_name

D = Decimal
H = MS_PER_HOUR
DEC11 = EXPIRIES[1]
SHORT = option_name(DEC11, 57_000, "put")
LONG = option_name(DEC11, 55_000, "put")


def test_the_scenarios_are_the_briefs() -> None:
    names = [s.name for s in SCENARIOS]
    assert names == [
        "BTC -20%", "BTC -10%", "BTC +10%", "BTC +20%", "IV -20 points", "IV +10 points",
        "IV +30 points", "spreads x2", "spreads x5", "BTC -20% and IV +30 points",
    ]  # fmt: skip


def holdings(ts: int, forward: float = 62_000.0, iv: float = 0.6) -> list[HoldingRecord]:
    rows = []
    for name, qty, bid, ask in ((SHORT, D("-1"), 390, 400), (LONG, D("1"), 240, 250)):
        rows.append(HoldingRecord(ts, name, qty, D(0), False, D(str(forward)), iv, D(bid), D(ask)))
    return rows


def infos() -> dict[str, InstrumentInfo]:
    return InstrumentCache().get(V1Market(end=START + 1).build().instruments(START))


def value(forward: float, iv: float, tau: float) -> float:
    short = float(b76.price(forward, 57_000.0, tau, iv, False))
    long_ = float(b76.price(forward, 55_000.0, tau, iv, False))
    return -short + long_


@pytest.mark.parametrize(
    ("scenario", "move", "vol"),
    [(Scenario("BTC -20%", move=-0.2), -0.2, 0.0), (Scenario("IV +30", vol=0.30), 0.0, 0.30),
     (Scenario("IV -80", vol=-0.80), 0.0, -0.80)],
)  # fmt: skip
def test_options_are_repriced_with_black76(scenario: Scenario, move: float, vol: float) -> None:
    tau = (DEC11 - START) / (365 * MS_PER_DAY)
    got = revalue(holdings(START), START, infos(), scenario)
    shocked = value(62_000 * (1 + move), max(0.6 + vol, 0.01), tau)  # vol floored at 1%
    assert got == pytest.approx(shocked - value(62_000, 0.6, tau))


def test_wider_spreads_cost_the_extra_half_spread_to_close() -> None:
    got = revalue(holdings(START), START, infos(), Scenario("spreads x5", spread=5.0))
    assert got == pytest.approx(-(4 * 5.0 + 4 * 5.0))  # half spread 5 on each of 1 BTC


def test_a_perpetual_moves_with_btc_only() -> None:
    perp = [HoldingRecord(START, PERP, D("0.5"), D("62000"), False, None, None, D(61_995),
                          D(62_005))]  # fmt: skip
    assert revalue(perp, START, infos(), Scenario("BTC +10%", move=0.1)) == pytest.approx(3_100)
    assert revalue(perp, START, infos(), Scenario("IV +30", vol=0.3)) == 0


def test_a_credit_spread_can_lose_no_more_than_its_maximum() -> None:
    market = V1Market(end=START + 2 * MS_PER_DAY, step_minutes=60)
    source = market.build()
    script = {START + H: [Ticket((Order(SHORT, "sell", D("1")), Order(LONG, "buy", D("1"))),
                                 "open")]}  # fmt: skip
    cfg = BacktestConfig(name="s", start=ms_to_datetime(market.start),
                         end=ms_to_datetime(market.end),
                         strategy=StrategyConfig(name="scripted"))  # fmt: skip
    result = run(source, Scripted(script), cfg)
    found = stress_test(result, InstrumentCache().get(source.instruments(START)))
    by_name = {r.scenario: r for r in found}
    worst = by_name["BTC -20% and IV +30 points"]
    assert worst.worst_usdc < 0
    assert worst.worst_of_equity == pytest.approx(worst.worst_usdc / 100_000, rel=0.01)
    assert abs(worst.worst_usdc) < 2_000
    assert by_name["BTC +20%"].worst_usdc > 0  # a bull put gains when BTC jumps
    # Evaluated at the entry minute and at each 00:00 UTC with positions open.
    assert worst.evaluations == 2
    assert [r.scenario for r in found] == [s.name for s in SCENARIOS]


def test_no_positions_nothing_to_stress() -> None:
    market = V1Market(end=START + H, step_minutes=60)
    result = run(market.build(), Scripted({}), BacktestConfig(
        name="s", start=ms_to_datetime(market.start), end=ms_to_datetime(market.end),
        strategy=StrategyConfig(name="scripted")))  # fmt: skip
    found = stress_test(result, {})
    assert all(r.evaluations == 0 and r.worst_usdc == 0 for r in found)
