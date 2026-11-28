"""The Phase 8 paper service, ``optlab-paper``: v1 paper-traded on Deribit **testnet**.

Every minute, for each newly recorded snapshot:

1. any kill or resume command given before it is applied;
2. the paper ledger steps one minute, through the backtest's own code
   (``optlab.simulator.live``), and is saved with its hash in one transaction;
3. if the minute is live (processed within 3 minutes), the testnet copy follows
   (``optlab.execution.copier``); if not, an entry is recorded as missed and not sent;
4. every hour, the testnet ledger is checked against testnet (``optlab.execution.reconcile``);
5. healthchecks.io is pinged: a failure while the service is behind, a check mismatches, the
   drawdown kill switch has fired or the run is stopped.

A restart replays the run's minutes and must reproduce the stored ledger hash by hash; if it
doesn't (data, code or rules changed), the run stops and alerts, and nothing more is traded.

Nothing is ever sent anywhere but ``test.deribit.com``. Settings refuse LIVE_TRADING=true and
any DERIBIT_ENV but ``public`` or ``test``; this service also requires ``test``.

    optlab-paper run              the service (default)
    optlab-paper kill "reason"    no new spreads; cancel testnet orders; exits keep running
    optlab-paper resume "reason"  new spreads again (after a drawdown stop: peak restarts)
    optlab-paper status           the run, its ledger, testnet's, the last check
    optlab-paper end-run "why"    end the run; the service starts a new one when restarted
    optlab-paper testnet-check    sign in and read the testnet account (--roundtrip, --resting)
    optlab-paper replay           the Phase 8 gate, on the laptop (optlab.execution.replay)
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import signal
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import psycopg
import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

from optlab.config import Settings
from optlab.domain.clock import MS_PER_HOUR, MS_PER_MINUTE, floor_ms, ms_to_datetime
from optlab.execution.copier import Copier, CopyMinute
from optlab.execution.reconcile import Check, reconcile
from optlab.execution.store import TestnetStore
from optlab.execution.testnet import ProductionRefusedError, TestnetClient, TestnetError
from optlab.market_data import schema
from optlab.market_data.health import HealthchecksPinger
from optlab.market_data.quality import QualityConfig, load_quality_config
from optlab.market_data.view import DatabaseSource, MarketDataSource
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.fees import load_fees
from optlab.simulator.live import LiveEngine, Processed, next_ready, warm_up
from optlab.simulator.paper_store import PaperRun, PaperStore
from optlab.volatility.signals import SIGNALS_VERSION, SignalStore

logger = logging.getLogger("optlab.paper")

LIVE_LAG_MS = 3 * MS_PER_MINUTE  # a minute processed later than this sends no entry
BATCH_MINUTES = 120
CHECK_EVERY_MS = MS_PER_HOUR
PING_EVERY_MS = 5 * MS_PER_MINUTE
STALE_AFTER_MS = 10 * MS_PER_MINUTE
LATE = "the service was running late"
KILLED = "the kill switch is on"
# What decides v1's trades: a change mid-run would make the replay differ.
SETTINGS_FILES = ("strategies/v1.yaml", "risk/v1.yaml", "fees/deribit.yaml", "data_quality.yaml")


class PaperServiceSettings(BaseSettings):
    """Non-secret settings (``OPTLAB_`` prefix)."""

    model_config = SettingsConfigDict(env_prefix="OPTLAB_", extra="ignore", frozen=True)

    config_dir: Path = Path("configs")
    paper_poll_s: float = 10.0
    log_level: str = "INFO"


class Pinger(Protocol):
    def success(self, message: str) -> None: ...

    def fail(self, message: str) -> None: ...


class HealthPinger:
    def __init__(self, pinger: HealthchecksPinger) -> None:
        self._pinger = pinger

    def success(self, message: str) -> None:
        asyncio.run(self._pinger.success(message))

    def fail(self, message: str) -> None:
        asyncio.run(self._pinger.fail(message))


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _when(ts_ms: int) -> str:
    return f"{ms_to_datetime(ts_ms):%Y-%m-%d %H:%M} UTC"


def settings_snapshot(config_dir: Path) -> tuple[dict[str, object], str]:
    data: dict[str, object] = {
        name: yaml.safe_load((config_dir / name).read_text(encoding="utf-8"))
        for name in SETTINGS_FILES
    }
    data["signals_version"] = SIGNALS_VERSION
    text = json.dumps(data, sort_keys=True, default=str)
    return json.loads(text), hashlib.sha256(text.encode()).hexdigest()


@dataclass
class PaperService:
    source: MarketDataSource
    store: PaperStore
    testnet: TestnetStore
    client: TestnetClient
    pinger: Pinger
    config_dir: Path
    quality: QualityConfig
    clock_ms: Callable[[], int]
    git_commit: str = "unknown"
    run: PaperRun = field(init=False)
    engine: LiveEngine = field(init=False)
    copier: Copier = field(init=False)
    diverged: str = field(init=False, default="")
    last_ms: int = field(init=False, default=0)
    _check: Check | None = field(init=False, default=None)
    _checked_ms: int | None = field(init=False, default=None)
    _pinged_ms: int | None = field(init=False, default=None)

    # ------------------------------------------------------------------ start

    def start(self) -> None:
        settings, digest = settings_snapshot(self.config_dir)
        run = self.store.current_run()
        if run is None:
            run = self._new_run(settings, digest)
        self.run = run
        self.copier = Copier(
            self.client, self.testnet, run.run_id, self.clock_ms, load_fees(self.config_dir)
        )
        self.last_ms = run.start_ms - 1
        if run.status == "diverged":
            self.diverged = run.note
        elif run.settings_hash != digest:
            self._diverge(
                "settings changed since the run started (strategy, risk, fees, data-quality "
                "or signal code): end the run to start a new one"
            )
        else:
            self._catch_up()
        logger.info(
            "paper run %s (from %s, commit %s): processed to %s%s",
            run.run_id, _when(run.start_ms), run.git_commit[:7], _when(self.last_ms),
            f"; STOPPED: {self.diverged}" if self.diverged else "",
        )  # fmt: skip

    def _new_run(self, settings: dict[str, object], digest: str) -> PaperRun:
        started = floor_ms(self.clock_ms(), MS_PER_MINUTE)
        logger.info("new run: computing the signals of the last 49 hours (a few minutes)")
        rows = warm_up(self.source, self.quality, started)
        start = floor_ms(self.clock_ms(), MS_PER_MINUTE) + MS_PER_MINUTE
        signals = SignalStore(self.source, self.quality, rows=rows)
        for t in signals.minutes(started, start - 1):  # the minutes the warm-up took
            signals.at(t)
        config = BacktestConfig(
            name="paper-v1",
            description="Phase 8 paper run",
            start=ms_to_datetime(start),
            end=datetime(2100, 1, 1, tzinfo=UTC),
            strategy=StrategyConfig(name="v1"),
        )
        created = self.clock_ms()
        run = PaperRun(
            run_id=f"{ms_to_datetime(created):%Y%m%dT%H%M%SZ}-paper-v1",
            config=config,
            settings=settings,
            settings_hash=digest,
            git_commit=self.git_commit,
            start_ms=start,
            created_ms=created,
        )
        carried = self.store.kill_in_force(created)
        self.store.create_run(run, signals.rows.values())
        if carried:  # a kill stays until a resume, whatever run it was given in
            self.store.request_control("kill", "carried over from the run before", start)
        return run

    def _catch_up(self) -> None:
        run_id = self.run.run_id
        config = self.run.config.model_copy(
            update={"controls": self.store.applied_controls(run_id)}
        )
        self.engine = LiveEngine(
            self.source, config, self.quality, config_dir=self.config_dir,
            signal_rows=self.store.signal_rows(run_id),
        )  # fmt: skip
        stored = self.store.stored_minutes(run_id)
        if stored:
            logger.info("catching up: replaying %d minutes", len(stored))
        for ts, expected in stored:
            records = self.engine.process(ts).records
            self.engine.trim()
            if records.hash() != expected:
                self._diverge(
                    f"replaying {_when(ts)} gives a different ledger than the one stored: "
                    "data or code changed since"
                )
                return
            self.last_ms = ts
        self.store.save_signals(run_id, self.engine.new_signal_rows())

    def _diverge(self, why: str) -> None:
        self.diverged = why
        self.store.set_status(self.run.run_id, "diverged", why)
        logger.error("paper run %s STOPPED: %s", self.run.run_id, why)

    # ------------------------------------------------------------------ one loop

    def step(self) -> int:
        """Process the minutes that are ready (at most ``BATCH_MINUTES``); how many."""
        if self.diverged:
            self._health(force=False)
            return 0
        times = next_ready(self.source, self.last_ms, self.clock_ms())[:BATCH_MINUTES]
        for ts in times:
            self._minute(ts)
        caught_up = len(times) < BATCH_MINUTES
        alert = False
        if caught_up and self.last_ms >= self.run.start_ms and self._check_due():
            alert = not self._reconcile()
        self._health(force=alert)
        return len(times)

    def _minute(self, ts: int) -> None:
        pending = self.store.pending_controls(ts)
        for _, control in pending:
            self.engine.add_control(control)
        processed = self.engine.process(ts)
        done = self.clock_ms()
        live = done - ts <= LIVE_LAG_MS
        self.store.save_minute(
            self.run.run_id,
            processed.records,
            flags=processed.flags,
            processed_ms=done,
            live=live,
            signals=self.engine.new_signal_rows(),
            applied_controls=[i for i, _ in pending],
        )
        self.engine.trim()
        self.last_ms = ts
        self._log(processed)
        if any(c.action == "kill" for _, c in pending):
            self._cancel_all()
        self._copy(processed, live)

    def _log(self, processed: Processed) -> None:
        records = processed.records
        when = _when(records.ts_ms)
        for f in records.fills:
            logger.info(
                "paper %s: %s %s %s %s at %s, fee %s (%s)",
                when, f.kind, f.direction, f.amount, f.instrument, f.price, f.fee, f.group_id,
            )  # fmt: skip
        for e in records.risk_events:
            logger.warning("paper %s: %s %s: %s", when, e.rule, e.action, e.detail)

    def _cancel_all(self) -> None:
        try:
            logger.warning("kill switch: cancelled %d testnet orders", self.client.cancel_all())
        except Exception as e:
            logger.error("kill switch: could not cancel testnet orders (%s)", e)

    def _copy(self, processed: Processed, live: bool) -> None:
        bt = self.engine.backtest
        ts = processed.records.ts_ms
        entries = {
            g.group_id: legs
            for g in processed.records.groups
            if g.opened_ms == ts and (legs := bt.groups[g.group_id].open_legs())
        }
        try:
            if not live:
                if entries:
                    self.copier.missed(CopyMinute(ts, entries, {}, {}, entries_blocked=LATE))
                return
            holdings = self.testnet.holdings(self.run.run_id)
            names = {n for legs in (*entries.values(), *holdings.values()) for n in legs}
            quotes: dict[str, tuple[Decimal | None, Decimal | None]] = {}
            for name in names:
                quote = processed.state.options.get(name)
                if quote is not None:
                    quotes[name] = (quote.bid, quote.ask)
            blocked = KILLED if self.store.kill_in_force(self.clock_ms()) else ""
            paper = {gid: dict(g.legs) for gid, g in bt.groups.items()}
            self.copier.minute(CopyMinute(ts, entries, paper, quotes, entries_blocked=blocked))
        except Exception:
            # Testnet never affects the paper ledger (Damian's option 1).
            logger.exception("testnet copy of %s failed; the paper ledger is unaffected",
                             _when(ts))  # fmt: skip

    # ------------------------------------------------------------------ checks and health

    def _check_due(self) -> bool:
        return self._checked_ms is None or self.clock_ms() - self._checked_ms >= CHECK_EVERY_MS

    def _reconcile(self) -> bool:
        run_id = self.run.run_id
        self.copier.resolve()
        self.copier.settle(self.clock_ms())
        check = reconcile(
            self.client,
            trades=self.testnet.trades(run_id),
            orders=self.testnet.orders(run_id),
            holdings=self.testnet.holdings(run_id),
            since_ms=self.run.start_ms,
            now_ms=self.clock_ms(),
        )
        equity = self.store.latest_equity(run_id)
        self.testnet.save_check(
            run_id, check, *(equity[:2] if equity is not None else (None, None))
        )
        self._check, self._checked_ms = check, check.ts_ms
        if not check.ok:
            logger.error("testnet MISMATCH: %s", "; ".join(check.problems))
        return check.ok

    def summary(self) -> tuple[bool, str]:
        """Healthy or not, and why: what healthchecks.io is told."""
        if self.diverged:
            return False, f"run stopped: {self.diverged}"
        parts = [f"run {self.run.run_id}", f"processed to {_when(self.last_ms)}"]
        healthy = self.clock_ms() - self.last_ms <= STALE_AFTER_MS
        if not healthy:
            parts.append("BEHIND")
        state = self.engine.backtest.gateway.state
        if state.killed:
            healthy = False
            parts.append("the 10% drawdown kill switch has fired: review, then resume")
        if state.manual_kill:
            parts.append("your kill switch is on")
        equity = self.store.latest_equity(self.run.run_id)
        if equity is not None:
            parts.append(f"equity {equity[0]:,.2f} USDC, {equity[2]} open spreads")
        if self._check is not None and not self._check.ok:
            healthy = False
            parts.append("testnet MISMATCH: " + "; ".join(self._check.problems[:3]))
        return healthy, "; ".join(parts)

    def _health(self, *, force: bool) -> None:
        now = self.clock_ms()
        healthy, message = self.summary()
        self.store.heartbeat(self.run.run_id, now, self.last_ms, message[:2000])
        if not force and self._pinged_ms is not None and now - self._pinged_ms < PING_EVERY_MS:
            return
        self._pinged_ms = now
        (self.pinger.success if healthy else self.pinger.fail)(message)


# ------------------------------------------------------------------------------------ commands


def kill(store: PaperStore, client: TestnetClient | None, reason: str, at_ms: int) -> str:
    """The kill switch: recorded first, then testnet's open orders cancelled."""
    store.request_control("kill", reason, at_ms)
    lines = [
        f"Kill switch ON (recorded {ms_to_datetime(at_ms):%Y-%m-%d %H:%M:%S} UTC): no new "
        "spreads from the next minute the paper service processes; exits keep running.",
        'To allow new spreads again: optlab-paper resume "reason"',
    ]
    if client is None:
        lines.append(
            "Testnet: no key here, so no order was cancelled now; the service cancels them "
            "when it applies the kill."
        )
    else:
        try:
            lines.append(f"Testnet: cancelled {client.cancel_all()} open order(s).")
        except Exception as e:
            lines.append(f"Testnet: could not cancel orders ({e}); the service will try again.")
    return "\n".join(lines)


def resume(store: PaperStore, reason: str, at_ms: int) -> str:
    store.request_control("resume", reason, at_ms)
    return (
        f"Kill switch resumed (recorded {ms_to_datetime(at_ms):%Y-%m-%d %H:%M:%S} UTC): new "
        "spreads are allowed from the next minute; after a 10% drawdown stop the peak restarts "
        "from equity then."
    )


def status(store: PaperStore, testnet: TestnetStore, at_ms: int) -> str:
    run = store.current_run()
    if run is None:
        return "No paper run yet."
    lines = [
        f"Run {run.run_id}: {run.status}, from {_when(run.start_ms)}, commit {run.git_commit[:7]}",
    ]
    if run.note:
        lines.append(f"  {run.note}")
    beat = store.status(run.run_id)
    if beat is not None:
        updated, last, note = beat
        lines.append(f"Service seen {(at_ms - updated) / 1000:.0f} s ago. {note}")
        if last is not None:
            lines.append(f"Last minute processed: {_when(last)}")
    lines.append(f"Kill switch: {'ON' if store.kill_in_force(at_ms) else 'off'}")
    equity = store.latest_equity(run.run_id)
    if equity is not None:
        lines.append(f"Paper equity {equity[0]:,.2f} USDC; initial margin {equity[1]:,.2f}")
    held = testnet.holdings(run.run_id)
    if any(held.values()):
        lines.append("Testnet holds:")
        lines.extend(
            f"  {g}: " + ", ".join(f"{q:+f} {n}" for n, q in sorted(legs.items()))
            for g, legs in sorted(held.items())
            if legs
        )
    else:
        lines.append("Testnet holds nothing.")
    check = testnet.last_check(run.run_id)
    if check is not None:
        result = "OK" if check.ok else "MISMATCH: " + "; ".join(check.problems)
        lines.append(f"Last testnet check {_when(check.ts_ms)}: {result}")
    events = store.risk_events(run.run_id, limit=5)
    if events:
        lines.append("Latest risk events:")
        lines.extend(f"  {_when(t)} {rule} {action}: {d}" for t, rule, action, d in events)
    return "\n".join(lines)


# ------------------------------------------------------------------------------------ program


def _database_url(settings: Settings) -> str:
    if settings.database_url is None:
        raise SystemExit("DATABASE_URL is not set: the paper service needs the database")
    return settings.database_url.get_secret_value()


def testnet_client(settings: Settings) -> TestnetClient:
    """The signed-in client, or the reason it can't be made (fails at start-up)."""
    if settings.deribit_env != "test":
        raise SystemExit(
            "the paper service needs DERIBIT_ENV=test: orders go to Deribit testnet only"
        )
    client_id, secret = settings.deribit_testnet_client_id, settings.deribit_testnet_client_secret
    if client_id is None or secret is None:
        raise SystemExit(
            "DERIBIT_TESTNET_CLIENT_ID and DERIBIT_TESTNET_CLIENT_SECRET must be set in .env "
            "(a key made at test.deribit.com)"
        )
    return TestnetClient(client_id, secret)


def _connect(client: TestnetClient) -> None:
    try:
        client.connect()
    except (TestnetError, ProductionRefusedError) as e:
        raise SystemExit(f"testnet sign-in failed: {e}") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="optlab-paper", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="the paper service (default)")
    for name in ("kill", "resume", "end-run"):
        p = sub.add_parser(name)
        p.add_argument("reason", help="why (recorded)")
    sub.add_parser("status")
    check = sub.add_parser("testnet-check", help="sign in and read the testnet account")
    check.add_argument("--roundtrip", action="store_true", help="a 0.01 BTC spread in and out")
    check.add_argument("--resting", action="store_true", help="leave one order for the kill test")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list[:1] == ["replay"]:
        from optlab.execution.replay import main as replay_main

        return replay_main(args_list[1:])
    settings = Settings()  # refuses LIVE_TRADING=true and any other DERIBIT_ENV
    paper = PaperServiceSettings()
    args = _parser().parse_args(args_list)
    command = args.command or "run"
    logging.basicConfig(
        level=paper.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.Formatter.converter = time.gmtime

    if command == "testnet-check":
        from optlab.execution.check import check_testnet

        checked = testnet_client(settings)
        _connect(checked)
        return check_testnet(checked, settings, paper.config_dir,
                             roundtrip=args.roundtrip, resting=args.resting)  # fmt: skip

    client: TestnetClient | None = None
    if command == "run":
        client = testnet_client(settings)
        _connect(client)  # a production key stops the service here
    url = _database_url(settings)
    schema.check_url(url, (*schema.VIEW_TABLES, *schema.PAPER_TABLES), "the paper service")
    store = PaperStore.connect(url, "optlab-paper")
    testnet = TestnetStore(psycopg.connect(url, autocommit=True, application_name="optlab-paper"))

    if command == "kill":
        keys = settings.deribit_testnet_client_id and settings.deribit_testnet_client_secret
        killer = testnet_client(settings) if keys and settings.deribit_env == "test" else None
        print(kill(store, killer, args.reason, now_ms()))
        return 0
    if command == "resume":
        print(resume(store, args.reason, now_ms()))
        return 0
    if command == "status":
        print(status(store, testnet, now_ms()))
        return 0
    if command == "end-run":
        run = store.current_run()
        if run is None:
            print("No paper run to end.")
            return 0
        store.end_run(run.run_id, now_ms(), args.reason)
        print(f"Run {run.run_id} ended. Restart the paper service to start a new one.")
        return 0

    assert client is not None  # noqa: S101 - "run" made it above
    service = PaperService(
        source=DatabaseSource(url),
        store=store,
        testnet=testnet,
        client=client,
        pinger=HealthPinger(HealthchecksPinger("paper", settings.hc_ping_url_paper)),
        config_dir=paper.config_dir,
        quality=load_quality_config(paper.config_dir),
        clock_ms=now_ms,
        git_commit=os.environ.get("GIT_COMMIT", "unknown"),
    )
    logger.info("paper service starting: orders go to Deribit TESTNET only (%s)",
                " ".join(client.scopes))  # fmt: skip
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # stop like Ctrl-C
    try:
        service.start()
        while True:
            if service.step() == 0:
                time.sleep(paper.paper_poll_s)
    except KeyboardInterrupt:
        logger.info("stopped by signal")
        return 0
    except (psycopg.Error, OSError):
        # Restarted by Docker; the start-up replays the run, so nothing is lost or repeated.
        logger.exception("stopping after an error; restarting replays the run")
        time.sleep(30)
        return 1
