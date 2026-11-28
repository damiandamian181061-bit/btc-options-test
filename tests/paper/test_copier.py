"""The testnet copy of each paper fill (Damian's rules, 28 Nov 2026).

Combo order first, then leg by leg with the protective leg first, so testnet never holds an
unhedged short; an unmatched long is sold straight back. Entries are tried once (not at all if
the service is late or killed); exits are retried each minute until testnet matches the paper
ledger. Every order is a limit at the production price, immediate-or-cancel.
"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import SecretStr

from optlab.domain.clock import MS_PER_MINUTE
from optlab.execution.copier import Copier, CopyMinute, MemoryCopyStore
from optlab.execution.testnet import TestnetClient
from optlab.simulator.fees import load_fees
from tests.conftest import REPO_ROOT
from tests.market_data.synthetic import utc_ms
from tests.paper.fake_testnet import FakeTestnet, book, combo_id

D = Decimal
T = utc_ms(2026, 11, 28, 12)
M = MS_PER_MINUTE
SHORT = "BTC_USDC-11DEC26-64000-C"  # the paper sells this...
LONG = "BTC_USDC-11DEC26-66000-C"  # ...and buys this, further out
QUOTES = {SHORT: (D("495"), D("505")), LONG: (D("195"), D("205"))}
SPREAD = {SHORT: D("-0.1"), LONG: D("0.1")}
FLAT: Mapping[str, Decimal] = {SHORT: D(0), LONG: D(0)}
FEES = load_fees(REPO_ROOT / "configs")


def fake(**kw: Any) -> FakeTestnet:
    base: dict[str, Any] = {"books": {SHORT: book("495", "505"), LONG: book("195", "205")}}
    base.update(kw)
    return FakeTestnet(**base)


class Clock:
    def __init__(self) -> None:
        self.now = T + 10_000

    def __call__(self) -> int:
        return self.now


def copier(net: FakeTestnet, clock: Clock | None = None) -> tuple[Copier, MemoryCopyStore]:
    clock = clock or Clock()
    net.clock = clock
    client = TestnetClient(SecretStr(net.client_id), SecretStr(net.client_secret), transport=net)
    store = MemoryCopyStore()
    return Copier(client, store, "20261128T120000-run", clock_ms=clock, fees=FEES), store


def minute(
    ts: int = T,
    *,
    entries: Mapping[str, Mapping[str, Decimal]] | None = None,
    paper: Mapping[str, Mapping[str, Decimal]] | None = None,
    blocked: str = "",
    quotes: Mapping[str, tuple[Decimal | None, Decimal | None]] = QUOTES,
) -> CopyMinute:
    entries = entries or {}
    return CopyMinute(
        ts_ms=ts,
        entries=entries,
        paper=paper if paper is not None else entries,
        quotes=quotes,
        entries_blocked=blocked,
    )


def enter(c: Copier, ts: int = T) -> None:
    c.minute(minute(ts, entries={"g1": SPREAD}))


def orders(net: FakeTestnet) -> list[tuple[str, str, float, float]]:
    return [
        (o["direction"], o["instrument_name"], float(o["amount"]), float(o["price"]))
        for o in net.orders
    ]


def held(store: MemoryCopyStore) -> dict[str, Decimal]:
    return {k: v for k, v in store.holdings("20261128T120000-run").get("g1", {}).items() if v}


# ---------------------------------------------------------------------------- entries


def test_a_combo_order_fills_both_legs_at_the_production_prices() -> None:
    net = fake()
    net.combo_books[combo_id((SHORT, LONG))] = book("290", "320")
    c, store = copier(net)
    enter(c)
    ((direction, instrument, amount, price),) = orders(net)
    # Selling the spread: short bid 495 less long ask 205 = 290 credit.
    assert (direction, amount, price) == ("sell", 0.1, 290.0)
    assert instrument == "BTC_USDC-CS-11DEC26-64000_66000"
    assert held(store) == SPREAD


def test_with_no_combo_liquidity_the_legs_follow_protective_leg_first() -> None:
    net = fake()
    c, store = copier(net)
    enter(c)
    assert [(d, i) for d, i, _, _ in orders(net)][1:] == [("buy", LONG), ("sell", SHORT)]
    assert [p for _, _, _, p in orders(net)][1:] == [205.0, 495.0]
    assert held(store) == SPREAD


def test_when_testnet_wont_make_the_combo_the_legs_are_sent() -> None:
    net = fake(combos_allowed=False)
    c, store = copier(net)
    enter(c)
    assert [(d, i) for d, i, _, _ in orders(net)] == [("buy", LONG), ("sell", SHORT)]
    assert held(store) == SPREAD


def test_a_short_leg_that_half_fills_has_its_unmatched_long_sold_straight_back() -> None:
    net = fake(combos_allowed=False)
    net.books[SHORT] = book("495", "505", "0.04")
    c, store = copier(net)
    enter(c)
    assert orders(net) == [
        ("buy", LONG, 0.1, 205.0),
        ("sell", SHORT, 0.1, 495.0),
        ("sell", LONG, 0.06, 195.0),
    ]
    assert held(store) == {SHORT: D("-0.04"), LONG: D("0.04")}
    assert [o.purpose for o in store.orders.values()] == ["entry", "entry", "unwind"]
    assert net.sent("private/sell")[-1]["reduce_only"] is True


def test_an_unwind_that_does_not_fill_is_retried_the_next_minute() -> None:
    net = fake(combos_allowed=False)
    net.books[SHORT] = book(None, "505")  # nobody to sell the short to
    net.books[LONG] = book(None, "205")  # nor the long, yet
    c, store = copier(net)
    enter(c)
    assert held(store) == {LONG: D("0.1")}
    net.books[LONG] = book("195", "205")
    c.minute(minute(T + M, paper={"g1": SPREAD}))
    assert held(store) == {}


def test_an_entry_is_tried_once() -> None:
    net = fake(combos_allowed=False)
    net.books[LONG] = book("195", None)  # nothing offered: no entry possible
    c, store = copier(net)
    enter(c)
    sent = len(net.orders)
    net.books[LONG] = book("195", "205")
    enter(c, T + M)  # the same group again: no second try
    c.minute(minute(T + 2 * M, paper={"g1": SPREAD}))
    assert len(net.orders) == sent
    assert held(store) == {}


def test_a_late_or_killed_minute_sends_no_entry_and_records_why() -> None:
    net = fake()
    c, store = copier(net)
    c.minute(minute(entries={"g1": SPREAD}, blocked="the service is running late"))
    assert net.orders == []
    (row,) = store.orders.values()
    assert (row.status, row.purpose, row.detail) == (
        "not sent", "entry", "the service is running late",
    )  # fmt: skip


def test_a_price_testnet_cannot_take_is_rounded_away_from_crossing_further() -> None:
    net = fake(combos_allowed=False)
    quotes = {SHORT: (D("3012"), D("3060")), LONG: (D("197"), D("203"))}
    net.books = {SHORT: book("3020", "3060"), LONG: book("195", "200")}
    c, _ = copier(net)
    c.minute(minute(entries={"g1": SPREAD}, quotes=quotes))
    # Buy no dearer than 203 (tick 5: 200); sell no cheaper than 3012 (tick 20 above 3000: 3020).
    assert orders(net) == [("buy", LONG, 0.1, 200.0), ("sell", SHORT, 0.1, 3020.0)]


def test_an_order_testnet_rejects_is_recorded_and_nothing_breaks() -> None:
    net = fake(combos_allowed=False)
    net.failures["private/buy"] = [{"code": 10009, "message": "not_enough_funds"}]
    c, store = copier(net)
    enter(c)
    (row,) = store.orders.values()
    assert row.status == "rejected"
    assert "not_enough_funds" in row.detail
    assert held(store) == {}


def test_testnet_out_of_reach_records_not_sent_and_nothing_breaks() -> None:
    net = fake(combos_allowed=False)
    net.failures["public/get_instrument"] = [ConnectionRefusedError("down")]
    c, store = copier(net)
    enter(c)
    (row,) = store.orders.values()
    assert (row.status, row.detail) == ("not sent", "testnet not reached (ConnectionRefusedError)")
    assert net.orders == []


def test_an_option_testnet_does_not_list_is_rejected() -> None:
    net = fake(combos_allowed=False)
    del net.books[LONG]
    c, store = copier(net)
    enter(c)
    (row,) = store.orders.values()
    assert row.status == "rejected"
    assert row.detail.startswith("no instrument:")
    assert net.orders == []


# ---------------------------------------------------------------------------- exits


def entered(net: FakeTestnet) -> tuple[Copier, MemoryCopyStore]:
    c, store = copier(net)
    enter(c)
    net.orders.clear()
    return c, store


def test_an_exit_uses_a_combo_first() -> None:
    net = fake()
    combo = combo_id((SHORT, LONG))
    net.combo_books[combo] = book("290", "320")
    c, store = entered(net)
    net.combo_books[combo] = book("280", "310")
    c.minute(minute(T + M, paper={"g1": FLAT}))
    # Buying it back: short ask 505 less long bid 195 = 310.
    assert orders(net) == [("buy", combo, 0.1, 310.0)]
    assert held(store) == {}


def test_an_exit_buys_back_the_short_first_and_never_leaves_it_naked() -> None:
    net = fake(combos_allowed=False)
    c, store = entered(net)
    net.books[SHORT] = book("495", None)  # no offer: the short cannot be bought back yet
    c.minute(minute(T + M, paper={"g1": FLAT}))
    # Only the buy-back is tried: the long is not sold while the short is still open.
    assert [(d, i) for d, i, _, _ in orders(net)] == [("buy", SHORT)]
    assert held(store) == SPREAD
    net.orders.clear()
    net.books[SHORT] = book("495", "505", "0.03")  # part of it now
    c.minute(minute(T + 2 * M, paper={"g1": FLAT}))
    assert orders(net) == [("buy", SHORT, 0.1, 505.0), ("sell", LONG, 0.03, 195.0)]
    assert held(store) == {SHORT: D("-0.07"), LONG: D("0.07")}
    net.books[SHORT] = book("495", "505")
    c.minute(minute(T + 3 * M, paper={"g1": FLAT}))
    assert held(store) == {}
    assert {o.purpose for o in store.orders.values()} == {"entry", "exit"}


def test_a_long_the_paper_leaves_to_expire_stays_on_testnet_too() -> None:
    net = fake(combos_allowed=False)
    c, store = entered(net)
    paper = {"g1": {SHORT: D(0), LONG: D("0.1")}}  # nobody bid for the long
    c.minute(minute(T + M, paper=paper, quotes={SHORT: QUOTES[SHORT], LONG: (None, D("5"))}))
    assert orders(net) == [("buy", SHORT, 0.1, 505.0)]
    assert held(store) == {LONG: D("0.1")}


def test_spreads_sharing_a_strike_close_although_testnet_nets_their_positions() -> None:
    """One spread's long leg is another's short: testnet holds nothing in that option, so a
    reduce-only order on it would be refused."""
    higher = "BTC_USDC-11DEC26-68000-C"
    second = {LONG: D("-0.1"), higher: D("0.1")}
    quotes = {**QUOTES, higher: (D("55"), D("60"))}
    net = fake(combos_allowed=False)
    net.books[higher] = book("55", "60")
    c, store = copier(net)
    c.minute(minute(entries={"g1": SPREAD}, quotes=quotes))
    c.minute(
        minute(T + M, entries={"g2": second}, paper={"g1": SPREAD, "g2": second}, quotes=quotes)
    )
    assert net.positions[LONG] == 0
    flat = {n: D(0) for n in SPREAD}
    c.minute(minute(T + 2 * M, paper={"g1": flat, "g2": second}, quotes=quotes))
    assert held(store) == {}
    assert not [o for o in store.orders.values() if o.status == "rejected"]
    assert {n: q for n, q in net.positions.items() if q} == second


# ---------------------------------------------------------------------------- lost replies


def test_a_lost_reply_is_looked_up_by_label_and_never_sent_twice() -> None:
    net = fake(combos_allowed=False)
    net.failures["private/buy"] = [TimeoutError("timed out")]
    clock = Clock()
    c, store = copier(net, clock)
    enter(c)
    assert [o.status for o in store.orders.values()] == ["sending"]
    assert len(net.orders) == 1  # nothing else for this spread while the answer is unknown
    clock.now += M
    c.minute(minute(T + M, paper={"g1": SPREAD}))
    (first, *_) = store.orders.values()
    assert first.status == "filled"
    assert len(net.sent("private/buy")) == 1
    # The long has no short against it (the short was never sent): sold straight back.
    assert held(store) == {}


def test_an_order_that_never_arrived_is_marked_not_sent() -> None:
    net = fake(combos_allowed=False)
    net.failures["private/buy"] = [ConnectionRefusedError("refused")]
    clock = Clock()
    c, store = copier(net, clock)
    enter(c)
    clock.now += 3 * M
    c.minute(minute(T + 3 * M, paper={"g1": SPREAD}))
    (row,) = store.orders.values()
    assert row.status == "not sent"


# ---------------------------------------------------------------------------- expiry


def test_expired_options_settle_at_testnets_delivery_price() -> None:
    net = fake(combos_allowed=False)
    c, store = entered(net)
    expiry = utc_ms(2026, 12, 11, 8)
    c.minute(minute(expiry + M, paper={"g1": FLAT}, quotes={}))
    assert held(store) == SPREAD  # no delivery price on testnet yet
    net.delivery[date(2026, 12, 11)] = D("65000")
    c.minute(minute(expiry + 2 * M, paper={"g1": FLAT}, quotes={}))
    assert held(store) == {}
    settled = {t.instrument: (t.direction, t.price) for t in store.trades if t.kind == "settlement"}
    assert settled == {SHORT: ("buy", D("1000")), LONG: ("sell", D("0"))}
    assert net.orders == []
