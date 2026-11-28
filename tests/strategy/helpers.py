"""Shared pieces for the strategy tests: market states, rules, and signals set by hand."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from optlab.domain.clock import MS_PER_MINUTE
from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import MarketDataView
from optlab.risk.limits import load_risk_config
from optlab.simulator.fees import load_fees
from optlab.simulator.market import InstrumentCache, MarketState, load_market_state
from optlab.strategy.rules import V1Rules, load_v1_rules
from optlab.volatility.signals import SignalRow
from tests.backtest.market import MemorySource
from tests.conftest import REPO_ROOT

CONFIGS = REPO_ROOT / "configs"
FEES = load_fees(CONFIGS)
QUALITY = load_quality_config(CONFIGS)
RISK = load_risk_config(CONFIGS, "v1")


def rules(**updates: Any) -> V1Rules:
    return load_v1_rules(CONFIGS).model_copy(update=updates)


def state_at(source: MemorySource, ts_ms: int) -> MarketState:
    return load_market_state(MarketDataView(source, ts_ms), InstrumentCache())


def row(ts_ms: int, **updates: Any) -> SignalRow:
    """A calm day in an uptrend with implied vol 15 points over realised."""
    base = SignalRow(
        ts_ms=ts_ms,
        index=62_010.0,
        atm_iv_30d=0.60,
        atm_iv_7d=0.60,
        rv_30d=0.45,
        rv_30d_delivery=0,
        rv_7d=0.45,
        average=61_000.0,
        flags=(),
    )
    return replace(base, **updates)


@dataclass
class StubSignals:
    """Signal rows set by a function of time, at the given minutes."""

    times: Sequence[int]
    make: Callable[[int], SignalRow]

    def minutes(self, start_ms: int, end_ms: int) -> list[int]:
        return [t for t in self.times if start_ms <= t <= end_ms]

    def at(self, ts_ms: int) -> SignalRow:
        return self.make(ts_ms)


def every(start: int, end: int, step_minutes: int) -> list[int]:
    return list(range(start, end, step_minutes * MS_PER_MINUTE))
