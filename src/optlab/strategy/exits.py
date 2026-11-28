"""The v1 exits: take profit, stop loss and the time exit.

Checked every minute on the executable price to buy the spread back (the short's ask less the
long's bid), before fees, from quotes that could fill: both sides needed present, the books open,
not crossed, and under 2 minutes old. With unusable quotes nothing is sent; the check repeats
the next minute. If nobody bids for the long leg (common for far strikes near expiry), the
spread can only be closed by buying back the short alone, the long being worth nothing at the
bid (``close_short_alone_when_long_unbid``); the long then runs to expiry.

``exit_protection`` (configs/strategies/v1.yaml) guards against exits on absurd quotes:
``mark_stop`` judges the stop on Deribit's mark (the fill is still at bid/ask) and never pays
more than the width, the most the spread can cost at expiry; ``liquid_quotes`` waits until each
leg's bid-ask is within the entry limit; ``none`` acts on any bid/ask.
"""

from decimal import Decimal

from optlab.domain.clock import MS_PER_HOUR
from optlab.simulator.fills import OPEN
from optlab.simulator.market import Quote
from optlab.strategy.rules import V1Rules

TAKE_PROFIT = "take profit"
STOP_LOSS = "stop loss"
TIME_EXIT = "time exit"


def long_unbid(long_: Quote) -> bool:
    return long_.bid is None or long_.bid_size <= 0


def buyback_price(
    short: Quote | None,
    long_: Quote | None,
    ts_ms: int,
    max_age_s: float,
    *,
    short_alone: bool = False,
) -> tuple[Decimal | None, str]:
    """Price per BTC to close the spread now, or why it can't be closed. ``short_alone``: with
    no bid for the long leg, the price is the short's ask (only the short is bought back)."""
    if short is None or long_ is None:
        return None, "a leg has no quote"
    if short.ask is None:
        return None, f"{short.name}: no ask"
    if long_unbid(long_) and not short_alone:
        return None, f"{long_.name}: no bid"
    for leg in (short, long_):
        if leg.state is not None and leg.state != OPEN:
            return None, f"{leg.name}: book {leg.state}"
        if leg.bid is not None and leg.ask is not None and leg.bid >= leg.ask:
            return None, f"{leg.name}: crossed book"
        if leg.exchange_ts_ms is None or ts_ms - leg.exchange_ts_ms >= max_age_s * 1000:
            return None, f"{leg.name}: quote 2 minutes old or more"
    if long_unbid(long_) or long_.bid is None:
        return short.ask, ""
    return short.ask - long_.bid, ""


def exit_reason(
    ts_ms: int,
    expiry_ms: int,
    credit: Decimal,
    buyback: Decimal | None,
    rules: V1Rules,
    *,
    take_profit: bool = True,
    stop_loss: bool = True,
    time_exit: bool = True,
    stop_value: Decimal | None = None,
    stop_on_value: bool = False,
) -> str | None:
    """Which exit, if any, applies: the price rules first, then the time exit. ``credit`` is
    what the spread was sold for, per BTC, before fees. With ``stop_on_value`` the stop is
    judged on ``stop_value`` (the spread at mark) instead of the executable ``buyback``."""
    judged = stop_value if stop_on_value else buyback
    if buyback is not None:
        if take_profit and buyback <= rules.take_profit_of_credit * credit:
            return TAKE_PROFIT
        if stop_loss and judged is not None and judged >= rules.stop_loss_of_credit * credit:
            return STOP_LOSS
    if time_exit and ts_ms >= expiry_ms - rules.time_exit_hours * MS_PER_HOUR:
        return TIME_EXIT
    return None
