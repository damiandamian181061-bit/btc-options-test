"""What a run records in each minute, and a hash of it (Phase 8).

The paper service stores each minute's records and their hash. A replay of the same days through
``replay_minutes`` (the backtest engine) must give the same hash minute by minute: that is the
Phase 8 gate's "same trades, minutes, sizes and P&L".
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import localcontext
from pathlib import Path

from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import MarketDataSource
from optlab.risk.gateway import RiskEvent
from optlab.simulator.config import BacktestConfig
from optlab.simulator.engine import PRECISION, Backtest, market_minutes
from optlab.simulator.market import MarketState
from optlab.simulator.records import (
    EquityRecord,
    FillRecord,
    GroupRecord,
    HoldingRecord,
    OrderRecord,
    PositionRecord,
    result_hash,
)
from optlab.strategy.base import Strategy, make_strategy
from optlab.strategy.v1 import V1Strategy
from optlab.volatility.signals import SignalRow, SignalStore


@dataclass(frozen=True)
class MinuteRecords:
    ts_ms: int
    flagged: bool
    orders: tuple[OrderRecord, ...]
    fills: tuple[FillRecord, ...]
    positions: tuple[PositionRecord, ...]
    equity: tuple[EquityRecord, ...]
    risk_events: tuple[RiskEvent, ...]
    groups: tuple[GroupRecord, ...]  # opened or changed in this minute
    holdings: tuple[HoldingRecord, ...]
    position_seq: int = 0  # the run-wide number of this minute's first position record

    def hash(self) -> str:
        return result_hash(
            {
                "minute": [self.ts_ms, self.flagged],
                "orders": list(self.orders),
                "fills": list(self.fills),
                "positions": list(self.positions),
                "equity": list(self.equity),
                "risk_events": list(self.risk_events),
                "groups": list(self.groups),
                "holdings": list(self.holdings),
            }
        )


class MinuteTap:
    """Steps a backtest one minute and returns what that minute added."""

    def __init__(self, backtest: Backtest) -> None:
        self.backtest = backtest
        self._groups: dict[str, GroupRecord] = {}
        self._positions = 0

    def step(self, state: MarketState) -> MinuteRecords:
        bt = self.backtest
        orders, fills, positions = len(bt.orders), len(bt.fills), len(bt.positions)
        equity, events, holdings = len(bt.equity), len(bt.events), len(bt.holdings)
        bt.step(state)
        changed = []
        for record in bt.group_records():
            if self._groups.get(record.group_id) != record:
                self._groups[record.group_id] = record
                changed.append(record)
        seq = self._positions
        self._positions += len(bt.positions) - positions
        return MinuteRecords(
            ts_ms=state.ts_ms,
            flagged=state.flagged,
            orders=tuple(bt.orders[orders:]),
            fills=tuple(bt.fills[fills:]),
            positions=tuple(bt.positions[positions:]),
            equity=tuple(bt.equity[equity:]),
            risk_events=tuple(bt.events[events:]),
            groups=tuple(changed),
            holdings=tuple(bt.holdings[holdings:]),
            position_seq=seq,
        )


def paper_strategy(config: BacktestConfig, config_dir: Path) -> Strategy:
    """The run's strategy, its rules read from ``config_dir`` (not stored in the config)."""
    params = dict(config.strategy.params)
    if config.strategy.name == "v1":
        params["config_dir"] = str(config_dir)
    return make_strategy(config.strategy.name, params, config.seed)


def replay_minutes(
    config: BacktestConfig,
    source: MarketDataSource,
    *,
    config_dir: Path = Path("configs"),
    signal_rows: Mapping[int, SignalRow] | None = None,
) -> list[MinuteRecords]:
    """A backtest of ``config``, minute by minute (the replay the paper ledger must match).

    ``signal_rows`` are precomputed signals of the same data (``precompute``), to save time."""
    strategy = paper_strategy(config, config_dir)
    if signal_rows is not None and isinstance(strategy, V1Strategy):
        quality = load_quality_config(config_dir)
        strategy.signals = SignalStore(source, quality, rows=signal_rows)
    bt = Backtest(config, source, strategy=strategy, config_dir=config_dir)
    tap = MinuteTap(bt)
    with localcontext() as context:
        context.prec = PRECISION
        return [tap.step(state) for state in market_minutes(source, config.start_ms, config.end_ms)]
