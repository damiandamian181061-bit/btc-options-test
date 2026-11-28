"""The testnet ledger in PostgreSQL (``testnet_*``, migration 0006)."""

import json
from dataclasses import astuple, replace
from decimal import Decimal
from typing import Any

import psycopg

from optlab.execution.copier import OrderRow, TradeRow
from optlab.execution.reconcile import Check

_ORDER_COLUMNS = (
    "label, run_id, group_id, ts_ms, sent_ms, purpose, instrument, direction, amount, price, "
    "reduce_only, status, filled, order_id, detail"
)


class TestnetStore:
    """``optlab.execution.copier.CopyStore`` on an autocommit connection."""

    __test__ = False

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self.conn = conn

    def add_order(self, row: OrderRow) -> None:
        self.conn.execute(
            f"INSERT INTO testnet_orders ({_ORDER_COLUMNS}) "  # noqa: S608 - constant columns
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            astuple(row),
        )

    def update_order(self, row: OrderRow) -> None:
        self.conn.execute(
            "UPDATE testnet_orders SET status = %s, filled = %s, order_id = %s, detail = %s "
            "WHERE label = %s",
            (row.status, row.filled, row.order_id, row.detail, row.label),
        )

    def _orders(self, where: str, params: tuple[Any, ...]) -> list[OrderRow]:
        rows = self.conn.execute(
            f"SELECT {_ORDER_COLUMNS} FROM testnet_orders WHERE {where} "  # noqa: S608
            "ORDER BY sent_ms, label",
            params,
        ).fetchall()
        return [OrderRow(*r) for r in rows]

    def orders(self, run_id: str) -> list[OrderRow]:
        return self._orders("run_id = %s", (run_id,))

    def pending_orders(self, run_id: str) -> list[OrderRow]:
        return self._orders("run_id = %s AND status = 'sending'", (run_id,))

    def entry_attempted(self, run_id: str, group_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM testnet_orders WHERE run_id = %s AND group_id = %s "
            "AND purpose = 'entry' LIMIT 1",
            (run_id, group_id),
        ).fetchone()
        return row is not None

    def order_count(self, run_id: str) -> int:
        row = self.conn.execute(
            "SELECT count(*) FROM testnet_orders WHERE run_id = %s", (run_id,)
        ).fetchone()
        return 0 if row is None else int(row[0])

    def add_trades(self, rows: list[TradeRow]) -> None:
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO testnet_trades (trade_id, run_id, label, group_id, ts_ms, "
                "instrument, direction, amount, price, fee, kind) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (trade_id) DO NOTHING",
                [astuple(r) for r in rows],
            )

    def trades(self, run_id: str) -> list[TradeRow]:
        rows = self.conn.execute(
            "SELECT trade_id, run_id, label, group_id, ts_ms, instrument, direction, amount, "
            "price, fee, kind FROM testnet_trades WHERE run_id = %s ORDER BY ts_ms, trade_id",
            (run_id,),
        ).fetchall()
        return [TradeRow(*r) for r in rows]

    def holdings(self, run_id: str) -> dict[str, dict[str, Decimal]]:
        rows = self.conn.execute(
            "SELECT group_id, instrument, "
            "sum(CASE direction WHEN 'buy' THEN amount ELSE -amount END) "
            "FROM testnet_trades WHERE run_id = %s GROUP BY group_id, instrument",
            (run_id,),
        ).fetchall()
        out: dict[str, dict[str, Decimal]] = {}
        for group_id, instrument, qty in rows:
            legs = out.setdefault(group_id, {})
            if qty:
                legs[instrument] = qty.normalize()
        return out

    # ------------------------------------------------------------------ hourly checks

    def save_check(
        self, run_id: str, check: Check, paper_equity: Decimal | None, paper_im: Decimal | None
    ) -> None:
        account = check.account
        self.conn.execute(
            "INSERT INTO testnet_checks (run_id, ts_ms, ok, problems, expected, positions, "
            "equity, initial_margin, maintenance_margin, paper_equity, paper_initial_margin) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                run_id, check.ts_ms, check.ok, json.dumps(check.problems),
                _amounts(check.expected), _amounts(check.positions),
                None if account is None else account.equity,
                None if account is None else account.initial_margin,
                None if account is None else account.maintenance_margin,
                paper_equity, paper_im,
            ),
        )  # fmt: skip

    def last_check(self, run_id: str) -> Check | None:
        row = self.conn.execute(
            "SELECT ts_ms, ok, problems FROM testnet_checks WHERE run_id = %s "
            "ORDER BY ts_ms DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return replace(Check(int(row[0]), bool(row[1])), problems=list(row[2]))


def _amounts(values: dict[str, Decimal]) -> str:
    return json.dumps({k: format(v, "f") for k, v in sorted(values.items())})
