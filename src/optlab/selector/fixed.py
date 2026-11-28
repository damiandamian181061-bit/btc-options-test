"""The selector interface and the fixed rules (Phase 7's challenger plugs in here).

A selector gets the candidates that passed every entry rule and returns them best first; an
empty list means "no trade". The strategy takes the first that the risk limits allow.

- ``ObjectiveSelector`` (v1): the brief's objective on the sized trade,
  E[P&L] - lambda x ES(97.5%) - kappa x turnover - mu x U, with outcomes from
  ``optlab.forecasts.physical`` (U, model uncertainty, is 0: there is no measure of it yet).
  ``gate`` decides when it chooses no trade (see ``configs/strategies/v1.yaml``).
- ``RandomSelector``: any valid candidate, at random from a seed (the floor to beat).
- ``ClosestDeltaSelector``: the short leg nearest the 0.20 delta target (a simple baseline).
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from optlab.domain.clock import MS_PER_DAY
from optlab.forecasts.physical import Floats, expected_and_shortfall, spread_pnl, terminal_prices
from optlab.simulator.fees import FeeSchedule, is_daily_expiry
from optlab.strategy.rules import ObjectiveGate, V1Rules
from optlab.strategy.spreads import Candidate

YEAR_MS = 365 * MS_PER_DAY


@dataclass(frozen=True)
class SelectionContext:
    ts_ms: int
    index: float  # btc_usdc now
    sigma: float | None  # the physical measure's vol: 30-day realised
    fees: FeeSchedule


@dataclass(frozen=True)
class Scored:
    candidate: Candidate
    expected: float | None = None  # USDC, on the sized trade
    shortfall: float | None = None
    score: float | None = None


class Selector(Protocol):
    def rank(self, candidates: Sequence[Candidate], context: SelectionContext) -> list[Scored]: ...


class ObjectiveSelector:
    def __init__(self, rules: V1Rules, gate: ObjectiveGate | None = None) -> None:
        self.rules = rules
        self.gate = gate or rules.objective_gate

    def rank(self, candidates: Sequence[Candidate], context: SelectionContext) -> list[Scored]:
        rules = self.rules
        sigma = context.sigma
        if sigma is None:
            return []
        prices: dict[int, Floats] = {}
        delivery = context.fees.delivery
        scale = float(context.fees.multiplier)
        out: list[Scored] = []
        for c in candidates:
            if not c.ok:
                continue
            if c.expiry_ms not in prices:
                tau = (c.expiry_ms - context.ts_ms) / YEAR_MS
                prices[c.expiry_ms] = terminal_prices(
                    context.index, sigma, tau, rules.physical_points
                )
            exempt = delivery.daily_exempt and is_daily_expiry(c.expiry_ms)
            pnl = spread_pnl(
                prices[c.expiry_ms],
                c.side,
                float(c.short_strike),
                float(c.long_strike),
                float(c.net_credit),
                delivery_rate=0.0 if exempt else float(delivery.linear.rate) * scale,
                delivery_cap=float(delivery.linear.cap_of_value) * scale,
            )
            mean, shortfall = expected_and_shortfall(pnl, rules.alpha)
            size = float(c.size)
            expected, tail = mean * size, shortfall * size
            turnover = 2 * size * context.index
            score = expected - rules.lambda_ * tail - rules.kappa * turnover
            if self.gate == "expected_pnl_positive" and not expected > 0:
                continue
            if self.gate == "score_positive" and not score > 0:
                continue
            out.append(Scored(c, expected, tail, score))
        target = rules.short_delta_target
        return sorted(out, key=lambda s: (-(s.score or 0.0), *_by_delta(s.candidate, target)))


def _by_delta(c: Candidate, target: float) -> tuple[float, int, float, str]:
    """Ties: the delta nearest the target, then the nearer expiry, then the strike."""
    distance = round(abs(abs(c.short_delta) - target), 12)
    return distance, c.expiry_ms, float(c.short_strike), c.short


class RandomSelector:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)  # noqa: S311  (seeded and repeatable; not security)

    def rank(self, candidates: Sequence[Candidate], context: SelectionContext) -> list[Scored]:
        valid = sorted((c for c in candidates if c.ok), key=lambda c: (c.short, c.long))
        self.rng.shuffle(valid)
        return [Scored(c) for c in valid]


class ClosestDeltaSelector:
    def __init__(self, rules: V1Rules) -> None:
        self.rules = rules

    def rank(self, candidates: Sequence[Candidate], context: SelectionContext) -> list[Scored]:
        target = self.rules.short_delta_target
        valid = [c for c in candidates if c.ok]
        return [Scored(c) for c in sorted(valid, key=lambda c: _by_delta(c, target))]
