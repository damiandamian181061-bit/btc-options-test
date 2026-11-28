"""Set B benchmarks: what the same capital would have done without v1's rules (Phase 5).

Definitions PROPOSED on 28 Nov 2026, waiting for Damian (docs/progress.md). Cash is the
``no_trade`` strategy (paper USDC earns nothing). They run with ``configs/risk/benchmark.yaml``
(v1's limits off, margin on) and use the same fills, fees and data checks as v1.

- ``btc_hold``: at the start, buy the BTC_USDC perpetual worth the starting capital and hold it
  (fees and funding paid).
- ``straddle``: the at-the-money call and put (one strike, nearest the forward) of the latest
  expiry 7 to 30 days away, sized so premium plus fees is 2% of equity, held to expiry, then
  replaced. ``direction``: ``long`` buys; ``short`` sells; ``signal`` is "IV against realised":
  sell when 30-day implied vol is 3 points or more over realised, buy when 3 points or more
  under, otherwise stay out. ``hedged``: the perpetual offsets the options' delta, rebalanced
  the minute after entry and once a day from 08:00 UTC.
- ``calendar``: sell the at-the-money call of the nearest expiry 7 to 30 days away and buy the
  same strike on the first expiry at least 14 days later; size so the net premium paid plus
  fees is 2% of equity; close both 24 hours before the near expiry.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from optlab.domain.checks import need
from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, ms_to_datetime
from optlab.domain.orders import Direction, Order, Ticket
from optlab.market_data import flags
from optlab.market_data.quality import QualityConfig, load_quality_config
from optlab.simulator.fees import FeeSchedule, load_fees
from optlab.simulator.fills import OPEN, floor_to
from optlab.simulator.market import InstrumentInfo, MarketState
from optlab.strategy.base import GroupView, PortfolioView, register
from optlab.strategy.exits import TIME_EXIT
from optlab.strategy.filters import Signals
from optlab.strategy.rules import V1Rules, load_v1_rules
from optlab.volatility.signals import SignalStore

PERP = "BTC_USDC-PERPETUAL"
HEDGE_HOUR_UTC = 8
FAR_MIN_DAYS = 14  # the calendar's far expiry: at least this long after the near one
ZERO = Decimal(0)


class BtcHold:
    name = "btc_hold"

    def __init__(self, capital: Decimal) -> None:
        self.capital = capital
        self.target: Decimal | None = None

    def on_snapshot(self, state: MarketState, portfolio: PortfolioView) -> Sequence[Ticket]:
        quote = state.underlyings.get(PERP)
        info = state.instruments.get(PERP)
        if quote is None or info is None or quote.ask is None:
            return []
        step = info.min_trade_amount
        if self.target is None:
            self.target = floor_to(self.capital / quote.ask, step)
        left = floor_to(self.target - portfolio.positions.get(PERP, ZERO), step)
        if left <= 0:
            return []
        order = Order(PERP, "buy", left)
        return [Ticket((order,), "open", reason="btc hold", thesis="hold BTC")]


class _Options:
    """What the option benchmarks share: signals, the ATM strike and a tradable-quote check."""

    def __init__(
        self,
        rules: V1Rules,
        fees: FeeSchedule,
        quality: QualityConfig,
        *,
        signals: Signals | None = None,
        budget: Decimal = Decimal("0.02"),
    ) -> None:
        self.rules = rules
        self.fees = fees
        self.quality = quality
        self.signals = signals
        self.budget = budget

    def _flagged(self, state: MarketState) -> bool:
        if self.signals is None:
            self.signals = SignalStore(state.view.source, self.quality)
        return bool(self.signals.at(state.ts_ms).flags)

    def _expiries(self, state: MarketState) -> list[int]:
        """Expiries inside v1's 7 to 30 day window, nearest first."""
        out = {
            i.expiry_ms
            for i in state.instruments.values()
            if i.kind == "option" and i.book == "linear" and i.expiry_ms is not None
        }
        low, high = self.rules.dte_min_days, self.rules.dte_max_days
        return sorted(e for e in out if low <= (e - state.ts_ms) / MS_PER_DAY <= high)

    def _listed(self, state: MarketState, expiry: int, kind: str) -> dict[Decimal, InstrumentInfo]:
        return {
            need(i.strike, i.name): i
            for i in state.instruments.values()
            if i.kind == "option"
            and i.book == "linear"
            and i.expiry_ms == expiry
            and i.option_type == kind
        }

    def _forward(self, state: MarketState, expiry: int) -> Decimal | None:
        future = state.expiry_future(expiry)
        quote = None if future is None else state.underlyings.get(future)
        return state.index if quote is None or quote.mark is None else quote.mark

    def _tradable(
        self, state: MarketState, info: InstrumentInfo, direction: Direction, amount: Decimal
    ) -> bool:
        """v1's liquidity and data-quality checks for one option leg."""
        quote = state.options.get(info.name)
        if quote is None or quote.bid is None or quote.ask is None or quote.bid <= 0:
            return False
        size = quote.ask_size if direction == "buy" else quote.bid_size
        stamp = quote.exchange_ts_ms
        if (
            size < amount
            or (quote.state is not None and quote.state != OPEN)
            or (quote.ask - quote.bid) > self.rules.max_spread_of_mid * (quote.ask + quote.bid) / 2
            or stamp is None
            or state.ts_ms - stamp >= self.rules.max_quote_age_s * 1000
        ):
            return False
        expiry = need(info.expiry_ms, info.name)
        previous = flags.previous_ivs(state.view, [info.name], state.ts_ms).get(info.name)
        if flags.option_flags(quote, expiry, state.ts_ms, previous, self.quality):
            return False
        future = state.expiry_future(expiry)
        underlying = None if future is None else state.underlyings.get(future)
        return not flags.future_flags(underlying, state.ts_ms, self.quality)

    def _fee(self, state: MarketState, price: Decimal, expiry: int) -> Decimal:
        index = need(state.index, "index")
        return self.fees.option_fee(price, index, Decimal(1), expiry, at_ms=state.ts_ms)


class Straddle(_Options):
    name = "straddle"

    def __init__(
        self,
        rules: V1Rules,
        fees: FeeSchedule,
        quality: QualityConfig,
        *,
        direction: Literal["long", "short", "signal"],
        hedged: bool,
        signals: Signals | None = None,
        budget: Decimal = Decimal("0.02"),
    ) -> None:
        super().__init__(rules, fees, quality, signals=signals, budget=budget)
        self.direction = direction
        self.hedged = hedged
        self._hedged_on: tuple[str, int] | None = None  # (straddle, hedging day)

    def on_snapshot(self, state: MarketState, portfolio: PortfolioView) -> Sequence[Ticket]:
        options = [g for g in portfolio.groups if PERP not in g.legs]
        hedges = [g for g in portfolio.groups if PERP in g.legs]
        flagged = self._flagged(state)
        if state.index is None or flagged:
            return []
        if not options:
            if hedges:
                return self._rebalance(state, hedges, ZERO)
            return self._open(state, portfolio)
        return self._hedge(state, options[0], hedges) if self.hedged else []

    def _side(self, state: MarketState) -> Direction | None:
        if self.direction == "long":
            return "buy"
        if self.direction == "short":
            return "sell"
        row = need(self.signals, "signals").at(state.ts_ms)
        if row.atm_iv_30d is None or row.rv_30d is None:
            return None
        gap = row.atm_iv_30d - row.rv_30d
        if gap >= self.rules.iv_minus_rv_min - 1e-9:
            return "sell"
        if gap <= -self.rules.iv_minus_rv_min + 1e-9:
            return "buy"
        return None

    def _open(self, state: MarketState, portfolio: PortfolioView) -> list[Ticket]:
        direction = self._side(state)
        expiries = self._expiries(state)
        if direction is None or not expiries or not portfolio.can_open:
            return []
        expiry = expiries[-1]
        forward = self._forward(state, expiry)
        calls = self._listed(state, expiry, "call")
        puts = self._listed(state, expiry, "put")
        strikes = sorted(set(calls) & set(puts))
        if forward is None or not strikes:
            return []
        strike = min(strikes, key=lambda k: (abs(k - forward), k))
        legs = (calls[strike], puts[strike])
        cost = ZERO
        for leg in legs:
            quote = state.options.get(leg.name)
            if quote is None or quote.ask is None:
                return []
            cost += quote.ask + self._fee(state, quote.ask, expiry)
        step = max(leg.min_trade_amount for leg in legs)
        size = floor_to(self.budget * portfolio.equity / cost, step)
        if size < step or not all(self._tradable(state, leg, direction, size) for leg in legs):
            return []
        word = "long" if direction == "buy" else "short"
        orders = tuple(Order(leg.name, direction, size) for leg in legs)
        thesis = f"{word} straddle at {strike:,.0f} to expiry"
        return [Ticket(orders, "open", reason=f"{word} straddle", thesis=thesis)]

    def _hedge(
        self, state: MarketState, straddle: GroupView, hedges: list[GroupView]
    ) -> list[Ticket]:
        """Once after entry, then once a day from 08:00 UTC."""
        day = (state.ts_ms - HEDGE_HOUR_UTC * MS_PER_HOUR) // MS_PER_DAY
        done = self._hedged_on
        if done is not None and done == (straddle.group_id, day):
            return []
        hedged_already = done is not None and done[0] == straddle.group_id
        if hedged_already and ms_to_datetime(state.ts_ms).hour < HEDGE_HOUR_UTC:
            return []
        delta = ZERO
        for name, qty in straddle.legs.items():
            quote = state.options.get(name)
            if quote is None or quote.delta is None:
                return []  # expired or unquoted: try again next minute
            delta += qty * Decimal(repr(quote.delta))
        self._hedged_on = (straddle.group_id, day)
        return self._rebalance(state, hedges, -delta)

    def _rebalance(
        self, state: MarketState, hedges: list[GroupView], target: Decimal
    ) -> list[Ticket]:
        """Tickets that move the perpetual position to ``target`` BTC."""
        info = state.instruments.get(PERP)
        if info is None:
            return []
        step = info.min_trade_amount
        current = sum((g.legs[PERP] for g in hedges), ZERO)
        change = target - current
        left = floor_to(abs(change), step)
        if left <= 0:
            return []
        direction: Direction = "buy" if change > 0 else "sell"
        tickets: list[Ticket] = []
        for group in sorted(hedges, key=lambda g: g.opened_ms):
            held = group.legs[PERP]
            if left > 0 and (held > 0) != (change > 0):
                amount = min(left, abs(held))
                order = Order(PERP, direction, amount)
                tickets.append(Ticket((order,), "close", group_id=group.group_id, reason="rehedge"))
                left -= amount
        if left > 0:
            order = Order(PERP, direction, left)
            tickets.append(Ticket((order,), "open", reason="hedge", thesis="delta hedge"))
        return tickets


class Calendar(_Options):
    name = "calendar"

    def on_snapshot(self, state: MarketState, portfolio: PortfolioView) -> Sequence[Ticket]:
        if state.index is None or self._flagged(state):
            return []
        if portfolio.groups:
            return self._close(state, portfolio.groups[0])
        return self._open(state, portfolio)

    def _open(self, state: MarketState, portfolio: PortfolioView) -> list[Ticket]:
        expiries = self._expiries(state)
        if not expiries or not portfolio.can_open:
            return []
        near = expiries[0]
        later = sorted(
            {
                i.expiry_ms
                for i in state.instruments.values()
                if i.kind == "option"
                and i.book == "linear"
                and i.expiry_ms is not None
                and i.expiry_ms - near >= FAR_MIN_DAYS * MS_PER_DAY
            }
        )
        forward = self._forward(state, near)
        if not later or forward is None:
            return []
        near_calls = self._listed(state, near, "call")
        far_calls = self._listed(state, later[0], "call")
        strikes = sorted(set(near_calls) & set(far_calls))
        if not strikes:
            return []
        strike = min(strikes, key=lambda k: (abs(k - forward), k))
        short, long_ = near_calls[strike], far_calls[strike]
        sell = state.options.get(short.name)
        buy = state.options.get(long_.name)
        if sell is None or buy is None or sell.bid is None or buy.ask is None:
            return []
        cost = buy.ask - sell.bid
        cost += self._fee(state, sell.bid, near) + self._fee(state, buy.ask, later[0])
        step = max(short.min_trade_amount, long_.min_trade_amount)
        if cost <= 0:
            return []
        size = floor_to(self.budget * portfolio.equity / cost, step)
        if size < step or not (
            self._tradable(state, short, "sell", size) and self._tradable(state, long_, "buy", size)
        ):
            return []
        orders = (Order(short.name, "sell", size), Order(long_.name, "buy", size))
        thesis = f"calendar at {strike:,.0f}: the near call decays faster than the far one"
        return [Ticket(orders, "open", reason="calendar", thesis=thesis)]

    def _close(self, state: MarketState, group: GroupView) -> list[Ticket]:
        expiries = {n: state.instruments[n].expiry_ms for n in group.legs if n in state.instruments}
        shorts = [n for n, q in group.legs.items() if q < 0]
        if shorts:
            near = expiries.get(shorts[0])
            if near is None or state.ts_ms < near - self.rules.time_exit_hours * MS_PER_HOUR:
                return []
        orders = tuple(
            Order(n, "buy" if q < 0 else "sell", abs(q)) for n, q in sorted(group.legs.items())
        )
        if len({o.amount for o in orders}) != 1:
            orders = orders[:1]
        return [Ticket(orders, "close", group_id=group.group_id, reason=TIME_EXIT)]


def _common(params: Mapping[str, Any]) -> tuple[V1Rules, FeeSchedule, QualityConfig]:
    config_dir = Path(params.get("config_dir", "configs"))
    fees = load_fees(config_dir).scaled(Decimal(str(params.get("fee_multiplier", "1"))))
    return load_v1_rules(config_dir), fees, load_quality_config(config_dir)


@register("btc_hold")
def _btc_hold(params: Mapping[str, Any], seed: int) -> BtcHold:
    return BtcHold(Decimal(str(params.get("capital", "100000"))))


@register("straddle")
def _straddle(params: Mapping[str, Any], seed: int) -> Straddle:
    rules, fees, quality = _common(params)
    return Straddle(
        rules, fees, quality, direction=params["direction"], hedged=bool(params["hedged"])
    )


@register("calendar")
def _calendar(params: Mapping[str, Any], seed: int) -> Calendar:
    return Calendar(*_common(params))
