"""The paper ledger in PostgreSQL (``paper_*``, migration 0006).

Each processed minute is written in one transaction: its records, the minute's hash, the
signals it computed and any command it applied. A crash between minutes loses nothing, and one
inside a minute leaves no trace of it.
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, astuple, dataclass
from typing import Any

import psycopg
from psycopg import sql

from optlab.simulator.config import BacktestConfig, Control
from optlab.simulator.minutes import MinuteRecords
from optlab.simulator.runinfo import config_hash
from optlab.volatility.signals import SignalRow


@dataclass(frozen=True)
class PaperRun:
    run_id: str
    config: BacktestConfig  # without controls: those are in paper_controls
    settings: Mapping[str, Any]  # the rules files as read when the run started
    settings_hash: str
    git_commit: str
    start_ms: int
    created_ms: int
    status: str = "running"  # running, diverged or ended
    note: str = ""


def _rows(cur: psycopg.Cursor[Any], table: str, columns: Sequence[str],
          rows: Iterable[Sequence[Any]], conflict: str = "") -> None:  # fmt: skip
    values = list(rows)
    if not values:
        return
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) {}").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() * len(columns)),
        sql.SQL(conflict),
    )
    cur.executemany(query, values)


class PaperStore:
    """The connection must be in autocommit; writes open their own transactions."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self.conn = conn

    @classmethod
    def connect(cls, url: str, who: str = "optlab-paper") -> "PaperStore":
        return cls(psycopg.connect(url, autocommit=True, application_name=who))

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ runs

    def current_run(self) -> PaperRun | None:
        """The run that has not ended, if any."""
        row = self.conn.execute(
            "SELECT run_id, config, settings, settings_hash, git_commit, start_ms, created_ms, "
            "status, note FROM paper_runs WHERE status <> 'ended'"
        ).fetchone()
        if row is None:
            return None
        run_id, config, settings, h, commit, start_ms, created_ms, status, note = row
        return PaperRun(
            run_id, BacktestConfig.model_validate(config), settings, h, commit, start_ms,
            created_ms, status, note,
        )  # fmt: skip

    def create_run(self, run: PaperRun, signals: Iterable[SignalRow]) -> None:
        config = run.config.model_dump(mode="json")
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO paper_runs (run_id, name, config, config_hash, settings, "
                "settings_hash, git_commit, start_ms, created_ms, status, note) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    run.run_id, run.config.name, json.dumps(config), config_hash(run.config),
                    json.dumps(dict(run.settings)), run.settings_hash, run.git_commit,
                    run.start_ms, run.created_ms, run.status, run.note,
                ),
            )  # fmt: skip
            self._signals(cur, run.run_id, signals)

    def set_status(self, run_id: str, status: str, note: str) -> None:
        self.conn.execute(
            "UPDATE paper_runs SET status = %s, note = %s WHERE run_id = %s",
            (status, note, run_id),
        )

    def end_run(self, run_id: str, ended_ms: int, note: str) -> None:
        self.conn.execute(
            "UPDATE paper_runs SET status = 'ended', ended_ms = %s, note = %s WHERE run_id = %s",
            (ended_ms, note, run_id),
        )

    # ------------------------------------------------------------------ signals

    def save_signals(self, run_id: str, signals: Iterable[SignalRow]) -> None:
        with self.conn.transaction(), self.conn.cursor() as cur:
            self._signals(cur, run_id, signals)

    @staticmethod
    def _signals(cur: psycopg.Cursor[Any], run_id: str, signals: Iterable[SignalRow]) -> None:
        _rows(
            cur, "paper_signals", ("run_id", "ts_ms", "signals"),
            ((run_id, r.ts_ms, json.dumps({**asdict(r), "flags": list(r.flags)}))
             for r in signals),
            conflict="ON CONFLICT (run_id, ts_ms) DO NOTHING",
        )  # fmt: skip

    def signal_rows(self, run_id: str) -> dict[int, SignalRow]:
        rows = self.conn.execute(
            "SELECT signals FROM paper_signals WHERE run_id = %s ORDER BY ts_ms", (run_id,)
        ).fetchall()
        out = {}
        for (data,) in rows:
            row = SignalRow(**{**data, "flags": tuple(data["flags"])})
            out[row.ts_ms] = row
        return out

    # ------------------------------------------------------------------ minutes

    def save_minute(
        self,
        run_id: str,
        records: MinuteRecords,
        *,
        flags: Sequence[str],
        processed_ms: int,
        live: bool,
        signals: Iterable[SignalRow] = (),
        applied_controls: Sequence[int] = (),
    ) -> None:
        ts = records.ts_ms
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO paper_minutes (run_id, ts_ms, flagged, flags, record_hash, "
                "processed_ms, live) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (run_id, ts, records.flagged, ",".join(flags), records.hash(), processed_ms,
                 live),
            )  # fmt: skip
            _rows(cur, "paper_orders",
                  ("run_id", "ticket_id", "group_id", "ts_ms", "leg", "instrument", "direction",
                   "intent", "requested", "filled", "status", "reason", "detail"),
                  ((run_id, *astuple(r)) for r in records.orders))  # fmt: skip
            _rows(cur, "paper_fills",
                  ("run_id", "fill_id", "ticket_id", "group_id", "ts_ms", "instrument", "kind",
                   "direction", "amount", "price", "fee", "index_price", "mid", "mark",
                   "delivery_price"),
                  ((run_id, *astuple(r)) for r in records.fills))  # fmt: skip
            _rows(cur, "paper_positions",
                  ("run_id", "seq", "ts_ms", "group_id", "instrument", "qty", "entry_value"),
                  ((run_id, records.position_seq + i, *astuple(r))
                   for i, r in enumerate(records.positions)))  # fmt: skip
            _rows(cur, "paper_equity",
                  ("run_id", "ts_ms", "equity", "liquidation_equity", "cash", "option_value",
                   "hedge_unrealised", "option_pnl", "hedge_pnl", "fees", "funding",
                   "open_groups", "max_loss", "initial_margin", "maintenance_margin", "delta",
                   "vega", "stale_marks"),
                  ((run_id, *astuple(r)) for r in records.equity))  # fmt: skip
            _rows(cur, "paper_holdings",
                  ("run_id", "ts_ms", "instrument", "qty", "mark", "stale", "forward", "iv",
                   "bid", "ask"),
                  ((run_id, *astuple(r)) for r in records.holdings))  # fmt: skip
            _rows(cur, "paper_groups",
                  ("run_id", "group_id", "opened_ms", "closed_ms", "thesis", "reason",
                   "exit_reason", "realised", "fees"),
                  ((run_id, *astuple(r)) for r in records.groups),
                  conflict="ON CONFLICT (run_id, group_id) DO UPDATE SET "
                  "closed_ms = EXCLUDED.closed_ms, exit_reason = EXCLUDED.exit_reason, "
                  "realised = EXCLUDED.realised, fees = EXCLUDED.fees")  # fmt: skip
            cur.executemany(
                "INSERT INTO risk_events (source, run_id, ts_ms, rule, action, detail, ticket_id,"
                " group_id, value, limit_value)"
                " VALUES ('paper', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, e.ts_ms, e.rule, e.action, e.detail, e.ticket_id, e.group_id, e.value,
                  e.limit) for e in records.risk_events],
            )  # fmt: skip
            self._signals(cur, run_id, signals)
            for control_id in applied_controls:
                cur.execute(
                    "UPDATE paper_controls SET run_id = %s, applied_ms = %s WHERE id = %s",
                    (run_id, ts, control_id),
                )

    def stored_minutes(self, run_id: str) -> list[tuple[int, str]]:
        rows = self.conn.execute(
            "SELECT ts_ms, record_hash FROM paper_minutes WHERE run_id = %s ORDER BY ts_ms",
            (run_id,),
        ).fetchall()
        return [(int(t), str(h)) for t, h in rows]

    def latest_equity(self, run_id: str) -> tuple[Any, Any, int] | None:
        """(equity, initial margin, open spreads) at the last processed minute."""
        row = self.conn.execute(
            "SELECT equity, initial_margin, open_groups FROM paper_equity WHERE run_id = %s "
            "ORDER BY ts_ms DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return None if row is None else (row[0], row[1], int(row[2]))

    def risk_events(self, run_id: str, limit: int = 10) -> list[tuple[int, str, str, str]]:
        rows = self.conn.execute(
            "SELECT ts_ms, rule, action, detail FROM risk_events WHERE source = 'paper' AND "
            "run_id = %s ORDER BY ts_ms DESC, id DESC LIMIT %s",
            (run_id, limit),
        ).fetchall()
        return [(int(t), str(r), str(a), str(d)) for t, r, a, d in rows]

    # ------------------------------------------------------------------ commands

    def request_control(self, action: str, reason: str, requested_ms: int) -> int:
        row = self.conn.execute(
            "INSERT INTO paper_controls (action, reason, requested_ms) VALUES (%s, %s, %s) "
            "RETURNING id",
            (action, reason, requested_ms),
        ).fetchone()
        assert row is not None  # noqa: S101 - RETURNING gives one row
        return int(row[0])

    def pending_controls(self, upto_ms: int) -> list[tuple[int, Control]]:
        """Commands not applied yet that were given at or before ``upto_ms``, oldest first."""
        rows = self.conn.execute(
            "SELECT id, action, reason, requested_ms FROM paper_controls "
            "WHERE applied_ms IS NULL AND requested_ms <= %s ORDER BY requested_ms, id",
            (upto_ms,),
        ).fetchall()
        return [(int(i), Control(at_ms=int(t), action=a, reason=r)) for i, a, r, t in rows]

    def applied_controls(self, run_id: str) -> tuple[Control, ...]:
        """The run's commands, dated by the minute each was applied (what a replay uses)."""
        rows = self.conn.execute(
            "SELECT action, reason, applied_ms FROM paper_controls WHERE run_id = %s "
            "ORDER BY applied_ms, id",
            (run_id,),
        ).fetchall()
        return tuple(Control(at_ms=int(t), action=a, reason=r) for a, r, t in rows)

    def kill_in_force(self, now_ms: int) -> bool:
        """Is the last command given up to now a kill (applied yet or not)?"""
        row = self.conn.execute(
            "SELECT action FROM paper_controls WHERE requested_ms <= %s "
            "ORDER BY requested_ms DESC, id DESC LIMIT 1",
            (now_ms,),
        ).fetchone()
        return row is not None and row[0] == "kill"

    # ------------------------------------------------------------------ heartbeat

    def heartbeat(self, run_id: str, now_ms: int, last_minute_ms: int | None, note: str) -> None:
        self.conn.execute(
            "INSERT INTO paper_status (run_id, updated_ms, last_minute_ms, note) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (run_id) DO UPDATE SET "
            "updated_ms = EXCLUDED.updated_ms, last_minute_ms = EXCLUDED.last_minute_ms, "
            "note = EXCLUDED.note",
            (run_id, now_ms, last_minute_ms, note),
        )

    def status(self, run_id: str) -> tuple[int, int | None, str] | None:
        row = self.conn.execute(
            "SELECT updated_ms, last_minute_ms, note FROM paper_status WHERE run_id = %s",
            (run_id,),
        ).fetchone()
        return None if row is None else (int(row[0]), row[1], str(row[2]))
