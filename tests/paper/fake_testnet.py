"""A fake Deribit testnet for the tests: the documented JSON shapes, made-up books, no network.

It answers the methods the client uses. Orders are immediate-or-cancel limit orders against the
books set by the test; a combo has its own book (empty unless given). Positions are kept per
option leg, as on Deribit. ``fail`` makes the next calls of a method raise or return an error.
"""

import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

D = Decimal
ZERO = D(0)
SPOT = D("60000")


@dataclass
class Book:
    bid: Decimal | None = None
    bid_size: Decimal = ZERO
    ask: Decimal | None = None
    ask_size: Decimal = ZERO


def combo_id(names: tuple[str, str]) -> str:
    """Deribit's style, e.g. BTC_USDC-CS-30NOV26-59000_59500."""
    first, second = sorted(names)
    _, expiry, low, _ = first.split("-")
    return f"BTC_USDC-CS-{expiry}-{low}_{second.split('-')[2]}"


def book(bid: str | None, ask: str | None, size: str = "100") -> Book:
    return Book(
        None if bid is None else D(bid),
        D(0) if bid is None else D(size),
        None if ask is None else D(ask),
        D(0) if ask is None else D(size),
    )


@dataclass
class FakeTestnet:
    scope: str = "account:read connection mainaccount trade:read_write wallet:none"
    client_id: str = "test-id"
    client_secret: str = "test-secret"  # made up
    books: dict[str, Book] = field(default_factory=dict)
    combo_books: dict[str, Book] = field(default_factory=dict)
    combos_allowed: bool = True
    combo_trades_only: bool = False  # report combo fills only as a combo trade with "legs"
    positions: dict[str, Decimal] = field(default_factory=lambda: defaultdict(D))
    trades: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    delivery: dict[date, Decimal] = field(default_factory=dict)
    failures: dict[str, list[Any]] = field(default_factory=dict)  # method -> errors to give
    clock: Callable[[], int] = lambda: 1_800_000_000_000
    combos: dict[str, dict[str, int]] = field(default_factory=dict)  # id -> leg signs
    resting: list[dict[str, Any]] = field(default_factory=list)  # open (resting) orders
    underlying: Decimal = SPOT
    _seq: int = 0

    # ------------------------------------------------------------------ transport

    def __call__(self, path: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        request = json.loads(body, parse_float=D)
        method = request["method"]
        assert path == f"/api/v2/{method}", path
        params = request["params"]
        self.calls.append((method, params))
        if queued := self.failures.get(method):
            failure = queued.pop(0)
            if isinstance(failure, Exception):
                sent = not isinstance(failure, ConnectionRefusedError)
                if method in ("private/buy", "private/sell") and sent:
                    self._order(method.split("/")[1], params)  # sent, but the reply is lost
                raise failure
            return 400, self._reply(request, error=failure)
        if method.startswith("private/"):
            assert headers.get("Authorization") == "Bearer token-1", headers
        handler = getattr(self, "_" + method.replace("/", "_"))
        result = handler(params)
        if isinstance(result, tuple) and result and result[0] == "error":
            return 400, self._reply(request, error=result[1])
        return 200, self._reply(request, result=result)

    @staticmethod
    def _reply(request: dict[str, Any], **body: Any) -> bytes:
        return json.dumps({"jsonrpc": "2.0", "id": request["id"], **body}, default=float).encode()

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [p for m, p in self.calls if m == method]

    # ------------------------------------------------------------------ methods

    def _public_auth(self, p: dict[str, Any]) -> Any:
        if (p["client_id"], p["client_secret"]) != (self.client_id, self.client_secret):
            return "error", {"code": 13004, "message": "invalid_credentials"}
        assert p["grant_type"] == "client_credentials"
        return {
            "access_token": "token-1", "expires_in": 900, "refresh_token": "r",
            "scope": self.scope, "token_type": "bearer",
        }  # fmt: skip

    def _public_get_instrument(self, p: dict[str, Any]) -> Any:
        name = p["instrument_name"]
        known = name in self.books or name in self.combos
        if not known:
            return "error", {"code": -32602, "message": "Invalid params"}
        steps = [] if name in self.combos else [{"above_price": 3000, "tick_size": 20}]
        return {"instrument_name": name, "tick_size": 5, "tick_size_steps": steps,
                "min_trade_amount": 0.01, "state": "open"}  # fmt: skip

    def _public_get_delivery_prices(self, p: dict[str, Any]) -> Any:
        assert p["index_name"] == "btc_usdc"
        data = [{"date": d.isoformat(), "delivery_price": v} for d, v in self.delivery.items()]
        return {"data": data, "records_total": len(data)}

    def _private_create_combo(self, p: dict[str, Any]) -> Any:
        if not self.combos_allowed:
            return "error", {"code": 11044, "message": "not_open_order"}
        signs = {t["instrument_name"]: 1 if t["direction"] == "buy" else -1 for t in p["trades"]}
        ordered = sorted(signs)  # the lower strike first, bought in a call spread
        if signs[ordered[0]] < 0:
            signs = {n: -s for n, s in signs.items()}
        combo = combo_id((ordered[0], ordered[1]))
        self.combos[combo] = signs
        legs = [{"instrument_name": n, "amount": s} for n, s in signs.items()]
        return {"id": combo, "state": "active", "legs": legs}

    def _private_buy(self, p: dict[str, Any]) -> Any:
        return self._order("buy", p)

    def _private_sell(self, p: dict[str, Any]) -> Any:
        return self._order("sell", p)

    def _private_get_open_orders_by_currency(self, p: dict[str, Any]) -> Any:
        return list(self.resting)

    def _public_get_book_summary_by_currency(self, p: dict[str, Any]) -> Any:
        return [
            {"instrument_name": n, "bid_price": b.bid, "ask_price": b.ask,
             "underlying_price": self.underlying}
            for n, b in self.books.items()
        ]  # fmt: skip

    def _order(self, direction: str, p: dict[str, Any]) -> Any:
        assert p["type"] == "limit"
        if p["time_in_force"] == "good_til_cancelled":
            assert p.get("post_only"), "only the kill test rests an order"
            order = {"order_id": f"R{len(self.resting) + 1}", "label": p.get("label", ""),
                     "instrument_name": p["instrument_name"], "order_state": "open"}  # fmt: skip
            self.resting.append(order)
            return {"order": order, "trades": []}
        assert p["time_in_force"] == "immediate_or_cancel"
        name, amount, price = p["instrument_name"], D(str(p["amount"])), D(str(p["price"]))
        combo = name in self.combos
        bk = (self.combo_books if combo else self.books).get(name, Book())
        if p.get("reduce_only"):
            held = self.positions[name]
            if held == 0 or (held > 0) == (direction == "buy"):
                return "error", {"code": 11030, "message": "invalid_reduce_only_order"}
            amount = min(amount, abs(held))
        if direction == "buy":
            fill = min(amount, bk.ask_size) if bk.ask is not None and price >= bk.ask else D(0)
            fill_price = bk.ask
            bk.ask_size -= fill
        else:
            fill = min(amount, bk.bid_size) if bk.bid is not None and price <= bk.bid else D(0)
            fill_price = bk.bid
            bk.bid_size -= fill
        self._seq += 1
        order_id = f"USDC-{self._seq}"
        label = p.get("label", "")
        new: list[dict[str, Any]] = []
        if fill > 0:
            assert fill_price is not None
            if combo:
                new = self._combo_fill(name, direction, fill, fill_price, order_id, label)
            else:
                new = [self._trade(name, direction, fill, fill_price, order_id, label)]
        self.trades.extend(new)
        order = {
            "order_id": order_id, "label": label, "instrument_name": name,
            "direction": direction, "amount": amount, "filled_amount": fill, "price": price,
            "order_state": "filled" if fill == amount else "cancelled",
            "time_in_force": "immediate_or_cancel", "creation_timestamp": self.clock(),
        }  # fmt: skip
        self.orders.append(order)
        return {"order": order, "trades": new}

    def _combo_fill(
        self, combo: str, direction: str, fill: Decimal, price: Decimal, order_id: str, label: str
    ) -> list[dict[str, Any]]:
        legs = []
        for name, sign in self.combos[combo].items():
            way = "buy" if (sign > 0) == (direction == "buy") else "sell"
            leg_book = self.books[name]
            leg_price = leg_book.ask if way == "buy" else leg_book.bid
            assert leg_price is not None
            trade = self._trade(name, way, fill, leg_price, order_id, label)
            trade["combo_id"] = combo
            legs.append(trade)
        head = self._trade(combo, direction, fill, price, order_id, label, position=False)
        if self.combo_trades_only:
            head["legs"] = legs
            return [head]
        return [head, *legs]

    def _trade(
        self, name: str, direction: str, amount: Decimal, price: Decimal, order_id: str,
        label: str, position: bool = True,
    ) -> dict[str, Any]:  # fmt: skip
        self._seq += 1
        if position:
            self.positions[name] += amount if direction == "buy" else -amount
        return {
            "trade_id": f"T{self._seq}", "instrument_name": name, "direction": direction,
            "amount": amount, "price": price, "fee": D("0.5"), "fee_currency": "USDC",
            "timestamp": self.clock(), "order_id": order_id, "label": label,
        }  # fmt: skip

    def _private_get_order_state_by_label(self, p: dict[str, Any]) -> Any:
        return [o for o in self.orders if o["label"] == p["label"]]

    def _private_get_user_trades_by_order(self, p: dict[str, Any]) -> Any:
        found = [t for t in self.trades if t["order_id"] == p["order_id"]]
        return found

    def _private_get_user_trades_by_currency_and_time(self, p: dict[str, Any]) -> Any:
        found = [
            t for t in self.trades if p["start_timestamp"] <= t["timestamp"] <= p["end_timestamp"]
        ]
        return {"trades": found, "has_more": False}

    def _private_get_positions(self, p: dict[str, Any]) -> Any:
        return [
            {"instrument_name": n, "kind": "option", "size": q,
             "direction": "buy" if q > 0 else "sell"}
            for n, q in self.positions.items()
            if q != 0
        ]  # fmt: skip

    def _private_get_account_summary(self, p: dict[str, Any]) -> Any:
        return {"currency": "USDC", "equity": D("10000"), "balance": D("10000"),
                "initial_margin": D("250"), "maintenance_margin": D("125"),
                "margin_model": "segregated_sm"}  # fmt: skip

    def _private_cancel_all(self, p: dict[str, Any]) -> Any:
        count = len(self.resting)
        self.resting.clear()
        return count
