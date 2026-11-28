"""``optlab-paper replay``: the Phase 8 gate, run on the laptop.

The gate: "replay the same 7 days through the backtester and compare decisions trade by trade.
They must match, with every difference explained."

From the synced exports (``data/exports/v1``, the nightly export of both the market data and the
paper ledgers): the run's config and commands are replayed with the backtest engine over the
same minutes, and every minute's records are compared by hash with what the paper service
stored. A differing minute is shown record by record. The testnet ledger is summarised beside
it: what testnet filled, what it didn't, and the hourly checks.

    uv run optlab-data sync --from DAY --to DAY
    uv run optlab-paper replay [--run RUN_ID] [--to "2026-12-06T12:00"] [--out FILE]
"""

import argparse
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from optlab.domain.clock import MS_PER_MINUTE, datetime_to_ms, ms_to_datetime
from optlab.execution.service import settings_snapshot
from optlab.market_data.export import EXPORT_DIR
from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import ParquetSource
from optlab.simulator.config import BacktestConfig, Control
from optlab.simulator.live import WARM_UP_MS
from optlab.simulator.minutes import MinuteRecords, replay_minutes
from optlab.volatility.signals import precompute

ZERO = Decimal(0)
Row = dict[str, Any]


def read_table(root: Path, table: str) -> list[Row]:
    """Every exported row of ``table``, oldest day first."""
    out: list[Row] = []
    for folder in sorted((root / table).glob("date=*")):
        for path in sorted(folder.rglob("*.parquet")):
            out.extend(pq.read_table(path).to_pylist())
    return out


def _latest(rows: Iterable[Row], *key: str) -> list[Row]:
    """The last copy of each row (a run or a trade is exported again while it changes)."""
    return list({tuple(r[k] for k in key): r for r in rows}.values())


def _n(value: Any) -> str:
    if value is None:
        return "-"
    return format(Decimal(str(value)).normalize(), "f")


def _when(ts_ms: int | None) -> str:
    return "-" if ts_ms is None else f"{ms_to_datetime(ts_ms):%d %b %H:%M}"


@dataclass(frozen=True)
class Trade:
    group_id: str
    opened_ms: int
    closed_ms: int | None
    exit_reason: str
    pnl: str  # realised less fees, normalised


@dataclass
class ReplayResult:
    run_id: str
    start_ms: int
    end_ms: int
    commit: str
    paper_minutes: int = 0
    replay_minutes: int = 0
    only_paper: list[int] = field(default_factory=list)
    only_replay: list[int] = field(default_factory=list)
    differing: list[int] = field(default_factory=list)
    flagged_differently: list[int] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    paper_trades: list[Trade] = field(default_factory=list)
    replay_trades: list[Trade] = field(default_factory=list)
    paper_equity: str = ""
    replay_equity: str = ""
    controls: list[str] = field(default_factory=list)
    risk_events: list[str] = field(default_factory=list)
    testnet_orders: dict[str, int] = field(default_factory=dict)
    testnet_not_sent: list[str] = field(default_factory=list)
    testnet_cash: dict[str, Decimal] = field(default_factory=dict)  # per trade
    testnet_checks: int = 0
    testnet_mismatches: int = 0
    mismatch_details: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            self.paper_minutes > 0
            and not self.problems
            and not self.only_paper
            and not self.only_replay
            and not self.differing
        )


def _trade(group_id: str, opened: int, closed: int | None, reason: str, realised: Any,
           fees: Any) -> Trade:  # fmt: skip
    pnl = Decimal(str(realised)) - Decimal(str(fees))
    return Trade(group_id, opened, closed, reason, _n(pnl))


def _replayed_trades(records: Sequence[MinuteRecords]) -> list[Trade]:
    groups = {g.group_id: g for r in records for g in r.groups}
    return sorted(
        (_trade(g.group_id, g.opened_ms, g.closed_ms, g.exit_reason, g.realised, g.fees)
         for g in groups.values()),
        key=lambda t: (t.opened_ms, t.group_id),
    )  # fmt: skip


def _days(first_ms: int, last_ms: int) -> list[date]:
    day = ms_to_datetime(first_ms).date()
    out = []
    while day <= ms_to_datetime(last_ms).date():
        out.append(day)
        day += timedelta(days=1)
    return out


def replay(
    data_dir: Path,
    config_dir: Path = Path("configs"),
    *,
    run_id: str | None = None,
    end_ms: int | None = None,
) -> ReplayResult:
    root = data_dir / EXPORT_DIR
    runs = _latest(read_table(root, "paper_runs"), "run_id")
    if not runs:
        raise SystemExit("no paper run in the synced exports: sync the days of the run first")
    run = (
        next((r for r in runs if r["run_id"] == run_id), None)
        if run_id
        else max(runs, key=lambda r: r["start_ms"])
    )
    if run is None:
        raise SystemExit(f"no run {run_id}; synced: {[r['run_id'] for r in runs]}")
    rid = run["run_id"]

    def mine(table: str, *key: str) -> list[Row]:
        return _latest((r for r in read_table(root, table) if r.get("run_id") == rid), *key)

    stored = {r["ts_ms"]: r for r in mine("paper_minutes", "ts_ms")}
    if end_ms is not None:
        stored = {t: r for t, r in stored.items() if t < end_ms}
    if not stored:
        raise SystemExit(f"run {rid} has no exported minutes yet")
    end = end_ms or max(stored) + MS_PER_MINUTE
    result = ReplayResult(rid, run["start_ms"], end, run["git_commit"])
    result.paper_minutes = len(stored)

    _, local_hash = settings_snapshot(config_dir)
    if local_hash != run["settings_hash"]:
        result.problems.append(
            "the rules in this checkout differ from the run's (strategy, risk, fees, "
            "data quality or signal code): check out the run's commit"
        )
    applied = [
        r for r in _latest(read_table(root, "paper_controls"), "id")
        if r["run_id"] == rid and r["applied_ms"] is not None and r["applied_ms"] < end
    ]  # fmt: skip
    applied.sort(key=lambda r: (r["applied_ms"], r["id"]))
    controls = tuple(
        Control(at_ms=r["applied_ms"], action=r["action"], reason=r["reason"]) for r in applied
    )
    result.controls = [f"{_when(c.at_ms)} {c.action}: {c.reason}" for c in controls]
    config = BacktestConfig.model_validate(json.loads(run["config"])).model_copy(
        update={"end": ms_to_datetime(end), "controls": controls}
    )

    source = ParquetSource.from_data_dir(data_dir, cache_days=3)
    wanted = _days(run["start_ms"] - WARM_UP_MS, end - 1)
    missing = [d for d in wanted if d not in source.days()]
    if missing and any(d >= ms_to_datetime(run["start_ms"]).date() for d in missing):
        result.problems.append(f"days not synced: {', '.join(map(str, missing))}")
    signals = precompute(
        data_dir, load_quality_config(config_dir),
        days=[d for d in wanted if d not in missing], workers=3,
    )  # fmt: skip
    records = replay_minutes(config, source, config_dir=config_dir, signal_rows=signals)
    replayed = {r.ts_ms: r for r in records}
    result.replay_minutes = len(replayed)
    result.only_paper = sorted(set(stored) - set(replayed))
    result.only_replay = sorted(set(replayed) - set(stored))
    for ts in sorted(set(stored) & set(replayed)):
        if stored[ts]["flagged"] != replayed[ts].flagged:
            result.flagged_differently.append(ts)
        if stored[ts]["record_hash"] != replayed[ts].hash():
            result.differing.append(ts)
    for ts in result.differing[:5]:
        result.details.extend(_explain(root, rid, ts, stored[ts], replayed[ts]))

    result.paper_trades = sorted(
        (_trade(g["group_id"], g["opened_ms"], g["closed_ms"], g["exit_reason"], g["realised"],
                g["fees"]) for g in mine("paper_groups", "group_id") if g["opened_ms"] < end),
        key=lambda t: (t.opened_ms, t.group_id),
    )  # fmt: skip
    result.replay_trades = _replayed_trades(records)
    equity = [r for r in mine("paper_equity", "ts_ms") if r["ts_ms"] in stored]
    if equity:
        result.paper_equity = _n(max(equity, key=lambda r: r["ts_ms"])["equity"])
    if records and records[-1].equity:
        result.replay_equity = _n(records[-1].equity[-1].equity)
    result.risk_events = [
        f"{_when(e.ts_ms)} {e.rule} {e.action}: {e.detail}"
        for r in records for e in r.risk_events
    ]  # fmt: skip
    _testnet(result, mine)
    return result


def _explain(root: Path, run_id: str, ts: int, stored: Row, replayed: MinuteRecords) -> list[str]:
    """What the paper ledger stored and what the replay did at one differing minute."""
    out = [f"**{_when(ts)}** (flagged: paper {stored['flagged']}, replay {replayed.flagged})"]

    def at(table: str) -> list[Row]:
        return [
            r for r in read_table(root, table) if r.get("run_id") == run_id and r["ts_ms"] == ts
        ]

    def line(r: Row) -> str:
        return ", ".join(f"{k} {_n(v) if k in _NUMBERS else v}" for k, v in r.items()
                         if k in _SHOWN)  # fmt: skip

    for name, table, records in (
        ("orders", "paper_orders", replayed.orders),
        ("fills", "paper_fills", replayed.fills),
        ("equity", "paper_equity", replayed.equity),
    ):
        paper = sorted(line(r) for r in at(table))
        again = sorted(
            line(dict(zip(record.__dataclass_fields__, astuple(record), strict=True)))
            for record in records
        )
        if paper != again:
            out.append(f"- {name}, paper: {paper or 'none'}")
            out.append(f"- {name}, replay: {again or 'none'}")
    if len(out) == 1:
        out.append("- orders, fills and equity agree: holdings, trades or risk events differ")
    return out


_NUMBERS = {"amount", "price", "fee", "requested", "filled", "equity", "cash", "fees"}
_SHOWN = (*_NUMBERS, "ticket_id", "instrument", "direction", "status", "open_groups")


def _testnet(result: ReplayResult, mine: Any) -> None:
    orders = [o for o in mine("testnet_orders", "label") if o["ts_ms"] < result.end_ms]
    result.testnet_orders = dict(sorted(Counter(o["status"] for o in orders).items()))
    result.testnet_not_sent = [
        f"{_when(o['ts_ms'])} {o['group_id']}: {o['detail']}"
        for o in orders
        if o["status"] == "not sent"
    ]
    for t in mine("testnet_trades", "trade_id"):
        if t["ts_ms"] >= result.end_ms:
            continue
        cash = Decimal(t["amount"]) * Decimal(t["price"])
        sign = 1 if t["direction"] == "sell" else -1
        group = t["group_id"]
        result.testnet_cash[group] = (
            result.testnet_cash.get(group, ZERO) + sign * cash - Decimal(t["fee"])
        )
    checks = [c for c in mine("testnet_checks", "ts_ms") if c["ts_ms"] < result.end_ms]
    result.testnet_checks = len(checks)
    bad = [c for c in checks if not c["ok"]]
    result.testnet_mismatches = len(bad)
    result.mismatch_details = [
        f"{_when(c['ts_ms'])}: {'; '.join(json.loads(c['problems']))}" for c in bad[:20]
    ]


def _list(title: str, items: Sequence[str], limit: int = 30) -> list[str]:
    if not items:
        return [f"{title}: none."]
    more = [f"- ... and {len(items) - limit} more"] if len(items) > limit else []
    return [f"{title}:", "", *(f"- {i}" for i in items[:limit]), *more]


def report(r: ReplayResult) -> str:
    lines = [
        f"# Phase 8 replay: {'PASS' if r.ok else 'FAIL'}",
        "",
        f"Run `{r.run_id}` (commit `{r.commit[:7]}`), minutes {_when(r.start_ms)} to "
        f"{_when(r.end_ms)} UTC.",
        "",
        "| | paper ledger | replay |",
        "| --- | --- | --- |",
        f"| minutes | {r.paper_minutes} | {r.replay_minutes} |",
        f"| trades | {len(r.paper_trades)} | {len(r.replay_trades)} |",
        f"| last equity (USDC) | {r.paper_equity} | {r.replay_equity} |",
        "",
        f"Minutes whose records differ: {len(r.differing)}"
        + (f" (first: {', '.join(map(_when, r.differing[:10]))})" if r.differing else "")
        + f"; only in paper: {len(r.only_paper)}; only in the replay: {len(r.only_replay)}; "
        f"flagged differently: {len(r.flagged_differently)}.",
        "",
        *_list("Problems", r.problems),
        "",
        *r.details,
        "",
        "## Trades",
        "",
        "| trade | opened | closed | exit | paper P&L after fees | replay | testnet cash |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    replayed = {t.group_id: t for t in r.replay_trades}
    for t in r.paper_trades:
        again = replayed.get(t.group_id)
        cash = r.testnet_cash.get(t.group_id)
        lines.append(
            f"| {t.group_id} | {_when(t.opened_ms)} | {_when(t.closed_ms)} | "
            f"{t.exit_reason or 'open'} | {t.pnl} | {'-' if again is None else again.pnl} | "
            f"{'-' if cash is None else _n(cash)} |"
        )
    lines += [
        "",
        "Testnet cash: premiums received less paid, less fees, on testnet's own fills "
        "(settlements at testnet's delivery price). For a closed trade it compares with the "
        "paper P&L after fees; an open one isn't a P&L yet.",
        "",
        *_list("Commands", r.controls),
        "",
        *_list("Risk events", r.risk_events),
        "",
        "## Testnet copy",
        "",
        f"Orders by status: {r.testnet_orders or 'none'}.",
        "",
        *_list("Not sent", r.testnet_not_sent),
        "",
        f"Hourly testnet checks: {r.testnet_checks}, mismatches: {r.testnet_mismatches}.",
        "",
        *_list("Mismatches", r.mismatch_details),
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="optlab-paper replay", description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--config-dir", type=Path, default=Path("configs"))
    parser.add_argument("--run", help="the run id (default: the latest synced)")
    parser.add_argument("--to", help='replay minutes before this UTC time, "2026-12-06T12:00"')
    parser.add_argument("--out", type=Path, help="write the report here too")
    args = parser.parse_args(argv)
    end = None
    if args.to:
        end = datetime_to_ms(datetime.fromisoformat(args.to).replace(tzinfo=UTC))
    result = replay(args.data, args.config_dir, run_id=args.run, end_ms=end)
    text = report(result)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0 if result.ok else 1
