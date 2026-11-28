"""``optlab-paper testnet-check``: the round trip and the resting order for the kill test."""

from decimal import Decimal

import pytest
from pydantic import SecretStr

from optlab.config import Settings
from optlab.execution.check import check_testnet, pick_spread
from optlab.execution.service import kill
from optlab.execution.testnet import TestnetClient
from tests.conftest import REPO_ROOT
from tests.market_data.synthetic import utc_ms
from tests.paper.fake_testnet import FakeTestnet, book

D = Decimal
CONFIGS = REPO_ROOT / "configs"
NOW = utc_ms(2026, 11, 29, 12)


def net() -> FakeTestnet:
    fake = FakeTestnet()
    for strike, bid, ask in ((60_000, "1500", "1520"), (62_000, "700", "720"),
                             (63_000, "460", "480"), (64_000, "300", "320")):  # fmt: skip
        fake.books[f"BTC_USDC-11DEC26-{strike}-C"] = book(bid, ask)
    return fake


def client(fake: FakeTestnet) -> TestnetClient:
    c = TestnetClient(SecretStr(fake.client_id), SecretStr(fake.client_secret), transport=fake)
    c.connect()
    return c


def test_the_spread_is_a_little_above_the_market() -> None:
    rows = client(net()).book_summary()
    spread = pick_spread(rows, NOW)
    assert spread is not None
    assert (spread.short, spread.long) == (
        "BTC_USDC-11DEC26-62000-C",
        "BTC_USDC-11DEC26-63000-C",
    )


def test_the_round_trip_goes_in_and_out_and_ends_flat(capsys: pytest.CaptureFixture[str]) -> None:
    fake = net()
    code = check_testnet(
        client(fake), Settings(_env_file=None), CONFIGS, roundtrip=True, resting=False, now_ms=NOW
    )
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Positions are back to where they were: PASS" in out
    assert "Hourly-check rules on these trades: PASS" in out
    assert all(q == 0 for q in fake.positions.values())
    assert len(fake.trades) >= 4


def test_the_kill_switch_cancels_the_resting_order() -> None:
    fake = net()
    c = client(fake)
    check_testnet(c, Settings(_env_file=None), CONFIGS, roundtrip=False, resting=True, now_ms=NOW)
    assert len(fake.resting) == 1

    class Recorded:
        def request_control(self, action: str, reason: str, at_ms: int) -> int:
            self.seen = (action, reason)
            return 1

    store = Recorded()
    message = kill(store, c, "test", NOW)  # type: ignore[arg-type]
    assert store.seen == ("kill", "test")
    assert "cancelled 1 open order" in message
    assert fake.resting == []
