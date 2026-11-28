"""How v1 chooses among the candidates (optlab.selector)."""

from decimal import Decimal

import numpy as np
import pytest

from optlab.forecasts.physical import expected_and_shortfall, spread_pnl, terminal_prices
from optlab.selector.fixed import (
    ClosestDeltaSelector,
    ObjectiveSelector,
    RandomSelector,
    SelectionContext,
)
from optlab.strategy.spreads import Candidate
from tests.strategy.helpers import FEES, rules
from tests.strategy.market import EXPIRIES, START

D = Decimal
CONTEXT = SelectionContext(ts_ms=START, index=62_000.0, sigma=0.45, fees=FEES)


def candidate(
    name: str, short: float, credit: str, *, delta: float = 0.2, expiry: int = EXPIRIES[1]
) -> Candidate:
    fees = D("35")
    loss = D(2_000) - D(credit) + fees + D("37.2")
    return Candidate(
        side="bear call", expiry_ms=expiry, forward=D(62_000), short=name, long=f"{name}-L",
        short_strike=D(str(short)), long_strike=D(str(short + 2_000)), short_delta=delta,
        credit=D(credit), fees=fees, size=(D(2_000) / loss).quantize(D("0.01"), "ROUND_FLOOR"),
        max_loss_per_btc=loss, failures=(),
    )  # fmt: skip


def test_the_score_is_expected_pnl_less_shortfall_on_the_sized_trade() -> None:
    c = candidate("a", 68_000, "500")
    selector = ObjectiveSelector(rules(), gate="rank_only")
    (scored,) = selector.rank([c], CONTEXT)
    tau = (c.expiry_ms - START) / (365 * 86_400_000)
    pnl = spread_pnl(
        terminal_prices(62_000.0, 0.45, tau), "bear call", 68_000.0, 70_000.0,
        float(c.net_credit), delivery_rate=0.00015, delivery_cap=0.125,
    )  # fmt: skip
    mean, shortfall = expected_and_shortfall(pnl, 0.975)
    size = float(c.size)
    assert scored.score is not None
    assert scored.expected is not None
    assert scored.shortfall is not None
    assert scored.expected == pytest.approx(mean * size)
    assert scored.shortfall == pytest.approx(shortfall * size)
    assert scored.score == pytest.approx(scored.expected - scored.shortfall)
    # The worst 2.5% of outcomes are all past the long strike: the shortfall is the whole loss
    # at expiry (width less net credit, plus both delivery fees).
    assert shortfall == pytest.approx(2_000 - float(c.net_credit) + 2 * 0.00015 * 72_000, rel=0.02)
    assert scored.score < 0  # which is why the gate matters (see the gate tests)


def test_candidates_are_ranked_best_score_first() -> None:
    poor, good = candidate("poor", 68_000, "450"), candidate("good", 68_000, "620")
    ranked = ObjectiveSelector(rules(), gate="rank_only").rank([poor, good], CONTEXT)
    assert [s.candidate.short for s in ranked] == ["good", "poor"]


def test_equal_scores_go_to_the_delta_closest_to_the_target() -> None:
    far = candidate("far", 68_000, "500", delta=0.29)
    near = candidate("near", 68_000, "500", delta=0.21)
    ranked = ObjectiveSelector(rules(), gate="rank_only").rank([far, near], CONTEXT)
    assert [s.candidate.short for s in ranked] == ["near", "far"]


def test_the_expected_value_gate_leaves_out_spreads_expected_to_lose() -> None:
    cheap = candidate("cheap", 63_000, "400")  # close to the money for little premium
    rich = candidate("rich", 70_000, "500")
    ranked = ObjectiveSelector(rules(), gate="expected_pnl_positive").rank([cheap, rich], CONTEXT)
    assert [s.candidate.short for s in ranked] == ["rich"]
    assert (ranked[0].expected or 0) > 0
    assert len(ObjectiveSelector(rules(), gate="rank_only").rank([cheap, rich], CONTEXT)) == 2


def test_requiring_a_positive_score_trades_nothing_here() -> None:
    rich = candidate("rich", 70_000, "500")
    assert ObjectiveSelector(rules(), gate="score_positive").rank([rich], CONTEXT) == []


def test_lambda_zero_ranks_on_expected_pnl_alone() -> None:
    a, b = candidate("a", 66_000, "620"), candidate("b", 72_000, "400")
    ranked = ObjectiveSelector(rules(lambda_=0.0), gate="rank_only").rank([a, b], CONTEXT)
    expected = {s.candidate.short: s.expected for s in ranked}
    assert [s.score for s in ranked] == [s.expected for s in ranked]
    assert [s.candidate.short for s in ranked] == sorted(
        expected, key=lambda k: -(expected[k] or 0.0)
    )


def test_random_selection_is_seeded_and_uses_only_valid_candidates() -> None:
    found = [candidate(str(i), 66_000 + 500 * i, "500") for i in range(8)]
    failed = candidate("bad", 66_000, "500")
    failed = Candidate(**{**failed.__dict__, "failures": ("no",)})
    first = [s.candidate.short for s in RandomSelector(1).rank([*found, failed], CONTEXT)]
    assert first == [s.candidate.short for s in RandomSelector(1).rank([*found, failed], CONTEXT)]
    assert sorted(first) == [str(i) for i in range(8)]
    orders = {
        tuple(s.candidate.short for s in RandomSelector(seed).rank(found, CONTEXT))
        for seed in range(10)
    }
    assert len(orders) > 5
    assert len({o[0] for o in orders}) > 2


def test_closest_delta_ignores_the_premium() -> None:
    a = candidate("a", 68_000, "700", delta=0.27)
    b = candidate("b", 69_000, "450", delta=-0.19)
    ranked = ClosestDeltaSelector(rules()).rank([a, b], CONTEXT)
    assert [s.candidate.short for s in ranked] == ["b", "a"]


def test_the_probability_of_the_full_loss_is_above_the_tail() -> None:
    """Why requiring a positive score stops all trading: a 14-day spread about 9% out of the
    money loses in full more than 2.5% of the time, so its 97.5% shortfall is its whole loss."""
    prices = terminal_prices(62_000.0, 0.45, 14 / 365)
    assert float(np.mean(prices >= 70_000)) > 0.025
