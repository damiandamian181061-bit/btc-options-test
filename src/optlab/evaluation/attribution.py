"""Where the P&L came from.

**By part** (exact decimals; adds up to the change in equity to the last digit):
``total = strategy + hedge - slippage - fees + funding`` where *strategy* is the options' P&L at
Deribit's mark, *hedge* the perpetual's at mark, *slippage* what trading cost against the mark of
the same minute (a buy above it, a sell below it: mostly half the bid-ask), then fees and
funding.

**By Greek** (floats), for the options (the strategy part): between two recorded minutes, a
position held at the first earns ``qty x (mark1 - mark0)`` (at settlement, ``mark1`` is the
intrinsic value). Our Black-76 Greeks at the first minute (Deribit's units, its forward and mark
IV) explain delta x dF + gamma x dF^2 / 2 + vega x dIV (points) + theta x days; the rest is the
residual. Ours rather than Deribit's recorded Greeks because near expiry Deribit's theta is not
the instantaneous rate (docs/later.md). The residual grows over gaps, big moves and settlement.
"""

from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise

from optlab.domain.checks import need
from optlab.domain.clock import MS_PER_DAY
from optlab.pricing import black76 as b76
from optlab.simulator.engine import BacktestResult
from optlab.simulator.market import InstrumentInfo
from optlab.simulator.records import HoldingRecord
from optlab.volatility.chain import PERPETUAL_NAME

ZERO = Decimal(0)
PERPETUALS = frozenset(PERPETUAL_NAME.values())
YEAR_DAYS = 365.0


@dataclass(frozen=True)
class StrategyAttribution:
    strategy: Decimal  # options at mark
    hedge: Decimal  # perpetual at mark
    slippage: Decimal  # cost of trading away from the mark (positive = paid)
    fees: Decimal
    funding: Decimal  # received (+) or paid (-)

    @property
    def total(self) -> Decimal:
        return self.strategy + self.hedge - self.slippage - self.fees + self.funding


def strategy_attribution(result: BacktestResult) -> StrategyAttribution:
    option_slip = perp_slip = ZERO
    for f in result.fills:
        if f.kind != "trade" or f.mark is None:
            continue
        sign = 1 if f.direction == "buy" else -1
        cost = sign * (f.price - f.mark) * f.amount
        if f.instrument in PERPETUALS:
            perp_slip += cost
        else:
            option_slip += cost
    final = result.final
    if final is None:
        return StrategyAttribution(ZERO, ZERO, ZERO, ZERO, ZERO)
    return StrategyAttribution(
        strategy=final.option_pnl + option_slip,
        hedge=final.hedge_pnl + perp_slip,
        slippage=option_slip + perp_slip,
        fees=final.fees,
        funding=final.funding,
    )


@dataclass(frozen=True)
class GreekAttribution:
    delta: float
    gamma: float
    vega: float
    theta: float
    residual: float

    @property
    def total(self) -> float:
        return self.delta + self.gamma + self.vega + self.theta + self.residual


def greek_attribution(
    result: BacktestResult, instruments: dict[str, InstrumentInfo]
) -> GreekAttribution:
    settled = {
        (f.instrument, f.ts_ms): (f.price, f.delivery_price)
        for f in result.fills
        if f.kind == "settlement"
    }
    held: dict[str, list[HoldingRecord]] = {}
    for h in result.holdings:
        if h.instrument not in PERPETUALS:
            held.setdefault(h.instrument, []).append(h)
    delta = gamma = vega = theta = earned = 0.0
    for name, rows in held.items():
        info = instruments[name]
        strike = float(need(info.strike, f"{name} strike"))
        expiry = need(info.expiry_ms, f"{name} expiry")
        call = info.option_type == "call"
        for before, now in pairwise(rows):
            if before.qty == 0:
                continue
            qty = float(before.qty)
            value, forward, iv = now.mark, now.forward, now.iv
            if (name, now.ts_ms) in settled:
                value, delivery = settled[(name, now.ts_ms)]
                forward, iv = delivery, before.iv
            earned += qty * float(value - before.mark)
            tau = (expiry - before.ts_ms) / (MS_PER_DAY * YEAR_DAYS)
            if before.forward is None or before.iv is None or tau <= 0:
                continue
            f0 = float(before.forward)
            g = b76.greeks(f0, strike, tau, before.iv, call)
            df = 0.0 if forward is None else float(forward) - f0
            points = 0.0 if iv is None else (iv - before.iv) * 100
            days = (min(now.ts_ms, expiry) - before.ts_ms) / MS_PER_DAY
            delta += qty * float(g.delta) * df
            gamma += qty * 0.5 * float(g.gamma) * df * df
            vega += qty * float(g.vega) * points
            theta += qty * float(g.theta) * days
    return GreekAttribution(delta, gamma, vega, theta, earned - delta - gamma - vega - theta)
