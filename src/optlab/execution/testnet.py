"""Deribit **testnet** over HTTPS (JSON-RPC), and nothing else.

The one place in this code base that can send an order. It talks to ``test.deribit.com`` only:
any other address raises at once, the transport cannot be pointed elsewhere, no proxy or
redirect is followed, and a production key is refused by testnet at the first sign-in, before
anything else happens. There is no production URL in this module or anywhere it is used.

The key needs ``account:read`` and ``trade:read_write``, and must not be able to withdraw.
Orders are limit orders, immediate-or-cancel: nothing ever rests in a book (except the one
order the kill-switch test places on purpose, ``resting_test_order``).

Deribit's API reference (docs.deribit.com), read 28 Nov 2026.
"""

import http.client
import itertools
import json
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import SecretStr

logger = logging.getLogger(__name__)

TESTNET_HOST = "test.deribit.com"
TESTNET_URL = f"https://{TESTNET_HOST}/api/v2"
_API_PATH = "/api/v2/"
_TOKEN_MARGIN_S = 60.0  # renew a token this long before it expires
_BAD_KEY = 13004  # invalid_credentials
_UNAUTHORIZED = 13009

Direction = Literal["buy", "sell"]
# (path, body, headers) -> (HTTP status, response body)
Transport = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]


class ProductionRefusedError(RuntimeError):
    """Something other than Deribit testnet was asked for."""


class TestnetError(RuntimeError):
    """Testnet answered with an error, or the key is not usable."""

    __test__ = False  # not a test class, whatever its name

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class HttpsTransport:
    """One HTTPS POST to test.deribit.com per call."""

    def __init__(self, host: str = TESTNET_HOST, timeout_s: float = 15.0) -> None:
        if host != TESTNET_HOST:
            raise ProductionRefusedError(f"only {TESTNET_HOST} is allowed, not {host!r}")
        self.host = host
        self._timeout_s = timeout_s

    def __call__(self, path: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        conn = http.client.HTTPSConnection(self.host, timeout=self._timeout_s)
        try:
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()


@dataclass(frozen=True)
class TradeFill:
    """One of our trades on testnet (an option leg; a combo order fills as its legs)."""

    trade_id: str
    instrument: str
    direction: Direction
    amount: Decimal  # BTC
    price: Decimal  # USDC per BTC
    fee: Decimal
    ts_ms: int
    label: str
    order_id: str


@dataclass(frozen=True)
class OrderResult:
    order_id: str
    state: str
    filled: Decimal
    trades: tuple[TradeFill, ...]


@dataclass(frozen=True)
class OrderState:
    order_id: str
    state: str
    filled: Decimal


@dataclass(frozen=True)
class Combo:
    id: str
    legs: Mapping[str, int]  # instrument -> sign of the leg when the combo is bought
    state: str = "active"


@dataclass(frozen=True)
class Position:
    instrument: str
    kind: str
    size: Decimal  # signed BTC


@dataclass(frozen=True)
class Account:
    equity: Decimal
    balance: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal
    margin_model: str


@dataclass(frozen=True)
class InstrumentSpec:
    name: str
    tick_size: Decimal
    tick_steps: tuple[tuple[Decimal, Decimal], ...]  # (above this price, tick)
    min_amount: Decimal
    state: str

    def tick(self, price: Decimal) -> Decimal:
        step = self.tick_size
        for above, size in sorted(self.tick_steps):
            if abs(price) > above:
                step = size
        return step


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _fill(t: Mapping[str, Any]) -> TradeFill:
    return TradeFill(
        trade_id=str(t["trade_id"]),
        instrument=str(t["instrument_name"]),
        direction=t["direction"],
        amount=_d(t["amount"]),
        price=_d(t["price"]),
        fee=_d(t.get("fee", 0)),
        ts_ms=int(t["timestamp"]),
        label=str(t.get("label") or ""),
        order_id=str(t.get("order_id") or ""),
    )


_OPTION_NAME = re.compile(r"[A-Z_]+-\d{1,2}[A-Z]{3}\d{2}-\d+(d\d+)?-[CP]")


def is_option(instrument: str) -> bool:
    """``BTC_USDC-4DEC26-62000-C`` is one; a combo (``BTC_USDC-CS-30NOV26-59000_59500``) or a
    future isn't."""
    return _OPTION_NAME.fullmatch(instrument) is not None


def leg_fills(trades: Sequence[Mapping[str, Any]]) -> tuple[TradeFill, ...]:
    """Our option trades. A combo order reports its leg trades beside the combo trade, or only
    inside it (its ``legs`` field)."""
    found = [t for t in trades if is_option(t["instrument_name"])]
    if not found:
        found = [x for t in trades for x in t.get("legs") or () if is_option(x["instrument_name"])]
    unique = {str(t["trade_id"]): t for t in found}
    return tuple(_fill(t) for t in unique.values())


class TestnetClient:
    """Signed-in calls to testnet. Sign-in happens on first use, and again when needed."""

    __test__ = False

    def __init__(
        self,
        client_id: SecretStr,
        client_secret: SecretStr,
        *,
        transport: Transport | None = None,
        url: str = TESTNET_URL,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if url.rstrip("/") != TESTNET_URL:
            raise ProductionRefusedError(
                f"orders go to {TESTNET_URL} only; refused {url!r} (paper trading only)"
            )
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport or HttpsTransport()
        self._monotonic = monotonic
        self._ids = itertools.count(1)
        self._token: str | None = None
        self._expires = 0.0
        self.scopes: tuple[str, ...] = ()
        self._specs: dict[str, InstrumentSpec] = {}

    # ------------------------------------------------------------------ plumbing

    def _post(self, method: str, params: Mapping[str, Any], token: str | None) -> Any:
        body = json.dumps(
            {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        ).encode()
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        status, raw = self._transport(_API_PATH + method, body, headers)
        try:
            reply = json.loads(raw, parse_float=Decimal)
        except ValueError:
            raise TestnetError(f"{method}: HTTP {status}, not a JSON reply") from None
        if error := reply.get("error"):
            raise TestnetError(
                f"{method}: {error.get('message')} (code {error.get('code')}"
                + (f", {error['data']}" if error.get("data") else "")
                + ")",
                code=error.get("code"),
            )
        if status != 200 or "result" not in reply:
            raise TestnetError(f"{method}: HTTP {status} without a result")
        return reply["result"]

    def connect(self) -> None:
        """Sign in and check the key's permissions. A production key fails here."""
        try:
            result = self._post(
                "public/auth",
                {
                    "grant_type": "client_credentials",
                    "client_id": self._client_id.get_secret_value(),
                    "client_secret": self._client_secret.get_secret_value(),
                },
                None,
            )
        except TestnetError as e:
            if e.code == _BAD_KEY:
                raise TestnetError(
                    "testnet refused the key. Is it a production key, or mistyped? Create one "
                    "at test.deribit.com (the testnet account), never on the real site.",
                    code=e.code,
                ) from None
            raise
        scopes = tuple(str(result.get("scope", "")).split())
        if "trade:read_write" not in scopes:
            raise TestnetError(f"the key needs trade:read_write; it has {' '.join(scopes)}")
        if not {"account:read", "account:read_write"} & set(scopes):
            raise TestnetError(f"the key needs account:read; it has {' '.join(scopes)}")
        if "wallet:read_write" in scopes:
            raise TestnetError("the key can withdraw (wallet:read_write): set Wallet to none")
        self.scopes = scopes
        self._token = str(result["access_token"])
        self._expires = self._monotonic() + float(result["expires_in"])

    def call(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        params = params or {}
        if method.startswith("public/"):
            return self._post(method, params, None)
        if self._token is None or self._monotonic() > self._expires - _TOKEN_MARGIN_S:
            self.connect()
        try:
            return self._post(method, params, self._token)
        except TestnetError as e:
            if e.code != _UNAUTHORIZED:
                raise
            self.connect()  # the token was dropped: sign in again, once
            return self._post(method, params, self._token)

    # ------------------------------------------------------------------ orders

    def create_combo(self, legs: Sequence[tuple[str, Direction, Decimal]]) -> Combo | None:
        """The combo book for these legs (an existing one, or new); None if testnet won't."""
        trades = [
            {"instrument_name": name, "direction": direction, "amount": float(amount)}
            for name, direction, amount in legs
        ]
        try:
            result = self.call("private/create_combo", {"trades": trades})
        except TestnetError as e:
            logger.info("no combo: %s", e)
            return None
        return Combo(
            id=str(result["id"]),
            legs={str(x["instrument_name"]): int(x["amount"]) for x in result["legs"]},
            state=str(result.get("state", "active")),
        )

    def order(
        self,
        instrument: str,
        direction: Direction,
        amount: Decimal,
        price: Decimal,
        *,
        label: str,
        reduce_only: bool = False,
    ) -> OrderResult:
        """An immediate-or-cancel limit order; what filled, leg by leg."""
        params: dict[str, Any] = {
            "instrument_name": instrument,
            "amount": float(amount),
            "type": "limit",
            "price": float(price),
            "time_in_force": "immediate_or_cancel",
            "label": label,
        }
        if reduce_only:
            params["reduce_only"] = True
        result = self.call(f"private/{direction}", params)
        order = result["order"]
        return OrderResult(
            order_id=str(order["order_id"]),
            state=str(order["order_state"]),
            filled=_d(order.get("filled_amount", 0)),
            trades=leg_fills(result.get("trades") or []),
        )

    def orders_by_label(self, label: str, currency: str = "USDC") -> list[OrderState]:
        """Orders with this label that are open or closed in the last 30 minutes."""
        result = self.call(
            "private/get_order_state_by_label", {"currency": currency, "label": label}
        )
        return [
            OrderState(str(o["order_id"]), str(o["order_state"]), _d(o.get("filled_amount", 0)))
            for o in result
        ]

    def order_trades(self, order_id: str) -> tuple[TradeFill, ...]:
        result = self.call("private/get_user_trades_by_order", {"order_id": order_id})
        trades = result if isinstance(result, list) else result.get("trades", [])
        return leg_fills(trades)

    def trades_since(
        self, start_ms: int, end_ms: int, currency: str = "USDC"
    ) -> list[Mapping[str, Any]]:
        """Every trade of the account in this currency in [start, end] (the last 24 hours)."""
        out: dict[str, Mapping[str, Any]] = {}
        start = start_ms
        while True:
            result = self.call(
                "private/get_user_trades_by_currency_and_time",
                {"currency": currency, "start_timestamp": start, "end_timestamp": end_ms,
                 "count": 1000, "sorting": "asc"},
            )  # fmt: skip
            trades = result["trades"]
            new = [t for t in trades if str(t["trade_id"]) not in out]
            out.update((str(t["trade_id"]), t) for t in new)
            if not result.get("has_more") or not new:
                return list(out.values())
            start = max(int(t["timestamp"]) for t in trades)

    def cancel_all(self) -> int:
        """Cancel every open order on the account; how many there were."""
        return int(self.call("private/cancel_all"))

    def open_orders(self, currency: str = "USDC") -> list[Mapping[str, Any]]:
        return list(self.call("private/get_open_orders_by_currency", {"currency": currency}))

    def resting_test_order(
        self, instrument: str, price: Decimal, amount: Decimal, *, label: str
    ) -> str:
        """For the kill-switch test only: a buy left resting far below the market, so there is
        an open order for the kill switch to cancel. The paper service never sends one."""
        result = self.call(
            "private/buy",
            {"instrument_name": instrument, "amount": float(amount), "type": "limit",
             "price": float(price), "time_in_force": "good_til_cancelled",
             "post_only": True, "label": label},
        )  # fmt: skip
        return str(result["order"]["order_state"])

    # ------------------------------------------------------------------ account and market

    def positions(self, currency: str = "USDC") -> list[Position]:
        result = self.call("private/get_positions", {"currency": currency})
        return [
            Position(str(p["instrument_name"]), str(p["kind"]), _d(p["size"]))
            for p in result
            if _d(p["size"]) != 0
        ]

    def account_summary(self, currency: str = "USDC") -> Account:
        r = self.call("private/get_account_summary", {"currency": currency})
        return Account(
            equity=_d(r["equity"]),
            balance=_d(r["balance"]),
            initial_margin=_d(r["initial_margin"]),
            maintenance_margin=_d(r["maintenance_margin"]),
            margin_model=str(r.get("margin_model", "")),
        )

    def instrument(self, name: str) -> InstrumentSpec:
        spec = self._specs.get(name)
        if spec is None:
            r = self.call("public/get_instrument", {"instrument_name": name})
            spec = InstrumentSpec(
                name=name,
                tick_size=_d(r["tick_size"]),
                tick_steps=tuple(
                    (_d(s["above_price"]), _d(s["tick_size"]))
                    for s in r.get("tick_size_steps") or ()
                ),
                min_amount=_d(r.get("min_trade_amount", "0.01")),
                state=str(r.get("state", "open")),
            )
            self._specs[name] = spec
        return spec

    def book_summary(self, currency: str = "USDC") -> list[Mapping[str, Any]]:
        """Testnet's best bid and ask of every option of ``currency``."""
        params = {"currency": currency, "kind": "option"}
        return list(self.call("public/get_book_summary_by_currency", params))

    def delivery_price(self, day: date, index_name: str = "btc_usdc") -> Decimal | None:
        """Testnet's own delivery price of ``day``, once it is published."""
        r = self.call("public/get_delivery_prices", {"index_name": index_name, "count": 30})
        for row in r.get("data", []):
            if row["date"] == day.isoformat():
                return _d(row["delivery_price"])
        return None
