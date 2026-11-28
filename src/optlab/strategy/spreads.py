"""The v1 candidate generator: every credit spread of one side, and why each fails a rule.

For each BTC_USDC expiry 7 to 30 days away, each option of the side's type whose |delta|
(Deribit's, checked against ours in Phase 3) is 0.15 to 0.30 is a short leg; its long leg is the
nearest listed strike further out that is 2% to 6% of the forward away (the forward: the
expiry's future mark). A candidate passes only if every check does:

- both legs two-sided, the book open, bid-ask at most 10% of mid, quote under 2 minutes old;
- no data-quality flag on either option or on the expiry's future (``optlab.market_data.flags``);
- credit at executable prices (short bid - long ask), after both trading fees, at least 20% of
  the width;
- size from the 2% rule, with the maximum loss counted as the risk gateway counts it (width -
  credit + entry fees + the fees to close both legs), floored to the minimum amount;
- the top of the book (short bid size, long ask size) at least that size.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from optlab.domain.checks import need
from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR
from optlab.market_data import flags
from optlab.market_data.quality import QualityConfig
from optlab.simulator.fees import FeeSchedule
from optlab.simulator.fills import OPEN, floor_to
from optlab.simulator.market import InstrumentInfo, MarketState, Quote
from optlab.strategy.rules import Side, V1Rules, option_type_of

ZERO = Decimal(0)


@dataclass(frozen=True)
class Candidate:
    side: Side
    expiry_ms: int
    forward: Decimal
    short: str
    long: str
    short_strike: Decimal
    long_strike: Decimal
    short_delta: float
    credit: Decimal | None  # short bid - long ask, per BTC, before fees
    fees: Decimal  # both entry trading fees, per BTC
    size: Decimal  # BTC
    max_loss_per_btc: Decimal | None
    failures: tuple[str, ...]

    @property
    def width(self) -> Decimal:
        return abs(self.short_strike - self.long_strike)

    @property
    def ok(self) -> bool:
        return not self.failures

    @property
    def net_credit(self) -> Decimal:
        """Credit after the entry fees, per BTC."""
        return need(self.credit, f"{self.short} credit") - self.fees


@dataclass
class Screen:
    candidates: list[Candidate] = field(default_factory=list)
    short_legs: int = 0  # short legs in the delta band and the expiry window
    no_long_leg: int = 0  # of those, with no listed strike 2% to 6% further out


@dataclass(frozen=True)
class _Pair:
    expiry_ms: int
    forward: Decimal
    future: str | None
    short: InstrumentInfo
    long: InstrumentInfo
    delta: float


def screen(
    state: MarketState,
    side: Side,
    rules: V1Rules,
    fees: FeeSchedule,
    equity: Decimal,
    quality: QualityConfig,
) -> Screen:
    """Every candidate spread of ``side`` at this minute."""
    out = Screen()
    if state.index is None:
        return out
    pairs = _pairs(state, side, rules, out)
    if not pairs:
        return out
    names = {p.short.name for p in pairs} | {p.long.name for p in pairs}
    previous = flags.previous_ivs(state.view, names, state.ts_ms)
    for pair in pairs:
        out.candidates.append(
            _check(state, state.index, side, pair, rules, fees, equity, quality, previous)
        )
    return out


def _pairs(state: MarketState, side: Side, rules: V1Rules, out: Screen) -> list[_Pair]:
    option_type = option_type_of(side)
    ts = state.ts_ms
    by_expiry: dict[int, list[InstrumentInfo]] = defaultdict(list)
    for info in state.instruments.values():
        if info.kind != "option" or info.option_type != option_type or info.book != rules.book:
            continue
        expiry = need(info.expiry_ms, f"{info.name} expiry")
        days = (expiry - ts) / MS_PER_DAY
        if not rules.dte_min_days <= days <= rules.dte_max_days:
            continue
        if expiry - ts < rules.no_entry_within_hours * MS_PER_HOUR:
            continue
        by_expiry[expiry].append(info)
    pairs: list[_Pair] = []
    for expiry in sorted(by_expiry):
        legs = sorted(by_expiry[expiry], key=lambda i: need(i.strike, f"{i.name} strike"))
        future = state.expiry_future(expiry)
        future_quote = None if future is None else state.underlyings.get(future)
        for short in legs:
            quote = state.options.get(short.name)
            if quote is None or quote.delta is None:
                continue
            if not rules.short_delta_min <= abs(quote.delta) <= rules.short_delta_max:
                continue
            out.short_legs += 1
            forward = (
                future_quote.mark
                if future_quote is not None and future_quote.mark is not None
                else quote.underlying_price
            )
            strike = need(short.strike, f"{short.name} strike")
            further = [
                o
                for o in legs
                if forward is not None
                and _further_out(option_type, strike, need(o.strike, o.name))
                and rules.width_min_of_forward * forward
                <= abs(strike - need(o.strike, o.name))
                <= rules.width_max_of_forward * forward
            ]
            if forward is None or not further:
                out.no_long_leg += 1
                continue
            long_ = min(further, key=lambda o: abs(strike - need(o.strike, o.name)))
            pairs.append(_Pair(expiry, forward, future, short, long_, quote.delta))
    return pairs


def _further_out(option_type: str, short: Decimal, other: Decimal) -> bool:
    return other < short if option_type == "put" else other > short


def _leg_failures(
    quote: Quote | None,
    label: str,
    expiry_ms: int,
    ts_ms: int,
    rules: V1Rules,
    quality: QualityConfig,
    previous_iv: float | None,
) -> list[str]:
    if quote is None:
        return [f"{label}: no quote"]
    out: list[str] = []
    bid, ask = quote.bid, quote.ask
    if bid is None or ask is None or bid <= 0 or ask <= 0:
        out.append(f"{label}: not two-sided")
    elif bid < ask and (ask - bid) > rules.max_spread_of_mid * (ask + bid) / 2:
        out.append(f"{label}: bid-ask over {rules.max_spread_of_mid:.0%} of mid")
    if quote.state is not None and quote.state != OPEN:
        out.append(f"{label}: book {quote.state}")
    stamp = quote.exchange_ts_ms
    if stamp is None or ts_ms - stamp >= rules.max_quote_age_s * 1000:
        out.append(f"{label}: quote 2 minutes old or more")
    out.extend(
        f"{label}: data flag {f}"
        for f in flags.option_flags(quote, expiry_ms, ts_ms, previous_iv, quality)
    )
    return out


def _check(
    state: MarketState,
    index: Decimal,
    side: Side,
    pair: _Pair,
    rules: V1Rules,
    fees: FeeSchedule,
    equity: Decimal,
    quality: QualityConfig,
    previous: dict[str, float],
) -> Candidate:
    ts = state.ts_ms
    short = state.options.get(pair.short.name)
    long_ = state.options.get(pair.long.name)
    failures = _leg_failures(
        short, "short leg", pair.expiry_ms, ts, rules, quality, previous.get(pair.short.name)
    )
    failures += _leg_failures(
        long_, "long leg", pair.expiry_ms, ts, rules, quality, previous.get(pair.long.name)
    )
    future = None if pair.future is None else state.underlyings.get(pair.future)
    failures += [f"future: data flag {f}" for f in flags.future_flags(future, ts, quality)]
    short_strike = need(pair.short.strike, f"{pair.short.name} strike")
    long_strike = need(pair.long.strike, f"{pair.long.name} strike")
    width = abs(short_strike - long_strike)
    credit: Decimal | None = None
    entry_fees = ZERO
    loss: Decimal | None = None
    size = ZERO
    if short is not None and long_ is not None and short.bid is not None and long_.ask is not None:
        credit = short.bid - long_.ask
        for price in (short.bid, long_.ask):
            entry_fees += fees.option_fee(price, index, Decimal(1), pair.expiry_ms, at_ms=ts)
        if credit <= 0:
            failures.append("no credit")
        elif credit - entry_fees < rules.min_credit_of_width * width:
            failures.append("credit after fees under the minimum")
        close_fees = 2 * fees.trading["linear"].taker * index * fees.multiplier
        loss = width - credit + entry_fees + close_fees
        step = max(pair.short.min_trade_amount, pair.long.min_trade_amount)
        if loss > 0:
            size = floor_to(rules.risk_per_spread_of_equity * equity / loss, step)
        if size < step:
            failures.append("too small to trade")
        elif short.bid_size < size or long_.ask_size < size:
            failures.append("top of book under the order size")
    return Candidate(
        side=side,
        expiry_ms=pair.expiry_ms,
        forward=pair.forward,
        short=pair.short.name,
        long=pair.long.name,
        short_strike=short_strike,
        long_strike=long_strike,
        short_delta=pair.delta,
        credit=credit,
        fees=entry_fees,
        size=size,
        max_loss_per_btc=loss,
        failures=tuple(failures),
    )
