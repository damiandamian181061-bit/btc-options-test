"""The v1 candidate generator: every entry rule of the brief (optlab.strategy.spreads)."""

from decimal import ROUND_FLOOR, Decimal
from typing import Any

import pytest

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR
from optlab.domain.orders import Order, Ticket
from optlab.risk.gateway import RiskContext, RiskGateway, Valuation
from optlab.simulator.fills import fill_ticket
from optlab.strategy.rules import Side
from optlab.strategy.spreads import Candidate, screen
from tests.strategy.helpers import FEES, QUALITY, RISK, rules, state_at
from tests.strategy.market import EXPIRIES, START, V1Market, end_of, option_name

D = Decimal
DEC4, DEC11, DEC25 = EXPIRIES
EQUITY = D("100000")
SHORT = option_name(DEC11, 57_000, "put")
LONG = option_name(DEC11, 55_000, "put")


def candidates(side: Side = "bull put", market: V1Market | None = None, t: int = START,
               **updates: Any) -> list[Candidate]:  # fmt: skip
    source = (market or V1Market(end=t + 1)).build()
    found = screen(state_at(source, t), side, rules(**updates), FEES, EQUITY, QUALITY)
    return found.candidates


def one(found: list[Candidate], short: str = SHORT) -> Candidate:
    (c,) = [c for c in found if c.short == short]
    return c


def test_every_candidate_follows_the_entry_rules() -> None:
    found = candidates()
    assert found
    state = state_at(V1Market(end=START + 1).build(), START)
    for c in found:
        info = state.instruments[c.short]
        assert info.option_type == "put"
        days = (c.expiry_ms - START) / MS_PER_DAY
        assert 7 <= days <= 30
        assert 0.15 <= abs(state.options[c.short].delta or 0) <= 0.30
        assert c.long_strike < c.short_strike
        assert c.forward == state.underlyings[state.expiry_future(c.expiry_ms) or ""].mark
        # The nearest listed strike 2% to 6% of the forward further out: 2,000 on this grid
        # (1,000 is under 2% of about 62,000).
        assert c.width == D(2_000)
    assert {c.expiry_ms for c in found} == {DEC4, DEC11}  # 25 Dec is 35 days away
    assert any(c.ok for c in found)
    calls = candidates("bear call")
    assert calls
    assert all(c.long_strike == c.short_strike + D(2_000) for c in calls)


def test_expiries_outside_7_to_30_days_are_left_out() -> None:
    later = DEC4 - 7 * MS_PER_DAY + MS_PER_HOUR  # 4 Dec just under 7 days away, 25 Dec 28
    found = candidates(market=V1Market(start=later, end=later + 1), t=later)
    assert {c.expiry_ms for c in found} == {DEC11, DEC25}


def test_one_candidate_worked_by_hand() -> None:
    state = state_at(V1Market(end=START + 1).build(), START)
    c = one(candidates())
    short, long_ = state.options[SHORT], state.options[LONG]
    assert short.bid is not None
    assert long_.ask is not None
    assert state.index is not None
    assert c.long == LONG
    assert c.credit == short.bid - long_.ask
    # min(0.03% x index, 12.5% x price) on each leg.
    per_leg = [min(D("0.0003") * state.index, D("0.125") * p) for p in (short.bid, long_.ask)]
    assert c.fees == sum(per_leg)
    assert c.net_credit == c.credit - c.fees
    # Maximum loss as the risk gateway counts it: width less credit, plus the entry fees and
    # the fees to close both legs.
    loss = D(2_000) - c.credit + c.fees + 2 * D("0.0003") * state.index
    assert c.max_loss_per_btc == loss
    size = (D("0.02") * EQUITY / loss / D("0.01")).to_integral_value(ROUND_FLOOR) * D("0.01")
    assert c.size == size
    assert c.net_credit >= D("0.20") * D(2_000)
    assert c.failures == ()


def test_the_size_passes_the_risk_gateway_and_one_step_more_does_not() -> None:
    state = state_at(V1Market(end=START + 1).build(), START)
    c = one(candidates())
    assert state.index is not None
    gateway = RiskGateway(RISK, FEES)
    names = (c.short, c.long)
    ctx = RiskContext(
        START, state.index, EQUITY, EQUITY, D(0), {}, [],
        {n: Valuation(state.instruments[n], state.options[n].mark or D(0), state.options[n].delta,
                      state.options[n].vega, state.options[n].underlying_price) for n in names},
    )  # fmt: skip
    for amount, rejected in ((c.size, []), (c.size + D("0.01"), ["max loss per group"])):
        ticket = Ticket((Order(c.short, "sell", amount), Order(c.long, "buy", amount)), "open")
        fill = fill_ticket(ticket, state, FEES)
        events = gateway.check(ticket, fill, ctx, ticket_id="t")
        assert [e.rule for e in events] == rejected


def _edit(name: str, **changes: Any) -> V1Market:
    def edit(table: str, r: dict[str, Any]) -> dict[str, Any]:
        if r["instrument_name"] != name:
            return r
        out = {**r}
        for key, value in changes.items():
            out[key] = value(r) if callable(value) else value
        return out

    return V1Market(end=START + 1, edit=edit)


@pytest.mark.parametrize(
    ("market", "failure"),
    [
        (_edit(LONG, ask=lambda r: r["bid"] * 1.2), "long leg: bid-ask over 10% of mid"),
        (_edit(SHORT, bid=None, bid_size=0.0), "short leg: not two-sided"),
        (_edit(SHORT, exchange_ts_ms=START - 120_000), "short leg: quote 2 minutes old or more"),
        (_edit(LONG, state="locked"), "long leg: book locked"),
        (_edit(SHORT, bid_size=0.5), "top of book under the order size"),
        (_edit(LONG, ask_size=0.5), "top of book under the order size"),
        (_edit(SHORT, exchange_ts_ms=START - 121_000), "short leg: data flag stale_quote"),
        (_edit(LONG, mark_iv=6.0), "long leg: data flag iv_outlier"),
        (_edit(SHORT, bid=lambda r: r["ask"]), "short leg: data flag crossed_book"),
    ],
)
def test_each_failure_keeps_a_candidate_out(market: V1Market, failure: str) -> None:
    c = one(candidates(market=market))
    assert failure in c.failures
    assert not c.ok


def test_the_minimum_credit_is_after_fees() -> None:
    c = one(candidates())
    assert c.credit is not None
    share = c.credit / D(2_000)
    just_over = one(candidates(min_credit_of_width=c.net_credit / D(2_000) + D("0.001")))
    assert "credit after fees under the minimum" in just_over.failures
    assert share > c.net_credit / D(2_000)
    thin = candidates(market=V1Market(end=START + 1, iv=lambda t, e: 0.30))
    assert all("credit after fees under the minimum" in c.failures for c in thin)


def test_a_flag_on_an_expirys_future_blocks_that_expiry_only() -> None:
    future = "BTC_USDC-11DEC26"
    found = candidates(market=_edit(future, bid=None, ask=None))
    for c in found:
        blocked = "future: data flag empty_book" in c.failures
        assert blocked == (c.expiry_ms == DEC11), c.short


def test_an_option_flag_blocks_only_the_spreads_using_it() -> None:
    found = candidates(market=_edit(LONG, mark_iv=6.0))
    for c in found:
        flagged = any("data flag" in f for f in c.failures)
        assert flagged == (LONG in (c.short, c.long)), (c.short, c.long)


def test_a_strike_with_no_long_leg_is_counted() -> None:
    strikes = (66_000.0, 67_000.0)  # nothing 2% further out of the money
    market = V1Market(end=end_of(0) + 1, strikes=strikes)
    found = screen(state_at(market.build(), START), "bear call", rules(), FEES, EQUITY, QUALITY)
    assert found.candidates == []
    assert found.no_long_leg > 0
