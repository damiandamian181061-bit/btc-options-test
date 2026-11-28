"""The Phase 5 experiments (``configs/evaluation/phase5.yaml``): v1, its variants and the
benchmarks, each period run in one pass over the data, then every run analysed.

``run_period`` is the unit of work; its summaries are what the report is built from.
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from optlab.evaluation.attribution import (
    GreekAttribution,
    StrategyAttribution,
    greek_attribution,
    strategy_attribution,
)
from optlab.evaluation.metrics import RiskMetrics, daily_equity, risk_metrics
from optlab.evaluation.split import split_days, walk_forward
from optlab.evaluation.stress import StressResult, stress_test
from optlab.evaluation.trades import Trade, thesis_hit_rate, trades
from optlab.market_data.view import MarketDataSource
from optlab.simulator.config import BacktestConfig, StrategyConfig
from optlab.simulator.engine import Backtest, BacktestResult, run_many
from optlab.simulator.market import InstrumentCache, InstrumentInfo
from optlab.strategy.base import Strategy, make_strategy
from optlab.strategy.benchmarks import Calendar, Straddle
from optlab.strategy.filters import Signals
from optlab.strategy.v1 import V1Strategy

CONFIG_FILE = Path("evaluation") / "phase5.yaml"
PeriodKind = Literal["all", "train", "validation", "test", "folds"]
COST_MULTIPLES = (0.5, 1.0, 1.5, 2.0, 3.0)


class Experiment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    set: str
    label: str
    strategy: str
    variant: dict[str, Any] = {}
    rules: dict[str, Any] = {}
    params: dict[str, Any] = {}
    risk: str = "v1"
    fee_multiplier: Decimal = Decimal(1)
    seeds: tuple[int, ...] = (0,)
    periods: tuple[PeriodKind, ...]


class Plan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    first_full_day: date
    walk_forward_folds: int
    experiments: tuple[Experiment, ...]


def load_plan(config_dir: Path = Path("configs")) -> Plan:
    data = yaml.safe_load((config_dir / CONFIG_FILE).read_text(encoding="utf-8"))
    plan = Plan.model_validate(data)
    names = [e.name for e in plan.experiments]
    if len(set(names)) != len(names):
        raise ValueError("experiment names must be unique")
    return plan


# ------------------------------------------------------------------------------------ periods


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


@dataclass(frozen=True)
class Period:
    name: str  # all, train, validation, test or fold1...
    kind: PeriodKind
    days: tuple[date, ...]

    @property
    def start(self) -> datetime:
        return _midnight(self.days[0])

    @property
    def end(self) -> datetime:
        return _midnight(self.days[-1]) + timedelta(days=1)


def periods(days: Sequence[date], folds: int) -> list[Period]:
    """Each part of the split that has days, and the walk-forward validation blocks."""
    train, validation, test = split_days(days)
    out = [Period("all", "all", tuple(days))]
    parts: tuple[tuple[PeriodKind, list[date]], ...] = (
        ("train", train),
        ("validation", validation),
        ("test", test),
    )
    out += [Period(kind, kind, tuple(part)) for kind, part in parts if part]
    out += [
        Period(f"fold{i}", "folds", tuple(f.validate))
        for i, f in enumerate(walk_forward(days, folds=folds), start=1)
    ]
    return out


# ------------------------------------------------------------------------------------ runs


def run_config(experiment: Experiment, seed: int, period: Period) -> BacktestConfig:
    """The run's saved configuration: everything that decides its result."""
    params: dict[str, Any] = dict(experiment.params)
    if experiment.strategy == "v1":
        params |= {"variant": experiment.variant, "rules": experiment.rules}
    params["fee_multiplier"] = str(experiment.fee_multiplier)
    suffix = f"-s{seed}" if len(experiment.seeds) > 1 else ""
    return BacktestConfig(
        name=f"p5-{period.name}-{experiment.name}{suffix}",
        description=experiment.label,
        start=period.start,
        end=period.end,
        strategy=StrategyConfig(name=experiment.strategy, params=params),
        risk=experiment.risk,
        fee_multiplier=experiment.fee_multiplier,
        seed=seed,
    )


def build_strategy(config: BacktestConfig, config_dir: Path, signals: Signals) -> Strategy:
    params = {**config.strategy.params, "config_dir": str(config_dir)}
    strategy = make_strategy(config.strategy.name, params, config.seed)
    if isinstance(strategy, (V1Strategy, Straddle, Calendar)):
        strategy.signals = signals
    return strategy


def instruments_between(source: MarketDataSource, period: Period) -> dict[str, InstrumentInfo]:
    """Every instrument listed during the period (expired ones drop out of later listings)."""
    out: dict[str, InstrumentInfo] = {}
    cache = InstrumentCache()
    for day in period.days:
        at = int((_midnight(day) + timedelta(days=1)).timestamp() * 1000) - 1
        out.update(cache.get(source.instruments(at)))
    return out


@dataclass(frozen=True)
class TradeStats:
    opened: int
    closed: int
    winners: int
    thesis_met: int
    thesis_judged: int
    closed_pnl: Decimal
    best: Decimal | None
    worst: Decimal | None
    exits: dict[str, int]


def trade_stats(found: Sequence[Trade]) -> TradeStats:
    closed = [t for t in found if t.pnl is not None]
    pnls = [t.pnl for t in closed if t.pnl is not None]
    met, judged = thesis_hit_rate(found)
    return TradeStats(
        opened=len(found),
        closed=len(closed),
        winners=sum(p > 0 for p in pnls),
        thesis_met=met,
        thesis_judged=judged,
        closed_pnl=sum(pnls, Decimal(0)),
        best=max(pnls, default=None),
        worst=min(pnls, default=None),
        exits=dict(Counter(t.exit_reason or "still open" for t in found)),
    )


@dataclass(frozen=True)
class RunSummary:
    experiment: str
    set: str
    label: str
    period: str
    seed: int
    config_name: str
    result_hash: str
    days: tuple[date, ...]
    minutes: int
    capital: Decimal
    final_equity: Decimal
    metrics: RiskMetrics  # on daily equity (docs/formulas.md)
    worst_drawdown_minute: float  # peak to trough on every minute's equity
    groups: int
    trade_fills: int
    trades: TradeStats  # v1 spreads
    parts: StrategyAttribution
    greeks: GreekAttribution
    stress: list[StressResult]
    max_loss_share: float  # largest sum of open maximum losses, as a share of equity
    max_delta_share: float
    max_margin_share: float
    rejected_tickets: int
    risk_events: dict[str, int]
    blocked: dict[str, int] = field(default_factory=dict)  # why v1 opened nothing, by minute
    failures: dict[str, int] = field(default_factory=dict)  # v1 candidate failures
    choices: dict[int, int] = field(default_factory=dict)  # screened minutes by passing spreads
    spreads: list[Trade] = field(default_factory=list)  # v1 trade by trade

    @property
    def pnl(self) -> Decimal:
        return self.final_equity - self.capital

    def cost_scaled_pnl(self, fees: float, slippage: float) -> float:
        """The same trades with fees and the cost of crossing the spread multiplied."""
        return float(
            self.pnl
            - (Decimal(str(fees)) - 1) * self.parts.fees
            - (Decimal(str(slippage)) - 1) * self.parts.slippage
        )


def summarise(
    experiment: Experiment,
    period: Period,
    result: BacktestResult,
    instruments: dict[str, InstrumentInfo],
    strategy: Strategy,
    signals: Signals,
) -> RunSummary:
    cfg = result.config
    rows = result.equity
    final = result.final
    daily = daily_equity(rows, cfg.start_ms, cfg.end_ms, result.capital)
    peak = float(result.capital)
    drawdown = loss = delta_share = margin = 0.0
    for r in rows:
        equity = float(r.equity)
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        if r.max_loss is not None:
            loss = max(loss, float(r.max_loss) / equity)
        margin = max(margin, float(r.initial_margin) / equity)
        if r.delta != 0:  # delta x the minute's index, as the delta limit measures it
            index = signals.at(r.ts_ms).index
            if index is not None:
                delta_share = max(delta_share, abs(float(r.delta)) * index / equity)
    found = trades(result, instruments)
    blocked: dict[str, int] = {}
    failures: dict[str, int] = {}
    choices: dict[int, int] = {}
    if isinstance(strategy, V1Strategy):
        blocked = dict(strategy.blocked)
        failures = dict(strategy.failures)
        choices = dict(strategy.choices)
    return RunSummary(
        experiment=experiment.name,
        set=experiment.set,
        label=experiment.label,
        period=period.name,
        seed=cfg.seed,
        config_name=cfg.name,
        result_hash=result.result_hash,
        days=period.days,
        minutes=result.minutes,
        capital=result.capital,
        final_equity=result.capital if final is None else final.equity,
        metrics=risk_metrics(daily),
        worst_drawdown_minute=drawdown,
        groups=len(result.groups),
        trade_fills=sum(1 for f in result.fills if f.kind == "trade"),
        trades=trade_stats(found),
        parts=strategy_attribution(result),
        greeks=greek_attribution(result, instruments),
        stress=stress_test(result, instruments),
        max_loss_share=loss,
        max_delta_share=delta_share,
        max_margin_share=margin,
        rejected_tickets=len({o.ticket_id for o in result.orders if o.status == "rejected"}),
        risk_events=dict(Counter(e.rule for e in result.risk_events)),
        blocked=blocked,
        failures=failures,
        choices=choices,
        spreads=found,
    )


OnResult = Callable[[BacktestConfig, BacktestResult], None]


def run_period(
    plan: Plan,
    period: Period,
    source: MarketDataSource,
    signals: Signals,
    config_dir: Path = Path("configs"),
    *,
    on_result: OnResult | None = None,
    only: Mapping[str, Any] | None = None,
) -> list[RunSummary]:
    """Every experiment of the plan that runs on this period, in one pass over the data."""
    jobs: list[tuple[Experiment, Backtest, Strategy]] = []
    for experiment in plan.experiments:
        if period.kind not in experiment.periods:
            continue
        if only is not None and experiment.name not in only:
            continue
        for seed in experiment.seeds:
            cfg = run_config(experiment, seed, period)
            strategy = build_strategy(cfg, config_dir, signals)
            bt = Backtest(cfg, source, strategy=strategy, config_dir=config_dir)
            jobs.append((experiment, bt, strategy))
    results = run_many([bt for _, bt, _ in jobs])
    instruments = instruments_between(source, period)
    out = []
    for (experiment, _, strategy), result in zip(jobs, results, strict=True):
        if on_result is not None:
            on_result(result.config, result)
        out.append(summarise(experiment, period, result, instruments, strategy, signals))
    return out
