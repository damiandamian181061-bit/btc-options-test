"""Stress tests by full revaluation (the brief's scenarios).

At each entry minute and each 00:00 UTC with positions open, every option is repriced with
Black-76 at its own forward and mark IV, then again with the scenario's shock (BTC moves the
forward and the perpetual; IV shifts in points, floored at 1%; time unchanged); the stress P&L is
the difference. "Spreads x k" widens every option's bid-ask k times around its middle: the extra
cost of closing everything now. The worst across those minutes is reported, in USDC and as a
share of that minute's equity.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from optlab.domain.checks import need
from optlab.domain.clock import MS_PER_DAY
from optlab.evaluation.attribution import PERPETUALS
from optlab.pricing import black76 as b76
from optlab.simulator.engine import BacktestResult
from optlab.simulator.market import InstrumentInfo
from optlab.simulator.records import HoldingRecord

YEAR_MS = 365 * MS_PER_DAY
MIN_IV = 0.01


@dataclass(frozen=True)
class Scenario:
    name: str
    move: float = 0.0  # BTC, as a share
    vol: float = 0.0  # IV shift, decimal (0.10 = 10 points)
    spread: float = 1.0  # bid-ask multiplier


SCENARIOS = (
    Scenario("BTC -20%", move=-0.20),
    Scenario("BTC -10%", move=-0.10),
    Scenario("BTC +10%", move=0.10),
    Scenario("BTC +20%", move=0.20),
    Scenario("IV -20 points", vol=-0.20),
    Scenario("IV +10 points", vol=0.10),
    Scenario("IV +30 points", vol=0.30),
    Scenario("spreads x2", spread=2.0),
    Scenario("spreads x5", spread=5.0),
    Scenario("BTC -20% and IV +30 points", move=-0.20, vol=0.30),
)


def revalue(
    holdings: Sequence[HoldingRecord],
    ts_ms: int,
    instruments: Mapping[str, InstrumentInfo],
    scenario: Scenario,
) -> float:
    """The scenario's P&L (USDC) on the positions held at one minute."""
    total = 0.0
    for h in holdings:
        qty = float(h.qty)
        if qty == 0:
            continue
        if scenario.spread != 1 and h.bid is not None and h.ask is not None:
            total -= abs(qty) * (scenario.spread - 1) * float(h.ask - h.bid) / 2
        if h.instrument in PERPETUALS:
            total += qty * float(h.mark) * scenario.move
            continue
        info = instruments[h.instrument]
        tau = (need(info.expiry_ms, h.instrument) - ts_ms) / YEAR_MS
        if tau <= 0 or h.forward is None or h.iv is None or not (scenario.move or scenario.vol):
            continue
        forward = float(h.forward)
        strike = float(need(info.strike, h.instrument))
        call = info.option_type == "call"
        base = float(b76.price(forward, strike, tau, h.iv, call))
        shocked = float(
            b76.price(
                forward * (1 + scenario.move),
                strike,
                tau,
                max(h.iv + scenario.vol, MIN_IV),
                call,
            )
        )
        total += qty * (shocked - base)
    return total


@dataclass(frozen=True)
class StressResult:
    scenario: str
    worst_usdc: float
    worst_of_equity: float
    worst_ts_ms: int | None
    evaluations: int  # minutes evaluated


def stress_test(
    result: BacktestResult,
    instruments: Mapping[str, InstrumentInfo],
    scenarios: Sequence[Scenario] = SCENARIOS,
) -> list[StressResult]:
    entries = {
        o.ts_ms for o in result.orders if o.intent == "open" and o.status in ("filled", "partial")
    }
    held: dict[int, list[HoldingRecord]] = {}
    for h in result.holdings:
        if h.qty != 0 and (h.ts_ms in entries or h.ts_ms % MS_PER_DAY == 0):
            held.setdefault(h.ts_ms, []).append(h)
    equity = {r.ts_ms: float(r.equity) for r in result.equity if r.ts_ms in held}
    out = []
    for scenario in scenarios:
        values = [(revalue(rows, t, instruments, scenario), t) for t, rows in held.items()]
        if values:
            worst, at = min(values)
            out.append(StressResult(scenario.name, worst, worst / equity[at], at, len(values)))
        else:
            out.append(StressResult(scenario.name, 0.0, 0.0, None, 0))
    return out
