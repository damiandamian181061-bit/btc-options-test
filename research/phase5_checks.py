"""Phase 5 checks on real recorded days: every strategy is repeatable and never looks ahead.

    uv run python research/phase5_checks.py [--out research/phase5_checks.md]

1. Determinism: every Phase 5 experiment over 19-21 Nov, run twice: equal result hashes.
2. Leakage: a copy of the data where every quote, index and delivery price after 20 Nov 21:00
   UTC is changed (prices x 1.05, every 8th minute dropped); the signals are computed again from
   that copy. Every signal, order, fill, position, equity minute, holding and risk event up to
   the cut must be identical, and the results must differ after it.
"""

import argparse
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from optlab.evaluation.experiments import Period, build_strategy, load_plan, run_config
from optlab.market_data.quality import load_quality_config
from optlab.market_data.view import ParquetSource
from optlab.simulator.engine import Backtest, BacktestResult, run_many
from optlab.simulator.runinfo import dataset_hash, git_state
from optlab.volatility.signals import SignalRow, SignalStore, precompute

sys.path.insert(0, str(Path(__file__).parent))
from phase4_gate import scrambled_copy, upto

DAYS = tuple(date(2026, 11, 19) + timedelta(days=i) for i in range(3))
CUT = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)


def run_all(data: Path, workers: int) -> tuple[list[BacktestResult], dict[int, SignalRow]]:
    quality = load_quality_config()
    source = ParquetSource.from_data_dir(data, cache_days=2)
    wanted = [d for d in source.days() if d <= DAYS[-1]]
    rows = precompute(data, quality, days=wanted, workers=workers)
    signals = SignalStore(source, quality, rows=rows)
    period = Period("check", "all", DAYS)
    runs = []
    for experiment in load_plan().experiments:
        if "all" not in experiment.periods:
            continue
        for seed in experiment.seeds:
            cfg = run_config(experiment, seed, period)
            strategy = build_strategy(cfg, Path("configs"), signals)
            runs.append(Backtest(cfg, source, strategy=strategy))
    return run_many(runs), rows


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data-dir", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("research/phase5_checks.md"))
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    commit, dirty = git_state()
    cut_ms = int(CUT.timestamp() * 1000)
    first, rows = run_all(args.data_dir, args.workers)
    second, _ = run_all(args.data_dir, args.workers)
    same = [a.result_hash == b.result_hash for a, b in zip(first, second, strict=True)]
    with tempfile.TemporaryDirectory() as tmp:
        scrambled_copy(args.data_dir, Path(tmp), CUT)
        other, other_rows = run_all(Path(tmp), args.workers)
    early = {t: r for t, r in rows.items() if t <= cut_ms}
    signals_same = early == {t: r for t, r in other_rows.items() if t <= cut_ms}
    signals_changed = any(other_rows.get(t) != r for t, r in rows.items() if t > cut_ms)
    table: list[str] = []
    leaks = 0
    records: dict[str, int] = {}
    for a, c in zip(first, other, strict=True):
        before: dict[str, list[Any]] = upto(a, cut_ms)
        equal = before == upto(c, cut_ms)
        leaks += not equal
        for name, found in before.items():
            records[name] = records.get(name, 0) + len(found)
        table.append(
            f"| `{a.config.name}` | `{a.result_hash[:16]}` | "
            f"{'yes' if equal else '**NO**'} | "
            f"{'yes' if a.result_hash != c.result_hash else 'no'} | {len(before['fills'])} |"
        )
    traded_changed = sum(a.result_hash != c.result_hash for a, c in zip(first, other, strict=True))
    ok = all(same) and signals_same and signals_changed and not leaks and traded_changed > 0
    source = ParquetSource.from_data_dir(args.data_dir)
    versions = source.dataset_versions(source.days()[0], DAYS[-1])
    report = [
        "# Phase 5 checks: determinism and leakage on real data",
        "",
        f"Run {datetime.now(UTC):%d %b %Y %H:%M} UTC at commit `{commit[:7]}`"
        + (" (with uncommitted changes)" if dirty else "")
        + f". Days {DAYS[0]} to {DAYS[-1]}, dataset hash up to {DAYS[-1]} "
        f"`{dataset_hash(versions)}`; {len(first)} runs ({first[0].minutes} minutes each).",
        "",
        f"1. **Determinism:** {sum(same)} of {len(same)} runs gave the same result hash twice: "
        f"**{'PASS' if all(same) else 'FAIL'}**.",
        f"2. **Leakage** (data after {CUT:%d %b %H:%M} UTC changed): {len(early):,} signal "
        f"minutes up to the cut **{'identical' if signals_same else 'DIFFERENT'}**, later ones "
        f"{'changed' if signals_changed else 'UNCHANGED'}; {len(first) - leaks} of {len(first)} "
        f"runs identical up to the cut ("
        + ", ".join(f"{n:,} {name}" for name, n in records.items())
        + f"); {traded_changed} runs differ afterwards: "
        f"**{'PASS' if signals_same and signals_changed and not leaks else 'FAIL'}**.",
        "",
        "| Run | Result hash | Identical up to the cut | Differs after | Fills before the cut |",
        "| --- | --- | --- | --- | --- |",
        *table,
        "",
        f"Overall: **{'PASS' if ok else 'FAIL'}**",
    ]
    args.out.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
