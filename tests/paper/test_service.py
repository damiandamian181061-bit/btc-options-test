"""The paper service against a database, with a fake testnet: a whole run, a restart, the kill
switch, a late start, a mismatch, changed data, and the start-up refusals."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from pydantic import SecretStr, ValidationError

from optlab.domain.clock import MS_PER_HOUR, MS_PER_MINUTE
from optlab.execution import service as svc
from optlab.execution.store import TestnetStore
from optlab.execution.testnet import TestnetClient
from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import DatabaseSource
from optlab.simulator.minutes import replay_minutes
from optlab.simulator.paper_store import PaperStore
from tests.backtest.market import MemorySource
from tests.paper.db import load
from tests.paper.fake_testnet import Book, FakeTestnet
from tests.paper.market import CALM, CONFIGS, RUN_START, config, source, times

H = MS_PER_HOUR
M = MS_PER_MINUTE
D = Decimal
QUALITY = load_quality_config(CONFIGS)
FIRST_ENTRY = RUN_START + 8 * H  # this market's first spread; the next one an hour later


@dataclass
class Clock:
    now: int = RUN_START - 30_000

    def __call__(self) -> int:
        return self.now


@dataclass
class Pings:
    seen: list[tuple[bool, str]] = field(default_factory=list)

    def success(self, message: str) -> None:
        self.seen.append((True, message))

    def fail(self, message: str) -> None:
        self.seen.append((False, message))


@dataclass
class Rig:
    url: str
    src: MemorySource
    net: FakeTestnet = field(default_factory=FakeTestnet)
    clock: Clock = field(default_factory=Clock)
    pings: Pings = field(default_factory=Pings)
    closers: list[Any] = field(default_factory=list)

    def service(self) -> svc.PaperService:
        source_ = DatabaseSource(self.url)
        store = PaperStore.connect(self.url)
        conn = psycopg.connect(self.url, autocommit=True)
        self.closers += [source_, store, conn]
        self.net.clock = self.clock
        service = svc.PaperService(
            source=source_,
            store=store,
            testnet=TestnetStore(conn),
            client=TestnetClient(
                SecretStr(self.net.client_id), SecretStr(self.net.client_secret),
                transport=self.net,
            ),
            pinger=self.pings,
            config_dir=CONFIGS,
            quality=QUALITY,
            clock_ms=self.clock,
            git_commit="test",
        )  # fmt: skip
        service.start()
        return service

    def quotes_at(self, t: int) -> None:
        """Testnet's books follow production's at this minute."""
        rows = self.src.option_quotes(t, t).to_pylist()
        self.net.books = {
            r["instrument_name"]: Book(
                None if r["bid"] is None else D(str(r["bid"])), D(100),
                None if r["ask"] is None else D(str(r["ask"])), D(100),
            )
            for r in rows
        }  # fmt: skip

    def run(self, service: svc.PaperService, minutes: list[int]) -> None:
        for t in minutes:
            self.quotes_at(t)
            self.clock.now = t + 10_000
            service.step()

    def rows(self, query: str, *params: Any) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.url) as conn:
            return conn.execute(query, params).fetchall()


@pytest.fixture
def rig(database_url: str) -> Iterator[Rig]:
    src = source()
    load(database_url, src)
    r = Rig(database_url, src)
    yield r
    for c in reversed(r.closers):
        c.close()


def replay_hashes(rig: Rig, run_id: str) -> list[str]:
    """A backtest of the same minutes with the run's commands, from the in-memory market."""
    store = PaperStore.connect(rig.url)
    try:
        controls = store.applied_controls(run_id)
        last = store.stored_minutes(run_id)[-1][0]
    finally:
        store.close()
    cfg = config(last + M, controls=controls)
    return [r.hash() for r in replay_minutes(cfg, rig.src, config_dir=CONFIGS)]


@pytest.mark.db
def test_a_run_matches_its_replay_and_testnet_holds_what_paper_holds(rig: Rig) -> None:
    service = rig.service()
    assert service.run.start_ms == RUN_START
    rig.run(service, times(rig.src))
    stored = service.store.stored_minutes(service.run.run_id)
    assert [h for _, h in stored] == replay_hashes(rig, service.run.run_id)
    fills = rig.rows("SELECT count(*) FROM paper_fills")[0][0]
    assert fills >= 8  # two spreads in and out at least

    paper = {
        (g, i): q
        for g, i, q in rig.rows(
            "SELECT DISTINCT ON (group_id, instrument) group_id, instrument, qty "
            "FROM paper_positions ORDER BY group_id, instrument, seq DESC"
        )
        if q
    }
    held = {
        (g, i): q
        for g, legs in service.testnet.holdings(service.run.run_id).items()
        for i, q in legs.items()
    }
    assert held == paper
    assert rig.rows("SELECT count(*) FROM testnet_checks WHERE NOT ok") == [(0,)]
    assert rig.rows("SELECT count(*) FROM testnet_checks")[0][0] >= 40  # hourly
    assert rig.pings.seen
    assert all(ok for ok, _ in rig.pings.seen)


@pytest.mark.db
def test_a_restart_catches_up_and_sends_nothing_twice(rig: Rig) -> None:
    minutes = times(rig.src)
    first = rig.service()
    rig.run(first, minutes[:20])
    orders = rig.rows("SELECT count(*) FROM testnet_orders")[0][0]
    second = rig.service()  # a new process: replays the 20 minutes
    assert second.run.run_id == first.run.run_id
    assert second.diverged == ""
    assert rig.rows("SELECT count(*) FROM testnet_orders")[0][0] == orders
    rig.run(second, minutes[20:])
    stored = second.store.stored_minutes(second.run.run_id)
    assert [t for t, _ in stored] == minutes
    assert [h for _, h in stored] == replay_hashes(rig, second.run.run_id)


@pytest.mark.db
def test_the_kill_switch_blocks_entries_cancels_and_replays(rig: Rig) -> None:
    minutes = times(rig.src)
    service = rig.service()
    rig.run(service, minutes[:1])
    rig.clock.now = minutes[1] - 30_000
    message = svc.kill(service.store, service.client, "testing", rig.clock())
    assert "Kill switch ON" in message
    assert rig.net.sent("private/cancel_all")
    rig.run(service, minutes[1:30])
    events = rig.rows("SELECT rule, action, ts_ms FROM risk_events WHERE action = 'triggered'")
    assert ("manual kill switch", "triggered", minutes[1]) in events
    opened = rig.rows("SELECT count(*) FROM paper_groups WHERE opened_ms >= %s", minutes[1])
    assert opened == [(0,)]

    rig.clock.now = minutes[30] - 30_000
    assert "resumed" in svc.resume(service.store, "tested", rig.clock())
    rig.run(service, minutes[30:])
    stored = service.store.stored_minutes(service.run.run_id)
    assert [h for _, h in stored] == replay_hashes(rig, service.run.run_id)
    assert rig.rows("SELECT applied_ms FROM paper_controls ORDER BY id") == [
        (minutes[1],), (minutes[30],),
    ]  # fmt: skip


@pytest.mark.db
def test_a_service_that_runs_late_books_paper_but_sends_no_entry(rig: Rig) -> None:
    service = rig.service()
    rig.quotes_at(FIRST_ENTRY + H)
    rig.clock.now = FIRST_ENTRY + H + 10_000  # nine hours late for all but the last minute
    service.step()
    live = rig.rows("SELECT live FROM paper_minutes ORDER BY ts_ms")
    assert live == [(False,)] * 9 + [(True,)]
    first = rig.rows(
        "SELECT status, detail, group_id FROM testnet_orders WHERE ts_ms = %s", FIRST_ENTRY
    )
    assert first == [("not sent", "the service was running late", "g1")]
    later = rig.rows("SELECT status FROM testnet_orders WHERE ts_ms = %s", FIRST_ENTRY + H)
    assert ("filled",) in later  # the live minute's own entry is copied
    assert rig.rows("SELECT count(*) FROM paper_groups") == [(2,)]


@pytest.mark.db
def test_a_mismatch_with_testnet_sends_a_failure_ping(rig: Rig) -> None:
    service = rig.service()
    rig.run(service, times(rig.src)[:3])
    rig.net.positions["BTC_USDC-4DEC26-48000-P"] = D("1")  # not ours
    rig.run(service, times(rig.src)[3:4])
    ok, message = rig.pings.seen[-1]
    assert not ok
    assert "BTC_USDC-4DEC26-48000-P" in message


@pytest.mark.db
def test_data_changed_under_the_run_stops_it(rig: Rig) -> None:
    service = rig.service()
    rig.run(service, times(rig.src)[:10])
    with psycopg.connect(rig.url) as conn:
        conn.execute(
            "UPDATE option_quotes SET mark_price = mark_price * 1.5 WHERE ts = to_timestamp(%s)",
            (FIRST_ENTRY / 1000,),
        )
    again = rig.service()
    assert "different ledger" in again.diverged
    rig.run(again, times(rig.src)[10:11])
    assert len(again.store.stored_minutes(again.run.run_id)) == 10
    assert rig.pings.seen[-1][0] is False


@pytest.mark.db
def test_changed_rules_stop_the_run(rig: Rig, tmp_path: Path) -> None:
    service = rig.service()
    rig.run(service, times(rig.src)[:2])
    with psycopg.connect(rig.url) as conn:
        conn.execute("UPDATE paper_runs SET settings_hash = 'other'")
    assert "settings changed" in rig.service().diverged


@pytest.mark.db
def test_ending_a_run_starts_a_new_one_and_keeps_a_kill_in_force(rig: Rig) -> None:
    service = rig.service()
    rig.run(service, times(rig.src)[:2])
    rig.clock.now += 1000
    svc.kill(service.store, None, "stop", rig.clock())
    service.store.end_run(service.run.run_id, rig.clock(), "test")
    rig.clock.now = CALM - 30_000
    new = rig.service()
    assert new.run.run_id != service.run.run_id
    rig.run(new, [CALM])
    events = rig.rows(
        "SELECT run_id, rule, action FROM risk_events WHERE rule = 'manual kill switch' "
        "AND run_id = %s",
        new.run.run_id,
    )
    assert (new.run.run_id, "manual kill switch", "triggered") in events


# ---------------------------------------------------------------------------- start-up


@pytest.mark.parametrize(
    ("env", "why"),
    [
        ({"DERIBIT_ENV": "public"}, "DERIBIT_ENV=test"),
        ({"DERIBIT_ENV": "test"}, "DERIBIT_TESTNET_CLIENT_ID"),
    ],
)
def test_startup_refusals(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env: dict[str, str], why: str
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.delenv("DERIBIT_TESTNET_CLIENT_ID", raising=False)
    monkeypatch.delenv("DERIBIT_TESTNET_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused@127.0.0.1:1/x")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(SystemExit, match=why):
        svc.main(["run"])


def test_live_trading_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LIVE_TRADING", "true")
    with pytest.raises(ValidationError, match="LIVE_TRADING=true is refused"):
        svc.main(["run"])


def test_a_production_deribit_env_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DERIBIT_ENV", "prod")
    with pytest.raises(ValidationError):
        svc.main(["run"])
