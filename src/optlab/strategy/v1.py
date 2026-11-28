"""``v1``: the fixed-rule credit-spread strategy, and its variants (Phase 5).

Every minute, first the exits of each open spread (``optlab.strategy.exits``; once part of an
exit has filled, the rest is closed whatever the price does next), then at most one new entry:

1. the risk monitors allow new trades, and no global data-quality flag is on;
2. (event variant) not within 24 hours before a US rate decision;
3. fewer than 2 spreads opened this UTC day;
4. no shock in the last 24 hours;
5. 30-day implied vol at least 3 points over realised vol;
6. the trend picks the side; a side stopped out in the last 24 hours is paused;
7. candidates that pass every entry rule (``optlab.strategy.spreads``), not already open;
8. the selector ranks them (``optlab.selector.fixed``); the best the risk limits allow is sent.

``V1Variant`` switches single parts off or swaps them, for the benchmarks and hypotheses. The
strategy counts why each minute traded nothing (``blocked``), why candidates failed
(``failures``) and how many passed in each screened minute (``choices``), for the report.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, floor_ms, ms_to_datetime
from optlab.domain.orders import Order, Ticket
from optlab.market_data.quality import QualityConfig, load_quality_config
from optlab.selector.fixed import (
    ClosestDeltaSelector,
    ObjectiveSelector,
    RandomSelector,
    SelectionContext,
    Selector,
)
from optlab.simulator.fees import FeeSchedule, load_fees
from optlab.simulator.market import MarketState, Quote
from optlab.strategy.base import GroupView, PortfolioView, register
from optlab.strategy.exits import STOP_LOSS, buyback_price, exit_reason, long_unbid
from optlab.strategy.filters import ShockFilter, Signals, event_block, trend_side, volatility_ok
from optlab.strategy.rules import SIDES, Side, V1Rules, load_events, load_v1_rules
from optlab.strategy.spreads import Candidate, screen
from optlab.volatility.signals import SignalRow, SignalStore


class V1Variant(BaseModel):
    """What a benchmark or hypothesis changes in v1; the defaults are v1 itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    vol_filter: bool = True
    shock_filter: bool = True
    event_skip: bool = False
    # trend: the side the trend picks; either: the best spread of both sides, one at a time;
    # both: one spread on each side at every entry.
    sides: Literal["trend", "either", "both"] = "trend"
    take_profit: bool = True
    stop_loss: bool = True
    time_exit: bool = True
    selector: Literal["objective", "random", "closest_delta"] = "objective"


class V1Strategy:
    name = "v1"

    def __init__(
        self,
        rules: V1Rules,
        variant: V1Variant,
        fees: FeeSchedule,
        quality: QualityConfig,
        *,
        signals: Signals | None = None,
        seed: int = 0,
        events: Sequence[int] = (),
    ) -> None:
        self.rules = rules
        self.variant = variant
        self.fees = fees
        self.quality = quality
        self.signals = signals
        self.events = tuple(events)
        self.selector: Selector = (
            RandomSelector(seed)
            if variant.selector == "random"
            else ClosestDeltaSelector(rules)
            if variant.selector == "closest_delta"
            else ObjectiveSelector(rules)
        )
        self.blocked: Counter[str] = Counter()  # why a minute opened nothing (or "entered")
        self.failures: Counter[str] = Counter()  # candidate failures, in minutes screened
        self.choices: Counter[int] = Counter()  # screened minutes by number of passing spreads
        self._shock: ShockFilter | None = None
        self._size: dict[str, Decimal] = {}  # each spread's size when first seen
        self._side: dict[str, Side] = {}
        self._expiry: dict[str, int] = {}
        self._width: dict[str, Decimal] = {}
        self._exiting: dict[str, str] = {}  # the reason of the last close sent
        self._stopped: dict[Side, int] = {}  # the last minute a stop loss was sent

    def on_snapshot(self, state: MarketState, portfolio: PortfolioView) -> Sequence[Ticket]:
        if self.signals is None:
            self.signals = SignalStore(state.view.source, self.quality)
        for group in portfolio.groups:
            self._remember(group, state)
        exits = [t for g in portfolio.groups if (t := self._exit(g, state)) is not None]
        return [*exits, *self._entries(state, portfolio, self.signals)]

    # ------------------------------------------------------------------ exits

    def _remember(self, group: GroupView, state: MarketState) -> None:
        if group.group_id in self._size:
            return
        for name, qty in group.legs.items():
            info = state.instruments.get(name)
            if qty < 0 and info is not None and info.expiry_ms is not None:
                self._size[group.group_id] = abs(qty)
                self._expiry[group.group_id] = info.expiry_ms
                self._side[group.group_id] = (
                    "bull put" if info.option_type == "put" else "bear call"
                )
                strikes = [
                    i.strike
                    for n in group.legs
                    if (i := state.instruments.get(n)) is not None and i.strike is not None
                ]
                self._width[group.group_id] = max(strikes) - min(strikes)

    def _exit(self, group: GroupView, state: MarketState) -> Ticket | None:
        gid = group.group_id
        short = [n for n, q in group.legs.items() if q < 0]
        long_ = [n for n, q in group.legs.items() if q > 0]
        if len(short) != 1 or len(long_) != 1 or gid not in self._expiry:
            return None
        size = abs(group.legs[short[0]])
        near = state.options.get(short[0])
        far = state.options.get(long_[0])
        price, _ = buyback_price(
            near,
            far,
            state.ts_ms,
            self.rules.max_quote_age_s,
            short_alone=self.rules.close_short_alone_when_long_unbid,
        )
        if price is None or near is None or far is None:
            return None  # nothing that could fill: look again next minute
        protection = self.rules.exit_protection
        if protection == "liquid_quotes" and not self._liquid(near, far):
            return None
        if size < self._size[gid]:
            reason: str | None = self._exiting[gid]  # part filled: close the rest
        else:
            credit = -sum(group.entry.values(), Decimal(0)) / size
            at_mark = None if near.mark is None or far.mark is None else near.mark - far.mark
            reason = exit_reason(
                state.ts_ms,
                self._expiry[gid],
                credit,
                price,
                self.rules,
                take_profit=self.variant.take_profit,
                stop_loss=self.variant.stop_loss,
                time_exit=self.variant.time_exit,
                stop_value=at_mark,
                stop_on_value=protection == "mark_stop",
            )
        if reason is None:
            return None
        if protection == "mark_stop" and price > self._width[gid]:
            return None  # dearer than the most it can cost at expiry: wait
        self._exiting[gid] = reason
        if reason == STOP_LOSS and gid in self._side:
            self._stopped[self._side[gid]] = state.ts_ms
        buy = Order(short[0], "buy", size)
        if long_unbid(far):  # sell nothing: the long is left to expire
            return Ticket((buy,), "close", group_id=gid, reason=reason)
        orders = (buy, Order(long_[0], "sell", size))
        return Ticket(orders, "close", group_id=gid, reason=reason)

    def _liquid(self, short: Quote, long_: Quote) -> bool:
        """Each leg's bid-ask within the entry limit (an unbid long left to expire aside)."""
        legs = (short,) if long_unbid(long_) else (short, long_)
        limit = self.rules.max_spread_of_mid
        return all(
            q.bid is not None and q.ask is not None and q.ask - q.bid <= limit * (q.ask + q.bid) / 2
            for q in legs
        )

    # ------------------------------------------------------------------ entries

    def _no(self, why: str) -> list[Ticket]:
        self.blocked[why] += 1
        return []

    def _entries(
        self, state: MarketState, portfolio: PortfolioView, signals: Signals
    ) -> list[Ticket]:
        rules, variant, ts = self.rules, self.variant, state.ts_ms
        if not portfolio.can_open:
            return self._no("risk monitors")
        row = signals.at(ts)
        if row.flags:
            return self._no("data flags")
        if variant.event_skip and event_block(ts, self.events, rules.event_pause_hours):
            return self._no("event")
        today = floor_ms(ts, MS_PER_DAY)
        opened = sum(1 for g in (*portfolio.groups, *portfolio.history) if g.opened_ms >= today)
        slots = rules.max_new_per_day - opened
        if slots <= 0:
            return self._no("pace")
        if row.index is None or not self._has_signals(row):
            return self._no("no signals")
        if variant.shock_filter:
            if self._shock is None:
                self._shock = ShockFilter(rules, signals)
            if self._shock.blocked(ts):
                return self._no("shock")
        if variant.vol_filter and not volatility_ok(row, rules):
            return self._no("volatility")
        if variant.sides == "trend":
            side = trend_side(row)
            if side is None:
                return self._no("trend")
            sides: tuple[Side, ...] = (side,)
        else:
            sides = SIDES
        sides = tuple(s for s in sides if s not in self._cooling(ts))
        if not sides:
            return self._no("cooldown")
        open_pairs = {frozenset(g.instruments) for g in portfolio.groups}
        found: dict[Side, list[Candidate]] = {}
        for side in sides:
            result = screen(state, side, rules, self.fees, portfolio.equity, self.quality)
            self.failures.update(f for c in result.candidates for f in c.failures)
            found[side] = [
                c
                for c in result.candidates
                if c.ok
                and not (
                    rules.one_open_spread_per_strikes and frozenset((c.short, c.long)) in open_pairs
                )
            ]
        self.choices[sum(len(passing) for passing in found.values())] += 1
        if not any(found.values()):
            return self._no("no candidate")
        context = SelectionContext(ts, float(row.index), row.rv_30d, self.fees)
        # "both" picks one spread on each side; otherwise one spread from all the candidates.
        pools = (
            list(found.values())
            if variant.sides == "both"
            else [[c for side in sides for c in found[side]]]
        )
        tickets: list[Ticket] = []
        ranked_any = False
        for pool in pools:
            ranked = self.selector.rank(pool, context)
            ranked_any = ranked_any or bool(ranked)
            for scored in ranked:
                ticket = self._ticket(scored.candidate)
                if not portfolio.check(ticket):
                    tickets.append(ticket)
                    break
            if len(tickets) >= slots:
                break
        if not tickets:
            return self._no("risk limits" if ranked_any else "objective")
        self.blocked["entered"] += len(tickets)
        return tickets

    def _has_signals(self, row: SignalRow) -> bool:
        v = self.variant
        if v.vol_filter and (row.atm_iv_30d is None or row.rv_30d is None):
            return False
        if v.selector == "objective" and row.rv_30d is None:
            return False
        return not (v.sides == "trend" and row.average is None)

    def _cooling(self, ts_ms: int) -> set[Side]:
        """Sides with a stop loss sent in the last 24 hours."""
        pause = self.rules.cooldown_hours * MS_PER_HOUR
        return {side for side, at in self._stopped.items() if ts_ms - at < pause}

    def _ticket(self, c: Candidate) -> Ticket:
        when = ms_to_datetime(c.expiry_ms)
        where = "above" if c.side == "bull put" else "below"
        thesis = (
            f"BTC stays {where} {c.short_strike:,.0f} until expiry on "
            f"{when.day} {when:%b %Y %H:%M} UTC"
            + ("; buy back at half the credit." if self.variant.take_profit else ".")
        )
        return Ticket(
            (Order(c.short, "sell", c.size), Order(c.long, "buy", c.size)),
            "open",
            reason=f"{self.name} entry: {c.side}",
            thesis=thesis,
        )


@register("v1")
def _v1(params: Mapping[str, Any], seed: int) -> V1Strategy:
    """Params: ``variant`` (V1Variant fields), ``rules`` (overrides of v1.yaml), ``config_dir``,
    ``fee_multiplier`` (so the entry rules see the same fees the run charges)."""
    extra = set(params) - {"variant", "rules", "config_dir", "fee_multiplier"}
    if extra:
        raise ValueError(f"unknown v1 parameters: {sorted(extra)}")
    config_dir = Path(params.get("config_dir", "configs"))
    base = load_v1_rules(config_dir)
    rules = V1Rules.model_validate({**base.model_dump(), **params.get("rules", {})})
    variant = V1Variant(**params.get("variant", {}))
    fees = load_fees(config_dir).scaled(Decimal(str(params.get("fee_multiplier", "1"))))
    events = load_events(config_dir).times_ms() if variant.event_skip else ()
    return V1Strategy(
        rules, variant, fees, load_quality_config(config_dir), seed=seed, events=events
    )
