"""A made-up v1 market that makes the paper service trade: entries, exits and a flagged minute.

Hourly snapshots from tests/strategy/market.py. Implied vol 60% against 45% realised lets v1
sell bull puts from the second day; from ``CALM`` implied vol drops to 30%, so open spreads take
profit and no new one is sent. The snapshot at ``PARTIAL`` lacks one expiry, so the data checks
flag it (``skips`` holds what the hourly checks would write).
"""

from datetime import datetime
from typing import Any

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, MS_PER_MINUTE, ms_to_datetime
from optlab.simulator.config import BacktestConfig, StrategyConfig
from tests.backtest.market import MemorySource
from tests.conftest import REPO_ROOT
from tests.strategy.market import EXPIRIES, LABELS, START, V1Market

CONFIGS = REPO_ROOT / "configs"
H = MS_PER_HOUR
RUN_START = START + MS_PER_DAY
CALM = RUN_START + 30 * H
PARTIAL = RUN_START + 5 * H
END = RUN_START + 2 * MS_PER_DAY
FAR = START + 400 * MS_PER_DAY


def market(**updates: Any) -> V1Market:
    def drop_one_expiry(table: str, row: dict[str, Any]) -> dict[str, Any] | None:
        gone = (
            table == "option_quotes"
            and row["ts_ms"] == PARTIAL
            and f"-{LABELS[EXPIRIES[2]]}-" in row["instrument_name"]
        )
        return None if gone else row

    base: dict[str, Any] = {
        "end": END,
        "step_minutes": 60,
        "iv": lambda ts, expiry: 0.60 if ts < CALM else 0.30,
        "edit": drop_one_expiry,
        "skips": [(PARTIAL, PARTIAL + MS_PER_MINUTE)],
    }
    base.update(updates)
    return V1Market(**base)


def source() -> MemorySource:
    return market().build()


def config(end_ms: int = FAR, **kw: Any) -> BacktestConfig:
    base: dict[str, Any] = {
        "name": "paper-v1",
        "start": _utc(RUN_START),
        "end": _utc(end_ms),
        "strategy": StrategyConfig(name="v1"),
    }
    base.update(kw)
    return BacktestConfig(**base)


def _utc(ms: int) -> datetime:
    return ms_to_datetime(ms)


def times(src: MemorySource) -> list[int]:
    return src.snapshot_times(RUN_START, END - 1)
