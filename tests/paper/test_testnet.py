"""The testnet client: it can only ever reach Deribit testnet, and refuses anything else.

Phase 8: "Any attempt to use a production URL or a production key must fail at startup, with a
test proving it." and "Only this service may open a network connection to Deribit, and only to
the testnet address. Keep a test that refuses every other connection."
"""

import ast
import socket
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from optlab.execution.testnet import (
    TESTNET_HOST,
    TESTNET_URL,
    HttpsTransport,
    ProductionRefusedError,
    TestnetClient,
    TestnetError,
)
from tests.conftest import REPO_ROOT
from tests.paper.fake_testnet import FakeTestnet, book

D = Decimal
SRC = REPO_ROOT / "src" / "optlab"
CALL = "BTC_USDC-4DEC26-62000-C"
OTHER = "BTC_USDC-4DEC26-64000-C"


def client(fake: FakeTestnet, **kw: Any) -> TestnetClient:
    return TestnetClient(
        SecretStr(kw.pop("client_id", fake.client_id)),
        SecretStr(kw.pop("client_secret", fake.client_secret)),
        transport=fake,
        **kw,
    )


# ---------------------------------------------------------------------------- refusing production


@pytest.mark.parametrize(
    "url",
    [
        "https://www.deribit.com/api/v2",
        "https://deribit.com/api/v2",
        "wss://www.deribit.com/ws/api/v2",
        "http://test.deribit.com/api/v2",  # not encrypted
        "https://test.deribit.com.example.org/api/v2",
        "https://test.deribit.com@www.deribit.com/api/v2",
    ],
)
def test_a_production_or_other_url_fails_at_startup(url: str) -> None:
    with pytest.raises(ProductionRefusedError):
        client(FakeTestnet(), url=url)


def test_the_transport_refuses_any_other_host() -> None:
    with pytest.raises(ProductionRefusedError):
        HttpsTransport("www.deribit.com")
    assert HttpsTransport().host == TESTNET_HOST == "test.deribit.com"
    assert TESTNET_URL == "https://test.deribit.com/api/v2"


def test_a_production_key_fails_at_startup() -> None:
    fake = FakeTestnet()  # testnet does not know a production key
    with pytest.raises(TestnetError, match=r"testnet refused the key.*test\.deribit\.com"):
        client(fake, client_secret="a-production-secret").connect()  # noqa: S106 - made up


@pytest.mark.parametrize(
    ("scope", "why"),
    [
        ("account:read connection trade:read wallet:none", "trade:read_write"),
        ("connection trade:read_write wallet:none", "account:read"),
        ("account:read trade:read_write wallet:read_write", "withdraw"),
    ],
)
def test_a_key_with_the_wrong_permissions_is_refused(scope: str, why: str) -> None:
    with pytest.raises(TestnetError, match=why):
        client(FakeTestnet(scope=scope)).connect()


def test_the_secret_never_appears_in_a_url_or_repr() -> None:
    fake = FakeTestnet()
    c = client(fake)
    c.connect()
    assert fake.calls[0][0] == "public/auth"
    assert fake.client_secret not in repr(c)


def test_only_testnet_is_ever_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real transport, with every connection refused and recorded: only test.deribit.com."""
    tried: list[str] = []

    def refuse(host: str, *args: Any, **kwargs: Any) -> Any:
        tried.append(host)
        raise OSError("no network in tests")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    real = TestnetClient(SecretStr("id"), SecretStr("secret"))
    for attempt in (real.connect, lambda: real.positions("USDC"), lambda: real.cancel_all()):
        with pytest.raises(OSError, match="no network"):
            attempt()
    assert tried
    assert set(tried) == {TESTNET_HOST}


def test_no_production_address_in_the_code_that_trades() -> None:
    for path in sorted((SRC / "execution").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "www.deribit.com" not in text, path.name
        assert "wss://" not in text, path.name


def test_only_the_paper_service_imports_the_trading_code() -> None:
    """Strategies, the recorder, backtests and dashboards never import optlab.execution."""
    for path in sorted(SRC.rglob("*.py")):
        if path.is_relative_to(SRC / "execution"):
            continue
        imported = _imports(path)
        assert not {m for m in imported if m.startswith("optlab.execution")}, path


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


# ---------------------------------------------------------------------------- calls


def test_an_order_returns_what_filled_leg_by_leg() -> None:
    fake = FakeTestnet(books={CALL: book("495", "505", "0.03")})
    c = client(fake)
    c.connect()
    result = c.order(CALL, "buy", D("0.05"), D("505"), label="x1")
    assert result.filled == D("0.03")
    assert [(t.instrument, t.direction, t.amount, t.price) for t in result.trades] == [
        (CALL, "buy", D("0.03"), D("505"))
    ]
    assert fake.sent("private/buy")[0]["time_in_force"] == "immediate_or_cancel"


@pytest.mark.parametrize("only_combo_trade", [False, True])
def test_a_combo_order_reports_its_legs(only_combo_trade: bool) -> None:
    fake = FakeTestnet(
        books={CALL: book("495", "505"), OTHER: book("195", "205")},
        combo_trades_only=only_combo_trade,
    )
    c = client(fake)
    c.connect()
    combo = c.create_combo(((CALL, "sell", D("0.1")), (OTHER, "buy", D("0.1"))))
    assert combo is not None
    fake.combo_books[combo.id] = book("290", "300")
    # Our spread sells the lower strike: the combo (buy low, sell high) is sold.
    result = c.order(combo.id, "sell", D("0.1"), D("290"), label="c1")
    assert result.filled == D("0.1")
    assert sorted((t.instrument, t.direction) for t in result.trades) == [
        (CALL, "sell"),
        (OTHER, "buy"),
    ]


def test_a_refused_combo_is_none_not_an_error() -> None:
    fake = FakeTestnet(books={CALL: book("495", "505")}, combos_allowed=False)
    c = client(fake)
    c.connect()
    assert c.create_combo(((CALL, "sell", D("0.1")), (OTHER, "buy", D("0.1")))) is None


def test_an_expired_token_is_renewed_once() -> None:
    fake = FakeTestnet(books={CALL: book("495", "505")})
    c = client(fake)
    c.connect()
    fake.failures["private/get_positions"] = [{"code": 13009, "message": "unauthorized"}]
    assert c.positions("USDC") == []
    assert len(fake.sent("public/auth")) == 2


def test_positions_and_account() -> None:
    fake = FakeTestnet(books={CALL: book("495", "505")})
    c = client(fake)
    c.connect()
    c.order(CALL, "sell", D("0.2"), D("495"), label="s1")
    (p,) = c.positions("USDC")
    assert (p.instrument, p.kind, p.size) == (CALL, "option", D("-0.2"))
    account = c.account_summary("USDC")
    assert (account.equity, account.initial_margin) == (D("10000"), D("250"))
    assert account.margin_model == "segregated_sm"
    assert c.instrument(CALL).tick(D("500")) == D("5")
    assert c.instrument(CALL).tick(D("3500")) == D("20")
