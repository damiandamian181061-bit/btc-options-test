"""The Phase 5 plan and runs end to end on a made-up market with real signals."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from optlab.domain.clock import MS_PER_DAY
from optlab.evaluation.experiments import (
    Period,
    Plan,
    RunSummary,
    build_strategy,
    load_plan,
    periods,
    run_config,
    run_period,
)
from optlab.evaluation.report import Header, render
from optlab.evaluation.split import locked_test_status
from optlab.simulator.config import BacktestConfig
from optlab.simulator.engine import Backtest, BacktestResult
from optlab.volatility.signals import SignalStore
from tests.strategy.helpers import CONFIGS, QUALITY
from tests.strategy.market import START, V1Market

FIRST = date(2026, 11, 20)
D = Decimal


def test_the_plan_names_every_benchmark_of_the_brief() -> None:
    plan = load_plan(CONFIGS)
    by_set: dict[str, list[str]] = {}
    for e in plan.experiments:
        by_set.setdefault(e.set, []).append(e.name)
    assert by_set["A"] == ["no_trade", "hold_to_expiry", "tp_stop", "vol_threshold", "random"]
    assert by_set["B"] == ["btc_hold", "long_straddle", "hedged_straddle", "iv_vs_rv", "calendar"]
    assert by_set["H3"] == ["no_vol_filter"]
    assert by_set["H4"] == ["both_sides"]
    # Only runs that tune nothing may touch the locked test; every tuning run is validation only.
    for e in plan.experiments:
        if e.set == "tuning":
            assert e.periods == ("validation",)
        if e.set in ("decisions", "costs"):
            assert "test" not in e.periods
        if e.set in ("B",):
            assert e.risk == "benchmark"
        else:
            assert e.risk == "v1"


def test_every_experiment_builds_a_strategy() -> None:
    plan = load_plan(CONFIGS)
    period = periods([FIRST + timedelta(days=i) for i in range(10)], 3)[0]
    signals = SignalStore(V1Market(end=START + 1).build(), QUALITY)
    for e in plan.experiments:
        for seed in e.seeds:
            cfg = run_config(e, seed, period)
            assert cfg.name.startswith("p5-all-")
            strategy = build_strategy(cfg, CONFIGS, signals)
            if hasattr(strategy, "signals"):
                assert strategy.signals is signals


def test_the_periods_follow_the_split() -> None:
    days = [FIRST + timedelta(days=i) for i in range(14)]
    found = periods(days, 3)
    assert [p.name for p in found] == ["all", "train", "validation", "test", "fold1", "fold2",
                                       "fold3"]  # fmt: skip
    test = next(p for p in found if p.name == "test")
    assert test.days == tuple(days[11:])
    assert test.start.date() == days[11]
    assert test.end.date() == days[-1] + timedelta(days=1)


def small_plan() -> Plan:
    plan = load_plan(CONFIGS)
    keep = {"v1", "no_trade", "random", "vol_threshold", "btc_hold", "iv_vs_rv", "calendar",
            "v1_fees_3x", "gate_rank_only"}  # fmt: skip
    chosen = [e for e in plan.experiments if e.name in keep]
    chosen = [e.model_copy(update={"seeds": (1, 2)}) if e.name == "random" else e
              for e in chosen]  # fmt: skip
    return plan.model_copy(update={"experiments": tuple(chosen)})


@pytest.fixture(scope="module")
def small_run() -> tuple[list[RunSummary], dict[str, BacktestResult], SignalStore, Period]:
    days = [FIRST + timedelta(days=i) for i in range(1, 4)]
    market = V1Market(end=START + 4 * MS_PER_DAY, step_minutes=60)
    source = market.build()
    signals = SignalStore(source, QUALITY)
    period = periods(days, 3)[0]
    results: dict[str, BacktestResult] = {}

    def keep(cfg: BacktestConfig, result: BacktestResult) -> None:
        results[cfg.name] = result

    summaries = run_period(small_plan(), period, source, signals, CONFIGS, on_result=keep)
    return summaries, results, signals, period


SmallRun = tuple[list[RunSummary], dict[str, BacktestResult], SignalStore, Period]


def test_a_period_runs_every_experiment_in_one_pass(small_run: SmallRun) -> None:
    summaries, results, signals, _ = small_run
    names = [s.config_name for s in summaries]
    assert names == [
        "p5-all-v1", "p5-all-no_trade", "p5-all-vol_threshold", "p5-all-random-s1",
        "p5-all-random-s2", "p5-all-btc_hold", "p5-all-iv_vs_rv", "p5-all-calendar",
        "p5-all-gate_rank_only", "p5-all-v1_fees_3x",
    ]  # fmt: skip
    by_name = {s.experiment: s for s in summaries if s.seed in (0, 1)}
    v1 = by_name["v1"]
    assert v1.minutes == 72
    assert v1.metrics.days == 3
    assert v1.trades.opened > 0
    assert v1.blocked["entered"] == v1.trades.opened
    assert len(v1.spreads) == v1.trades.opened
    assert sum(n for k, n in v1.choices.items() if k) >= v1.trades.opened
    assert 0 < v1.max_delta_share <= 0.2  # v1's delta limit held
    assert v1.pnl == v1.parts.total
    assert v1.max_loss_share <= 0.1
    assert next(r.scenario for r in v1.stress) == "BTC -20%"
    idle = by_name["no_trade"]
    assert (idle.pnl, idle.groups, idle.metrics.max_drawdown) == (D(0), 0, 0.0)
    hold = by_name["btc_hold"]
    assert (hold.trade_fills, hold.parts.strategy) == (1, D(0))  # a perpetual, no options
    assert hold.parts.slippage > 0
    # Run alone, v1 gives the same result as in the shared pass.
    cfg = results["p5-all-v1"].config
    strategy = build_strategy(cfg, CONFIGS, signals)
    alone = Backtest(cfg, signals.source, strategy=strategy, config_dir=CONFIGS).run()
    assert alone.result_hash == v1.result_hash


def test_the_report_says_first_that_there_is_not_enough_data(small_run: SmallRun) -> None:
    summaries, _, _, period = small_run
    status = locked_test_status(list(period.days), closed_in_test=0, closed_total=0)
    header = Header(datetime(2026, 11, 28, tzinfo=UTC), "abcdef123", False, "hash", (FIRST,), "")
    text = render(header, [period], summaries, status, {})
    assert text.index("NOT ENOUGH DATA YET") < text.index("## The split")
    assert "13 Apr 2027" not in text  # the made-up days start on 21 Nov: 150 days later
    assert "20 Apr 2027" in text
    for wanted in ("## All full days (3 days)", "### Stress tests", "## Cost sensitivity",
                   "## What v1 did", "No trade (also Set B cash)", "BTC held in the perpetual",
                   "median of 2 seeds", "No complete 30-day observation yet",
                   "v1's spreads:", "Minutes in which candidates were screened"):  # fmt: skip
        assert wanted in text, wanted
    assert "-0.00" not in text


def test_costs_scale_the_same_trades(small_run: SmallRun) -> None:
    summaries = small_run[0]
    v1 = summaries[0]
    assert v1.cost_scaled_pnl(1.0, 1.0) == float(v1.pnl)
    assert v1.cost_scaled_pnl(3.0, 1.0) == float(v1.pnl - 2 * v1.parts.fees)
    assert v1.cost_scaled_pnl(1.0, 0.5) == float(v1.pnl + v1.parts.slippage / 2)
    tripled = next(s for s in summaries if s.experiment == "v1_fees_3x")
    assert tripled.parts.fees > v1.parts.fees or tripled.trades.opened < v1.trades.opened
