"""The made-up paper market loaded into a database, as the recorder would have written it."""

from typing import Any

import psycopg

from optlab.domain.clock import MS_PER_HOUR, floor_ms, ms_to_datetime
from tests.backtest.market import MemorySource
from tests.market_data.synthetic import INSTRUMENT_COLUMNS, copy_rows


def _by_columns(conn: psycopg.Connection[Any], table: str, rows: list[dict[str, Any]]) -> None:
    columns = [
        str(r[0])
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = %s ORDER BY ordinal_position",
            (table,),
        )
    ]
    usable = [c for c in columns if c == "ts" or c in rows[0]]
    copy_rows(
        conn,
        table,
        usable,
        ([ms_to_datetime(r["ts_ms"]) if c == "ts" else r[c] for c in usable] for r in rows),
    )


def load(url: str, source: MemorySource) -> None:
    with psycopg.connect(url) as conn:
        instruments = source._instruments.to_pylist()
        for r in instruments:
            r["last_seen_ms"] = r["first_seen_ms"]
        copy_rows(
            conn,
            "instruments",
            INSTRUMENT_COLUMNS,
            ([r.get(c) for c in INSTRUMENT_COLUMNS] for r in instruments),
        )
        _by_columns(conn, "option_quotes", source._quotes.to_pylist())
        _by_columns(conn, "underlying_ticks", source._unders.to_pylist())
        copy_rows(
            conn,
            "delivery_prices",
            ("index_name", "delivery_date", "delivery_price", "currency", "recorded_ms"),
            (
                (r["index_name"], r["delivery_date"], r["delivery_price"], r["currency"],
                 r["recorded_ms"])
                for r in source._prices.to_pylist()
            ),
        )  # fmt: skip
        for q in source._quality.to_pylist():
            conn.execute(
                "INSERT INTO data_quality (hour_ts, check_name, scope, subject, start_ts, "
                "end_ts, minutes, skip, detail, detected_ms) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    ms_to_datetime(floor_ms(q["start_ts_ms"], MS_PER_HOUR)), q["check_name"],
                    q["scope"], q["subject"], ms_to_datetime(q["start_ts_ms"]),
                    ms_to_datetime(q["end_ts_ms"]), q["minutes"], q["skip"], q["detail"],
                    q["end_ts_ms"],
                ),
            )  # fmt: skip
