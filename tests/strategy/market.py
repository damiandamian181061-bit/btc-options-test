"""A made-up BTC_USDC market for the Phase 5 tests: three Friday expiries priced by Black-76.

Calls and puts on a grid of strikes around 62,000, each expiry's dated future (marked at the
spot), the perpetual, both indexes, and 45 days of delivery prices before the start whose daily
moves give a realised vol of exactly ``close_vol``. Quotes sit ``half_spread`` of the mark either
side, so tests know every price. Values are invented: no vendor data.
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import numpy as np
import pyarrow as pa

from optlab.domain.clock import MS_PER_DAY, MS_PER_MINUTE, floor_ms, ms_to_datetime
from optlab.market_data.view import INSTRUMENT_COLUMNS
from optlab.pricing import black76 as b76
from tests.backtest.market import _QUALITY_SCHEMA, MemorySource
from tests.market_data.synthetic import utc_ms

START = utc_ms(2026, 11, 20)
EXPIRIES = (utc_ms(2026, 12, 4, 8), utc_ms(2026, 12, 11, 8), utc_ms(2026, 12, 25, 8))
LABELS = {EXPIRIES[0]: "4DEC26", EXPIRIES[1]: "11DEC26", EXPIRIES[2]: "25DEC26"}
LISTED = utc_ms(2026, 11, 1)
SPOT = 62_000.0
STRIKES = tuple(float(k) for k in range(48_000, 77_000, 1_000))
PERP = "BTC_USDC-PERPETUAL"
TICK = 5.0
YEAR_MS = 365 * MS_PER_DAY


def option_name(expiry_ms: int, strike: float, kind: str) -> str:
    return f"BTC_USDC-{LABELS[expiry_ms]}-{strike:.0f}-{kind[0].upper()}"


def future_name(expiry_ms: int) -> str:
    return f"BTC_USDC-{LABELS[expiry_ms]}"


def calm_spot(ts_ms: int) -> float:
    """About 62,010, moving a little every minute (an unchanged index is flagged as frozen)."""
    return SPOT + 10.0 + 0.5 * ((ts_ms // MS_PER_MINUTE) % 4)


@dataclass
class V1Market:
    start: int = START
    end: int = START + MS_PER_DAY
    step_minutes: int = 1
    spot: Callable[[int], float] = calm_spot
    iv: Callable[[int, int], float] = lambda ts, expiry: 0.60  # (ts, expiry) -> ATM and wings
    close_vol: float = 0.45  # realised vol of the daily closes before the start
    close_level: float = SPOT
    history_days: int = 45
    half_spread: float = 0.01  # of the mark, each side
    size: float = 25.0
    strikes: tuple[float, ...] = STRIKES
    expiries: tuple[int, ...] = EXPIRIES
    delivery: Mapping[int, float] = field(default_factory=dict)  # expiry -> delivery price
    skips: list[tuple[int, int]] = field(default_factory=list)
    edit: Callable[[str, dict[str, Any]], dict[str, Any] | None] | None = None

    def times(self) -> list[int]:
        return list(range(self.start, self.end, self.step_minutes * MS_PER_MINUTE))

    def close_for(self, days_before_start: int) -> float:
        """Closes alternate about ``close_level`` so every daily move is close_vol / sqrt(365)."""
        step = self.close_vol / math.sqrt(365.0)
        return self.close_level * math.exp(step / 2 if days_before_start % 2 else -step / 2)

    def delivery_rows(self) -> list[dict[str, Any]]:
        first_day = floor_ms(self.start, MS_PER_DAY)
        rows = []
        # Every day before the start, and the start's own day if the start is after 08:01.
        for n in range(self.history_days, -1, -1):
            day = first_day - n * MS_PER_DAY
            known = day + 8 * 3_600_000 + MS_PER_MINUTE
            if known >= self.start and n:
                continue
            rows.append(_delivery(day, self.close_for(n), known))
        # Days inside the run: the spot at 08:00; an expiry may be given its own price.
        for day in range(first_day + MS_PER_DAY, self.end, MS_PER_DAY):
            at = day + 8 * 3_600_000
            price = self.delivery.get(at, self.spot(at))
            rows.append(_delivery(day, price, at + MS_PER_MINUTE))
        return rows

    def build(self) -> MemorySource:
        times = self.times()
        quotes: list[dict[str, Any]] = []
        unders: list[dict[str, Any]] = []
        strikes = np.array(self.strikes)
        for t in times:
            s = self.spot(t)
            for expiry in self.expiries:
                if t >= expiry:
                    continue
                tau = (expiry - t) / YEAR_MS
                sigma = self.iv(t, expiry)
                for call in (True, False):
                    g = b76.greeks(s, strikes, tau, sigma, call)
                    price, delta = np.atleast_1d(g.price), np.atleast_1d(g.delta)
                    gamma, vega = np.atleast_1d(g.gamma), np.atleast_1d(g.vega)
                    theta = np.atleast_1d(g.theta)
                    kind = "call" if call else "put"
                    for i, k in enumerate(self.strikes):
                        mark = float(price[i])
                        bid = math.floor(mark * (1 - self.half_spread) / TICK) * TICK
                        ask = math.ceil(mark * (1 + self.half_spread) / TICK) * TICK
                        quotes.append(
                            _quote(t, option_name(expiry, k, kind), bid, ask, mark, sigma,
                                   float(delta[i]), float(gamma[i]), float(vega[i]),
                                   float(theta[i]), s, future_name(expiry), self.size)
                        )  # fmt: skip
            unders.extend(_underlying(t, n, "index", None, s) for n in ("btc_usd", "btc_usdc"))
            unders.extend(
                _underlying(t, future_name(e), "future", s, s) for e in self.expiries if t < e
            )
            unders.append(_underlying(t, PERP, "perpetual", s, s))
        if self.edit is not None:
            quotes = [r for r in (self.edit("option_quotes", q) for q in quotes) if r]
            unders = [r for r in (self.edit("underlying_ticks", u) for u in unders) if r]
        quality = [
            {"check_name": "partial_snapshot", "scope": "global", "subject": "",
             "start_ts_ms": a, "end_ts_ms": b, "minutes": (b - a) // MS_PER_MINUTE,
             "skip": True, "detail": "test"}
            for a, b in self.skips
        ]  # fmt: skip
        return MemorySource(
            quotes=pa.Table.from_pylist(quotes),
            unders=pa.Table.from_pylist(unders),
            instruments=pa.Table.from_pylist(self.instruments()).select(list(INSTRUMENT_COLUMNS)),
            prices=pa.Table.from_pylist(self.delivery_rows()),
            quality=pa.Table.from_pylist(quality, schema=_QUALITY_SCHEMA),
        )

    def instruments(self) -> list[dict[str, Any]]:
        rows = []
        n = 100
        for expiry in self.expiries:
            for k in self.strikes:
                for kind in ("call", "put"):
                    name = option_name(expiry, k, kind)
                    rows.append(_instrument(name, n, "option", kind, k, expiry, 0.01))
                    n += 1
            rows.append(_instrument(future_name(expiry), n, "future", None, None, expiry, 0.001))
            n += 1
        rows.append(_instrument(PERP, n, "perpetual", None, None, None, 0.001))
        return rows


def _delivery(day_ms: int, price: float, known_ms: int) -> dict[str, Any]:
    day = ms_to_datetime(day_ms).date()
    return {
        "index_name": "btc_usdc", "delivery_date": day, "delivery_price": f"{price:.2f}",
        "currency": "USDC", "recorded_ms": known_ms,
    }  # fmt: skip


def _quote(
    t: int, name: str, bid: float, ask: float, mark: float, iv: float, delta: float,
    gamma: float, vega: float, theta: float, spot: float, future: str, size: float,
) -> dict[str, Any]:  # fmt: skip
    return {
        "ts_ms": t, "instrument_name": name, "currency": "USDC",
        "bid": bid if bid > 0 else None, "bid_size": size if bid > 0 else 0.0,
        "ask": max(ask, TICK), "ask_size": size, "mark_price": mark, "mark_iv": iv,
        "bid_iv": iv, "ask_iv": iv, "delta": delta, "gamma": gamma, "vega": vega,
        "theta": theta, "rho": 0.0, "open_interest": 1.0, "underlying_price": spot,
        "underlying_index": future, "index_price": spot, "interest_rate": 0.0,
        "last_price": None, "state": "open", "exchange_ts_ms": t - 300, "recv_ts_ms": t - 200,
    }  # fmt: skip


def _underlying(t: int, name: str, kind: str, mark: float | None, spot: float) -> dict[str, Any]:
    return {
        "ts_ms": t, "instrument_name": name, "kind": kind, "currency": "USDC",
        "bid": None if mark is None else mark - 2.5,
        "bid_size": None if mark is None else 50.0,
        "ask": None if mark is None else mark + 2.5,
        "ask_size": None if mark is None else 50.0,
        "mark_price": mark, "last_price": None, "index_price": spot, "open_interest": None,
        "current_funding": None, "funding_8h": None, "interest_value": None,
        "estimated_delivery_price": None, "exchange_ts_ms": t - 300, "recv_ts_ms": t - 200,
    }  # fmt: skip


def _instrument(
    name: str, exchange_id: int, kind: str, option_type: str | None, strike: float | None,
    expiry_ms: int | None, min_amount: float,
) -> dict[str, Any]:  # fmt: skip
    return {
        "instrument_name": name, "exchange_instrument_id": exchange_id, "kind": kind,
        "book": "linear", "base_currency": "BTC", "quote_currency": "USDC",
        "settlement_currency": "USDC", "counter_currency": "USDC", "price_index": "btc_usdc",
        "option_type": option_type, "strike": strike, "expiry_ms": expiry_ms,
        "contract_size": 1.0 if kind == "option" else 0.001, "tick_size": TICK,
        "min_trade_amount": min_amount, "settlement_period": "week",
        "creation_ms": LISTED, "first_seen_ms": LISTED,
    }  # fmt: skip


def end_of(days: float, start: int = START) -> int:
    return start + int(timedelta(days=days).total_seconds() * 1000)
