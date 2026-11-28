"""The hourly check of our testnet ledger against testnet's positions and trades."""

from decimal import Decimal

from optlab.execution.copier import Copier, CopyMinute, MemoryCopyStore
from optlab.execution.reconcile import Check, reconcile
from tests.market_data.synthetic import utc_ms
from tests.paper.fake_testnet import FakeTestnet, book, combo_id
from tests.paper.test_copier import (
    LONG,
    QUOTES,
    SHORT,
    SPREAD,
    Clock,
    T,
    copier,
    fake,
)

D = Decimal
RUN = "20261128T120000-run"


def check(net: FakeTestnet, store: MemoryCopyStore, c: Copier, now: int) -> Check:
    return reconcile(
        c.client,
        trades=[t for t in store.trades if t.run_id == RUN],
        orders=list(store.orders.values()),
        holdings=store.holdings(RUN),
        since_ms=T - 1,
        now_ms=now,
    )


def entered(**kw: object) -> tuple[FakeTestnet, MemoryCopyStore, Copier, Clock]:
    net = fake(**kw)
    clock = Clock()
    c, store = copier(net, clock)
    c.minute(CopyMinute(T, {"g1": SPREAD}, {"g1": SPREAD}, QUOTES))
    clock.now += 60_000
    return net, store, c, clock


def test_a_matching_ledger_passes_and_records_testnets_account() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    result = check(net, store, c, clock.now)
    assert result.ok, result.problems
    assert result.expected == result.positions == {SHORT: D("-0.1"), LONG: D("0.1")}
    assert result.account is not None
    assert result.account.initial_margin == D("250")


def test_a_combo_fill_passes() -> None:
    net = fake()
    net.combo_books[combo_id((SHORT, LONG))] = book("290", "320")
    clock = Clock()
    c, store = copier(net, clock)
    c.minute(CopyMinute(T, {"g1": SPREAD}, {"g1": SPREAD}, QUOTES))
    assert len(net.trades) == 3  # the combo trade and its two legs
    assert check(net, store, c, clock.now + 1).ok


def test_a_position_testnet_has_and_we_dont_is_a_mismatch() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    net.positions[SHORT] -= D("0.5")
    result = check(net, store, c, clock.now)
    assert not result.ok
    assert any(SHORT in p and "-0.6" in p for p in result.problems)


def test_a_position_we_have_and_testnet_doesnt_is_a_mismatch() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    del net.positions[LONG]
    assert any(LONG in p for p in check(net, store, c, clock.now).problems)


def test_a_trade_on_testnet_that_we_never_sent_is_a_mismatch() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    net.trades.append(
        {"trade_id": "manual-1", "instrument_name": SHORT, "direction": "buy",
         "amount": D("0.1"), "price": D("500"), "fee": D(0), "timestamp": clock.now - 1,
         "order_id": "x", "label": ""}
    )  # fmt: skip
    net.positions[SHORT] += D("0.1")
    assert any("manual-1" in p for p in check(net, store, c, clock.now).problems)


def test_a_trade_missing_from_testnet_is_a_mismatch() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    net.trades.pop()
    assert any("not on testnet" in p for p in check(net, store, c, clock.now).problems)


def test_options_past_expiry_wait_for_settlement_instead_of_alerting() -> None:
    net, store, c, _ = entered(combos_allowed=False)
    after = utc_ms(2026, 12, 11, 8, 1)
    net.positions.clear()  # testnet delivered them
    result = reconcile(
        c.client, trades=store.trades, orders=list(store.orders.values()),
        holdings=store.holdings(RUN), since_ms=after - 1, now_ms=after,
    )  # fmt: skip
    assert result.ok, result.problems
    assert result.expected == {}


def test_a_network_failure_is_reported_not_raised() -> None:
    net, store, c, clock = entered(combos_allowed=False)
    net.failures["private/get_positions"] = [TimeoutError("timed out")]
    result = check(net, store, c, clock.now)
    assert not result.ok
    assert result.problems == ["testnet could not be read: TimeoutError"]
