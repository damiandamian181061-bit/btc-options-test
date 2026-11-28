"""Phase 5: run every experiment on every period and write research/phase5_report.md.

    uv run python research/phase5_report.py [--no-save] [--no-mlflow] [--workers 4]

Needs the recorded days synced (``optlab-data sync``). Signals are computed once per day and
cached under data/signals/. Each run is saved to the local results database
(OPTLAB_RESULTS_DATABASE_URL) and to MLflow, as every backtest is. The report holds numbers and
hashes only, no market data. Takes about half an hour for two weeks of data.
"""

import argparse
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from optlab.config import Settings
from optlab.evaluation.experiments import RunSummary, load_plan, periods, run_period
from optlab.evaluation.premium import observations
from optlab.evaluation.report import Header, render
from optlab.evaluation.split import full_days, locked_test_status
from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import ParquetSource
from optlab.simulator.config import BacktestConfig
from optlab.simulator.engine import BacktestResult
from optlab.simulator.results import RESULTS_URL_ENV, log_mlflow, save_run
from optlab.simulator.runinfo import dataset_hash, git_state, run_info
from optlab.volatility.signals import SignalStore, daily_closes, precompute

RULES_NOTE = (
    "Rules: `configs/strategies/v1.yaml`; experiments: `configs/evaluation/phase5.yaml`; "
    "FOMC dates: `configs/events/fomc.yaml`."
)


def main() -> int:
    Settings()  # refuses to start if LIVE_TRADING=true
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data-dir", type=Path, default=Path("data"))
    p.add_argument("--config-dir", type=Path, default=Path("configs"))
    p.add_argument("--out", type=Path, default=Path("research/phase5_report.md"))
    p.add_argument("--workers", type=int, default=4, help="processes computing signals")
    p.add_argument("--no-save", action="store_true", help="don't write the results tables")
    p.add_argument("--no-mlflow", action="store_true", help="don't log to MLflow")
    args = p.parse_args()
    url = os.environ.get(RESULTS_URL_ENV)
    if not args.no_save and not url:
        print(f"{RESULTS_URL_ENV} is not set (or pass --no-save)", file=sys.stderr)
        return 2
    started = time.monotonic()
    commit, dirty = git_state()
    plan = load_plan(args.config_dir)
    quality = load_quality_config(args.config_dir)
    source = ParquetSource.from_data_dir(args.data_dir, cache_days=2)
    listed = source.days()
    days = full_days(listed, first_full=plan.first_full_day)
    if not days:
        print("no full days synced (run optlab-data sync)", file=sys.stderr)
        return 2
    rows = precompute(args.data_dir, quality, workers=args.workers)
    signals = SignalStore(source, quality, rows=rows)
    print(f"{len(rows)} signal minutes ({time.monotonic() - started:.0f} s)", flush=True)

    def keep(config: BacktestConfig, result: BacktestResult) -> None:
        info = run_info(config, source)
        mlflow_id = None if args.no_mlflow else log_mlflow(result, info, None)
        if not args.no_save and url:
            save_run(url, result, info, mlflow_run_id=mlflow_id)

    found = periods(days, plan.walk_forward_folds)
    summaries: list[RunSummary] = []
    for period in found:
        t0 = time.monotonic()
        part = run_period(plan, period, source, signals, args.config_dir, on_result=keep)
        summaries += part
        print(f"{period.name}: {len(period.days)} days, {len(part)} runs "
              f"({time.monotonic() - t0:.0f} s)", flush=True)  # fmt: skip

    def closed_in(name: str) -> int:
        return sum(s.trades.closed for s in summaries if s.period == name and s.experiment == "v1")

    status = locked_test_status(
        days, closed_in_test=closed_in("test"), closed_total=closed_in("all")
    )
    closes = daily_closes(source, max(rows), days=len(listed) + 31)
    premiums = {h: observations(signals, closes, horizon=h, first=days[0]) for h in (7, 30)}
    header = Header(
        run_at=datetime.now(UTC),
        commit=commit,
        dirty=dirty,
        dataset_hash=dataset_hash(source.dataset_versions(listed[0], listed[-1])),
        warm_up_days=tuple(d for d in listed if d < days[0]),
        rules_note=RULES_NOTE,
    )
    text = render(header, found, summaries, status, premiums)
    args.out.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({time.monotonic() - started:.0f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
