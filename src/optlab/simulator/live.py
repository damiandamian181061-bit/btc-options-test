"""The paper ledger (Phase 8): v1 run forward on the live recording, through the backtest's code.

Damian's option 1 (28 Nov 2026): v1 decides on the recorder's production snapshots and the
ledger books every fill at that minute's production bid/ask. So the live engine is a backtest
fed one recorded minute at a time:

- a minute is read once the recorder has written all of it (``next_ready``);
- it is flagged with the data checks computed at the minute (``optlab.market_data.flags``),
  the same findings the hourly checks write later and a replay reads;
- the signals it decided on are kept, so a restart replays the run without recomputing them.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import localcontext
from itertools import islice
from pathlib import Path

from optlab.domain.clock import MS_PER_HOUR
from optlab.market_data.flags import global_flags
from optlab.market_data.quality import QualityConfig
from optlab.market_data.view import MarketDataSource, MarketDataView
from optlab.simulator.config import BacktestConfig, Control
from optlab.simulator.engine import PRECISION, Backtest
from optlab.simulator.market import InstrumentCache, MarketState, load_market_state
from optlab.simulator.minutes import MinuteRecords, MinuteTap, paper_strategy
from optlab.strategy.v1 import V1Strategy
from optlab.volatility.signals import SignalRow, SignalStore

SETTLE_MS = 5_000  # a minute is read once this old: the recorder writes it in a second or two
COMPLETE_MS = 120_000  # ... and once its underlying rows are there, or it is this old
# The shock filter reads the last 24 hours, each against the minute 24 hours before it (or up
# to an hour older).
WARM_UP_MS = 49 * MS_PER_HOUR


@dataclass(frozen=True)
class Processed:
    records: MinuteRecords
    state: MarketState
    flags: tuple[str, ...]  # the global data-quality flags at the minute


def next_ready(source: MarketDataSource, after_ms: int, now_ms: int) -> list[int]:
    """The recorded minutes after ``after_ms`` that are ready to process, in order."""
    out: list[int] = []
    for t in source.snapshot_times(after_ms + 1, now_ms - SETTLE_MS):
        # Option rows are written first, underlying rows just after, in their own transaction.
        if now_ms - t < COMPLETE_MS and source.underlying_ticks(t, t).num_rows == 0:
            break
        out.append(t)
    return out


def warm_up(
    source: MarketDataSource, quality: QualityConfig, start_ms: int
) -> dict[int, SignalRow]:
    """Signals for the minutes before ``start_ms`` that the first decisions read."""
    store = SignalStore(source, quality)
    for t in store.minutes(start_ms - WARM_UP_MS, start_ms - 1):
        store.at(t)
    return dict(store.rows)


class LiveEngine:
    """One paper run in memory. ``process`` minutes in order; ``trim`` after saving."""

    def __init__(
        self,
        source: MarketDataSource,
        config: BacktestConfig,
        quality: QualityConfig,
        *,
        config_dir: Path = Path("configs"),
        signal_rows: Mapping[int, SignalRow] | None = None,
    ) -> None:
        self.source = source
        self.quality = quality
        self.signals = SignalStore(source, quality, rows=signal_rows)
        strategy = paper_strategy(config, config_dir)
        if isinstance(strategy, V1Strategy):
            strategy.signals = self.signals
        self.backtest = Backtest(config, source, strategy=strategy, config_dir=config_dir)
        self._tap = MinuteTap(self.backtest)
        self._cache = InstrumentCache()
        self._saved_signals = len(self.signals.rows)

    def add_control(self, control: Control) -> None:
        self.backtest.add_control(control)

    def process(self, ts_ms: int) -> Processed:
        view = MarketDataView(self.source, ts_ms)
        flags = global_flags(view, self.quality)
        with localcontext() as context:
            context.prec = PRECISION
            state = load_market_state(view, self._cache, flagged=bool(flags))
            records = self._tap.step(state)
        return Processed(records, state, flags)

    def new_signal_rows(self) -> list[SignalRow]:
        """Signals computed since the last call (rows given at the start are not repeated)."""
        new = list(islice(self.signals.rows.values(), self._saved_signals, None))
        self._saved_signals += len(new)
        return sorted(new, key=lambda r: r.ts_ms)

    def trim(self) -> None:
        """Drop records already saved, so memory doesn't grow with the run. The books, open
        groups and the strategy's state are kept, and the last equity row."""
        bt = self.backtest
        bt.orders.clear()
        bt.fills.clear()
        bt.positions.clear()
        bt.events.clear()
        bt.holdings.clear()
        del bt.equity[:-1]
