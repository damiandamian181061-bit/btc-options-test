"""The testnet copy of the paper ledger (Damian's rules, 28 Nov 2026).

The paper ledger decides and books (``optlab.simulator.live``). This sends the same trades to
Deribit testnet, at the production prices, and records what testnet filled in a second ledger.
Nothing here feeds back into a decision.

- **Entry** (a spread the paper ledger opened this minute): one combo order for the spread;
  whatever doesn't fill goes leg by leg, the protective (long) leg first, then the short only
  for the long that filled, so testnet never holds an unhedged short. An unmatched long is sold
  straight back. Entries are tried **once**, and not at all when the service is running late or
  the kill switch is on.
- **Exit** (the paper ledger holds less than testnet): combo first, then the short bought back
  before the long is sold, never selling a long whose short is still open. Retried **every live
  minute** until testnet matches, or the options expire.
- Every order is a limit at the production bid or ask, immediate-or-cancel, rounded to testnet's
  tick away from crossing further. Leg orders that shrink testnet's position are reduce-only
  (testnet nets positions per option, across spreads).
- An order whose reply is lost is looked up by its label before anything else is done for that
  spread, so nothing is ever sent twice.
- Expired options are booked at testnet's own delivery price.
"""

import http.client
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Protocol

from optlab.domain.clock import datetime_to_ms
from optlab.execution.testnet import (
    Combo,
    Direction,
    TestnetClient,
    TestnetError,
    TradeFill,
    leg_fills,
)
from optlab.ledger.books import intrinsic
from optlab.simulator.fees import FeeSchedule

logger = logging.getLogger(__name__)

ZERO = Decimal(0)
UNKNOWN_AFTER_MS = 120_000  # an order testnet has never heard of after this was never sent
NETWORK_ERRORS = (OSError, http.client.HTTPException)

Quotes = Mapping[str, tuple[Decimal | None, Decimal | None]]  # production (bid, ask)
Legs = Mapping[str, Decimal]  # signed BTC per instrument


@dataclass(frozen=True)
class OrderRow:
    """One testnet order (``testnet_orders``)."""

    label: str
    run_id: str
    group_id: str
    ts_ms: int  # the paper minute whose prices it used
    sent_ms: int
    purpose: str  # entry, exit or unwind
    instrument: str  # an option, or a combo
    direction: str
    amount: Decimal
    price: Decimal
    reduce_only: bool
    status: str  # sending, filled, partial, unfilled, rejected, not sent, unknown
    filled: Decimal = ZERO
    order_id: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class TradeRow:
    """One testnet trade or settlement (``testnet_trades``)."""

    trade_id: str
    run_id: str
    label: str | None
    group_id: str
    ts_ms: int
    instrument: str
    direction: str
    amount: Decimal
    price: Decimal
    fee: Decimal
    kind: str = "trade"  # trade or settlement


class CopyStore(Protocol):
    def add_order(self, row: OrderRow) -> None: ...

    def update_order(self, row: OrderRow) -> None: ...

    def pending_orders(self, run_id: str) -> list[OrderRow]: ...

    def entry_attempted(self, run_id: str, group_id: str) -> bool: ...

    def order_count(self, run_id: str) -> int: ...

    def add_trades(self, rows: list[TradeRow]) -> None: ...

    def holdings(self, run_id: str) -> dict[str, dict[str, Decimal]]: ...


@dataclass
class MemoryCopyStore:
    """The store in memory (tests)."""

    orders: dict[str, OrderRow] = field(default_factory=dict)
    trades: list[TradeRow] = field(default_factory=list)

    def add_order(self, row: OrderRow) -> None:
        if row.label in self.orders:
            raise ValueError(f"label {row.label} used twice")
        self.orders[row.label] = row

    def update_order(self, row: OrderRow) -> None:
        self.orders[row.label] = row

    def pending_orders(self, run_id: str) -> list[OrderRow]:
        return [o for o in self.orders.values() if o.run_id == run_id and o.status == "sending"]

    def entry_attempted(self, run_id: str, group_id: str) -> bool:
        return any(
            o.run_id == run_id and o.group_id == group_id and o.purpose == "entry"
            for o in self.orders.values()
        )

    def order_count(self, run_id: str) -> int:
        return sum(1 for o in self.orders.values() if o.run_id == run_id)

    def add_trades(self, rows: list[TradeRow]) -> None:
        known = {t.trade_id for t in self.trades}
        self.trades.extend(r for r in rows if r.trade_id not in known)

    def holdings(self, run_id: str) -> dict[str, dict[str, Decimal]]:
        out: dict[str, dict[str, Decimal]] = {}
        for t in self.trades:
            if t.run_id == run_id:
                legs = out.setdefault(t.group_id, {})
                signed = t.amount if t.direction == "buy" else -t.amount
                legs[t.instrument] = legs.get(t.instrument, ZERO) + signed
        return {g: {n: q for n, q in legs.items() if q} for g, legs in out.items()}


@dataclass(frozen=True)
class CopyMinute:
    """What one live paper minute hands to the copier."""

    ts_ms: int
    entries: Mapping[str, Legs]  # spreads opened in this minute: signed amounts
    paper: Mapping[str, Legs]  # every paper trade's legs now (closed legs 0 or absent)
    quotes: Quotes  # production bid and ask at this minute
    entries_blocked: str = ""  # why no entry may be sent (late, kill switch)


def expiry_of(instrument: str) -> int:
    """08:00 UTC of an option's expiry, from its name (``BTC_USDC-4DEC26-62000-C``)."""
    day = datetime.strptime(instrument.split("-")[1], "%d%b%y").replace(tzinfo=UTC)
    return datetime_to_ms(day.replace(hour=8))


def _expiry_date(instrument: str) -> date:
    return datetime.strptime(instrument.split("-")[1], "%d%b%y").replace(tzinfo=UTC).date()


def _strike(instrument: str) -> Decimal:
    return Decimal(instrument.split("-")[2])


def round_to_tick(price: Decimal, tick: Decimal, direction: str) -> Decimal:
    """Down for a buy, up for a sell: never further across the book than the price asked."""
    rounding = ROUND_FLOOR if direction == "buy" else ROUND_CEILING
    return (price / tick).to_integral_value(rounding=rounding) * tick


def _leg_price(quotes: Quotes, instrument: str, direction: str) -> Decimal | None:
    bid, ask = quotes.get(instrument, (None, None))
    price = ask if direction == "buy" else bid
    return price if price is not None and price > 0 else None


@dataclass
class Copier:
    client: TestnetClient
    store: CopyStore
    run_id: str
    clock_ms: Callable[[], int]
    fees: FeeSchedule

    # ------------------------------------------------------------------ one minute

    def minute(self, m: CopyMinute) -> None:
        self.resolve()
        self.settle(m.ts_ms)
        waiting = {o.group_id for o in self.store.pending_orders(self.run_id)}
        holdings = self.store.holdings(self.run_id)
        for group_id in sorted(holdings):
            if group_id not in m.entries and group_id not in waiting and holdings[group_id]:
                self._reduce(group_id, m)
        for group_id, legs in m.entries.items():
            if self.store.entry_attempted(self.run_id, group_id):
                continue
            if m.entries_blocked:
                self._record_missed(group_id, legs, m)
                continue
            self._enter(group_id, legs, m)
            if not self._waiting(group_id):
                self._reduce(group_id, m)  # an unmatched long goes straight back

    def missed(self, m: CopyMinute) -> None:
        """Record entries that were not sent, without sending anything (a late minute)."""
        for group_id, legs in m.entries.items():
            if not self.store.entry_attempted(self.run_id, group_id):
                self._record_missed(group_id, legs, m)

    def _waiting(self, group_id: str) -> bool:
        return any(o.group_id == group_id for o in self.store.pending_orders(self.run_id))

    def _held(self, group_id: str) -> dict[str, Decimal]:
        return self.store.holdings(self.run_id).get(group_id, {})

    # ------------------------------------------------------------------ entries

    def _record_missed(self, group_id: str, legs: Legs, m: CopyMinute) -> None:
        short = min(legs, key=lambda n: legs[n])
        self.store.add_order(
            OrderRow(
                label=self._label(group_id, "entry"), run_id=self.run_id, group_id=group_id,
                ts_ms=m.ts_ms, sent_ms=self.clock_ms(), purpose="entry", instrument=short,
                direction="sell", amount=abs(legs[short]),
                price=_leg_price(m.quotes, short, "sell") or ZERO, reduce_only=False,
                status="not sent", detail=m.entries_blocked,
            )
        )  # fmt: skip
        logger.warning("testnet: no entry for %s: %s", group_id, m.entries_blocked)

    def _enter(self, group_id: str, legs: Legs, m: CopyMinute) -> None:
        shorts = [n for n, q in legs.items() if q < 0]
        longs = [n for n, q in legs.items() if q > 0]
        if len(shorts) != 1 or len(longs) != 1:
            logger.error("testnet: %s is not a two-leg spread; not copied", group_id)
            return
        short, long_ = shorts[0], longs[0]
        size = abs(legs[short])
        if self._combo(group_id, {short: "sell", long_: "buy"}, size, m, "entry"):
            return
        if self._waiting(group_id):
            return
        need = size - self._held(group_id).get(long_, ZERO)
        if need > 0:
            self._leg(group_id, long_, "buy", need, m, "entry")
        if self._waiting(group_id):
            return
        held = self._held(group_id)
        hedged = held.get(long_, ZERO) + held.get(short, ZERO)  # long not yet against a short
        want = min(hedged, size + held.get(short, ZERO))
        if want > 0:
            self._leg(group_id, short, "sell", want, m, "entry")

    # ------------------------------------------------------------------ exits and unwinds

    def _reduce(self, group_id: str, m: CopyMinute) -> None:
        """Bring testnet's position in one spread down to what the paper ledger holds."""
        held = {n: q for n, q in self._held(group_id).items() if expiry_of(n) > m.ts_ms}
        if not held:
            return
        paper = m.paper.get(group_id, {})
        shorts = [n for n, q in held.items() if q < 0]
        longs = [n for n, q in held.items() if q > 0]
        paper_short = sum((max(ZERO, -q) for q in paper.values()), ZERO)
        held_short = sum((-held[n] for n in shorts), ZERO)
        purpose = "unwind" if paper_short > 0 and paper_short >= held_short else "exit"

        def short_excess(name: str, now: Mapping[str, Decimal]) -> Decimal:
            q = -min(ZERO, now.get(name, ZERO))
            return q - min(q, max(ZERO, -paper.get(name, ZERO)))

        def long_excess(name: str, now: Mapping[str, Decimal], short_left: Decimal) -> Decimal:
            q = max(ZERO, now.get(name, ZERO))
            keep = short_left
            if paper_short == 0:  # a long the paper ledger keeps to expiry
                keep = max(short_left, min(q, max(ZERO, paper.get(name, ZERO))))
            return q - min(q, keep)

        if len(shorts) == 1 and len(longs) == 1:
            short, long_ = shorts[0], longs[0]
            buy_back = short_excess(short, held)
            after = held_short - buy_back
            matched = min(buy_back, long_excess(long_, held, after))
            if matched > 0:
                self._combo(group_id, {short: "buy", long_: "sell"}, matched, m, purpose)
                if self._waiting(group_id):
                    return
        for name in shorts:
            amount = short_excess(name, self._held(group_id))
            if amount > 0:
                self._leg(group_id, name, "buy", amount, m, purpose,
                          reduce_only=self._reduces(name, "buy", amount))  # fmt: skip
                if self._waiting(group_id):
                    return
        for name in longs:
            now = self._held(group_id)
            left = sum((-min(ZERO, now.get(n, ZERO)) for n in shorts), ZERO)
            amount = long_excess(name, now, left)
            if amount > 0:
                self._leg(group_id, name, "sell", amount, m, purpose,
                          reduce_only=self._reduces(name, "sell", amount))  # fmt: skip
                if self._waiting(group_id):
                    return

    def _reduces(self, instrument: str, direction: str, amount: Decimal) -> bool:
        """Whether testnet's own position (netted across spreads) only shrinks: only then can
        the order be reduce-only without being refused."""
        net = sum(
            (legs.get(instrument, ZERO) for legs in self.store.holdings(self.run_id).values()),
            ZERO,
        )
        return net >= amount if direction == "sell" else -net >= amount

    # ------------------------------------------------------------------ orders

    def _combo(
        self,
        group_id: str,
        sides: Mapping[str, Direction],
        amount: Decimal,
        m: CopyMinute,
        purpose: str,
    ) -> bool:
        """One combo order for both legs; True if the whole amount filled."""
        prices: dict[str, Decimal] = {}
        for name, side in sides.items():
            price = _leg_price(m.quotes, name, side)
            if price is None:
                return False
            prices[name] = price
        try:
            combo = self.client.create_combo([(n, d, amount) for n, d in sides.items()])
        except NETWORK_ERRORS as e:
            logger.warning("testnet: combo not created (%s)", type(e).__name__)
            return False
        if combo is None or combo.state != "active":
            return False
        direction = _combo_direction(combo, sides)
        if direction is None:
            logger.warning("testnet: combo %s does not match the spread", combo.id)
            return False
        # The combo's price is what buying it costs: each leg's price times its sign.
        net = sum((sign * prices[n] for n, sign in combo.legs.items()), ZERO)
        filled = self._send(group_id, combo.id, direction, amount, net, m, purpose)
        return filled >= amount

    def _leg(
        self,
        group_id: str,
        instrument: str,
        direction: Direction,
        amount: Decimal,
        m: CopyMinute,
        purpose: str,
        *,
        reduce_only: bool = False,
    ) -> None:
        price = _leg_price(m.quotes, instrument, direction)
        if price is None:
            return  # nothing to price it at this minute: try at the next
        self._send(
            group_id, instrument, direction, amount, price, m, purpose, reduce_only=reduce_only
        )

    def _label(self, group_id: str, purpose: str) -> str:
        run = self.run_id.split("-")[0]
        return f"p8-{run}-{group_id}-{purpose[0]}{self.store.order_count(self.run_id) + 1}"

    def _send(
        self,
        group_id: str,
        instrument: str,
        direction: Direction,
        amount: Decimal,
        price: Decimal,
        m: CopyMinute,
        purpose: str,
        *,
        reduce_only: bool = False,
    ) -> Decimal:
        row = OrderRow(
            label=self._label(group_id, purpose), run_id=self.run_id, group_id=group_id,
            ts_ms=m.ts_ms, sent_ms=self.clock_ms(), purpose=purpose, instrument=instrument,
            direction=direction, amount=amount, price=price, reduce_only=reduce_only,
            status="sending",
        )  # fmt: skip
        try:
            spec = self.client.instrument(instrument)
        except TestnetError as e:  # testnet doesn't list it
            self.store.add_order(replace(row, status="rejected", detail=f"no instrument: {e}"))
            return ZERO
        except NETWORK_ERRORS as e:
            detail = f"testnet not reached ({type(e).__name__})"
            self.store.add_order(replace(row, status="not sent", detail=detail))
            return ZERO
        price = round_to_tick(price, spec.tick(price), direction)
        amount = (amount / spec.min_amount).to_integral_value(ROUND_FLOOR) * spec.min_amount
        if amount <= 0:
            return ZERO
        row = replace(row, price=price, amount=amount)
        self.store.add_order(row)  # before sending: a crash leaves it to be looked up
        try:
            result = self.client.order(
                instrument, direction, amount, price, label=row.label, reduce_only=reduce_only
            )
        except TestnetError as e:
            self.store.update_order(replace(row, status="rejected", detail=str(e)))
            logger.error("testnet rejected %s %s %s: %s", direction, amount, instrument, e)
            return ZERO
        except NETWORK_ERRORS as e:
            detail = f"no reply ({type(e).__name__}): to be looked up by label"
            self.store.update_order(replace(row, detail=detail))
            logger.warning("testnet: %s %s: %s", direction, instrument, detail)
            return ZERO
        self._add(row, result.trades)
        self.store.update_order(
            replace(row, status=_status(result.filled, amount), filled=result.filled,
                    order_id=result.order_id)
        )  # fmt: skip
        logger.info(
            "testnet %s: %s %s %s at %s: filled %s",
            purpose, direction, amount, instrument, price, result.filled,
        )  # fmt: skip
        return result.filled

    def _add(self, row: OrderRow, trades: tuple[TradeFill, ...]) -> None:
        self.store.add_trades(
            [
                TradeRow(
                    t.trade_id, self.run_id, row.label, row.group_id, t.ts_ms, t.instrument,
                    t.direction, t.amount, t.price, t.fee,
                )
                for t in trades
            ]
        )  # fmt: skip

    # ------------------------------------------------------------------ lost replies

    def resolve(self) -> None:
        """Find out what became of every order whose reply never came."""
        for row in self.store.pending_orders(self.run_id):
            try:
                self._resolve(row)
            except (TestnetError, *NETWORK_ERRORS) as e:
                logger.warning("testnet: can't look up %s yet (%s)", row.label, e)

    def _resolve(self, row: OrderRow) -> None:
        now = self.clock_ms()
        states = self.client.orders_by_label(row.label)
        if states:
            state = states[0]
            self._add(row, self.client.order_trades(state.order_id))
            self.store.update_order(
                replace(row, status=_status(state.filled, row.amount), filled=state.filled,
                        order_id=state.order_id, detail="found by its label")
            )  # fmt: skip
            return
        mine = [
            t for t in self.client.trades_since(row.sent_ms - 60_000, now)
            if t.get("label") == row.label
        ]  # fmt: skip
        if mine:
            trades = leg_fills(mine)
            self._add(row, trades)
            per_leg: dict[str, Decimal] = {}
            for t in trades:
                per_leg[t.instrument] = per_leg.get(t.instrument, ZERO) + t.amount
            filled = max(per_leg.values(), default=ZERO)
            self.store.update_order(
                replace(row, status=_status(filled, row.amount), filled=filled,
                        detail="found in the trade history")
            )  # fmt: skip
        elif now - row.sent_ms > UNKNOWN_AFTER_MS:
            self.store.update_order(
                replace(row, status="not sent", detail="testnet has no record of it")
            )

    # ------------------------------------------------------------------ settlement

    def settle(self, ts_ms: int) -> None:
        """Book expired options at testnet's delivery price, once it is published."""
        holdings = self.store.holdings(self.run_id)
        prices: dict[date, Decimal | None] = {}
        for group_id, legs in holdings.items():
            for name, qty in legs.items():
                expiry = expiry_of(name)
                if expiry > ts_ms or not qty:
                    continue
                day = _expiry_date(name)
                if day not in prices:
                    try:
                        prices[day] = self.client.delivery_price(day)
                    except (TestnetError, *NETWORK_ERRORS) as e:
                        logger.warning("testnet delivery price of %s: %s", day, e)
                        prices[day] = None
                price = prices[day]
                if price is None:
                    continue
                option_type = "call" if name.endswith("-C") else "put"
                value = intrinsic(option_type, _strike(name), price)
                fee = self.fees.option_delivery_fee(value, price, abs(qty), expiry)  # estimate
                self.store.add_trades(
                    [
                        TradeRow(
                            f"settle:{self.run_id}:{group_id}:{name}", self.run_id, None,
                            group_id, expiry, name, "sell" if qty > 0 else "buy", abs(qty),
                            value, fee, kind="settlement",
                        )
                    ]
                )  # fmt: skip


def _status(filled: Decimal, amount: Decimal) -> str:
    if filled >= amount:
        return "filled"
    return "partial" if filled > 0 else "unfilled"


def _combo_direction(combo: Combo, sides: Mapping[str, Direction]) -> Direction | None:
    """Buy or sell the combo to get these sides, if it is this spread at all."""
    if set(combo.legs) != set(sides):
        return None
    wanted = {n: 1 if d == "buy" else -1 for n, d in sides.items()}
    if all(combo.legs[n] == wanted[n] for n in wanted):
        return "buy"
    if all(combo.legs[n] == -wanted[n] for n in wanted):
        return "sell"
    return None
