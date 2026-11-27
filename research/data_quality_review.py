"""Phase 5: re-check the data-quality thresholds (configs/data_quality.yaml) on every recorded day.

The thresholds were proposed on 14 Nov 2026 from the first 30 hours and confirmed by Damian on
15 Nov, "to be re-checked on a few weeks of data". This measures, from the exported days synced
from R2, how each checked quantity is spread and how often each threshold fires, and writes
``research/data_quality_review.md`` (summary numbers only, no raw data).

    uv run python research/data_quality_review.py [--data data]

Definitions follow ``optlab.market_data.quality``: a quote's age is the snapshot minute minus
Deribit's ticker time (``exchange_ts_ms``); IV jumps compare an option's mark IV with the
previous minute's (both present, at least ``iv_jump_min_days`` to expiry); "listed" options at a
minute are first seen by then, not expired and not delisted. One-minute IV jumps across midnight
UTC are not measured (one minute in 1,440).
"""

# ruff: noqa: E501  (the report's Markdown table lines are long by nature)

import argparse
import glob
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

MS_MIN = 60_000
MS_DAY = 86_400_000
REPORT = Path(__file__).with_name("data_quality_review.md")
QUOTE_COLS = ["ts", "instrument_name", "currency", "mark_iv", "delta", "exchange_ts_ms"]


def ms(col: pd.Series) -> np.ndarray:
    return col.astype("datetime64[ms, UTC]").astype("int64").to_numpy()


def read_table(root: Path, table: str, day: str, columns: list[str] | None = None) -> pd.DataFrame:
    files = sorted(
        glob.glob(str(root / table / f"date={day}" / "**" / "*.parquet"), recursive=True)
    )
    if not files:
        return pd.DataFrame(columns=columns or [])
    return pd.concat([pq.read_table(f, columns=columns).to_pandas() for f in files],
                     ignore_index=True)  # fmt: skip


def q(values: np.ndarray, ps: tuple[float, ...]) -> list[float]:
    return [float(np.quantile(values, p)) for p in ps] if len(values) else [float("nan")] * len(ps)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--config", type=Path, default=Path("configs/data_quality.yaml"))
    p.add_argument("--out", type=Path, default=REPORT)
    args = p.parse_args()
    t0 = time.monotonic()
    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    root: Path = args.data / "exports" / "v1"
    days = sorted(
        Path(d).name.removeprefix("date=")
        for d in glob.glob(str(root / "option_quotes" / "date=*"))
    )

    # Instruments: one row per name with the earliest first-seen and the latest delisting.
    inst = pd.concat([read_table(root, "instruments", d) for d in days], ignore_index=True)
    inst = inst[inst["kind"] == "option"]
    inst = inst.groupby("instrument_name", as_index=False).agg(
        first_seen_ms=("first_seen_ms", "min"), expiry_ms=("expiry_ms", "max"),
        delisted_ms=("delisted_ms", "max"), book=("book", "first"))  # fmt: skip
    first = inst["first_seen_ms"].to_numpy()
    expiry = inst["expiry_ms"].to_numpy()
    delisted = inst["delisted_ms"].fillna(np.iinfo(np.int64).max).to_numpy()
    expiry_of = dict(zip(inst["instrument_name"], inst["expiry_ms"], strict=True))

    ratios: list[np.ndarray] = []
    ages_all: list[np.ndarray] = []
    ages_v1: list[np.ndarray] = []
    iv_all: list[np.ndarray] = []
    jumps: list[np.ndarray] = []
    jump_names: Counter[str] = Counter()
    rows_total = 0
    for day in days:
        df = read_table(root, "option_quotes", day, QUOTE_COLS)
        if df.empty:
            continue
        rows_total += len(df)
        ts = ms(df["ts"])
        df["ts_ms"] = ts
        # partial snapshots: rows at the minute against options listed then
        minutes, counts = np.unique(ts, return_counts=True)
        listed = np.array(
            [int(((first <= m) & (expiry >= m) & (delisted > m)).sum()) for m in minutes]
        )
        ok = listed > 0
        ratios.append(counts[ok] / listed[ok])
        # quote age
        age = (ts - df["exchange_ts_ms"].to_numpy()) / 1000.0
        ages_all.append(age)
        exp = df["instrument_name"].map(expiry_of).to_numpy(dtype="float64")
        dte = (exp - ts) / MS_DAY
        absd = df["delta"].abs().to_numpy()
        v1 = (
            (df["currency"].to_numpy() == "USDC")
            & (dte >= 7)
            & (dte <= 30)
            & (absd >= 0.03)
            & (absd <= 0.35)
        )
        ages_v1.append(age[v1])
        # mark IV and one-minute jumps
        iv = df["mark_iv"].to_numpy(dtype="float64")
        iv_all.append(iv[~np.isnan(iv)])
        df = df.assign(dte=dte).sort_values(["instrument_name", "ts_ms"])
        same = df["instrument_name"].eq(df["instrument_name"].shift())
        step = df["ts_ms"].diff().eq(MS_MIN)
        d_iv = (df["mark_iv"] - df["mark_iv"].shift()).abs()
        mask = same & step & d_iv.notna() & (df["dte"] >= cfg["iv_jump_min_days"])
        jumps.append(d_iv[mask].to_numpy())
        big = df.loc[mask & (d_iv > cfg["iv_jump"]), "instrument_name"]
        jump_names.update(big.tolist())

    # index ticks
    idx_age: dict[str, list[float]] = {n: [] for n in cfg["indexes"]}
    idx_flat: dict[str, Counter[int]] = {n: Counter() for n in cfg["indexes"]}
    idx_missing: dict[str, int] = {n: 0 for n in cfg["indexes"]}
    for day in days:
        u = read_table(
            root,
            "underlying_ticks",
            day,
            ["ts", "instrument_name", "kind", "index_price", "exchange_ts_ms"],
        )
        u = u[u["kind"] == "index"]
        q_minutes = set()
        oq = read_table(root, "option_quotes", day, ["ts"])
        if not oq.empty:
            q_minutes = set(np.unique(ms(oq["ts"])).tolist())
        for name in cfg["indexes"]:
            s = u[u["instrument_name"] == name].copy()
            s["ts_ms"] = ms(s["ts"])
            s = s.sort_values("ts_ms")
            idx_age[name].extend(((s["ts_ms"] - s["exchange_ts_ms"]) / 1000.0).tolist())
            idx_missing[name] += len(q_minutes - set(s["ts_ms"].tolist()))
            streak, last_p, last_t = 0, None, None
            for t, price in zip(s["ts_ms"], s["index_price"], strict=True):
                streak = streak + 1 if (price == last_p and last_t == t - MS_MIN) else 1
                last_p, last_t = price, t
                idx_flat[name][streak] += 1

    # findings recorded by the hourly checks
    dq = pd.concat([read_table(root, "data_quality", d) for d in days], ignore_index=True)
    findings = (dq.groupby("check_name").agg(findings=("id", "count"), minutes=("minutes", "sum"),
                skip_minutes=("minutes", lambda m: int(m[dq.loc[m.index, "skip"]].sum())))
                .reset_index())  # fmt: skip

    r = np.concatenate(ratios)
    a_all = np.concatenate(ages_all)
    a_v1 = np.concatenate(ages_v1)
    ivs = np.concatenate(iv_all)
    j = np.concatenate(jumps)
    out = [
        "# Data-quality thresholds: re-check on every recorded day (Phase 5)",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `research/data_quality_review.py` in "
        f"{time.monotonic() - t0:.0f} s. Days: {days[0]} to {days[-1]} ({len(days)} exported UTC days, "
        f"{len(r):,} snapshot minutes, {rows_total:,} option rows). Thresholds from "
        "`configs/data_quality.yaml` (confirmed 15 Nov 2026 on the first 30 hours).",
        "",
        "## What the hourly checks recorded",
        "",
        "| Check | Findings | Minutes | Of which skip minutes |",
        "| --- | --- | --- | --- |",
        *[
            f"| {row.check_name} | {row.findings:,} | {int(row.minutes):,} | {row.skip_minutes:,} |"
            for row in findings.itertuples()
        ],
        "",
        f"## partial_snapshot (skip below {cfg['partial_snapshot_fraction']:.0%} of listed options)",
        "",
        "| Share of listed options with a row | Value |",
        "| --- | --- |",
        f"| minimum | {r.min():.1%} |",
        *[
            f"| {lab} | {v:.2%} |"
            for lab, v in zip(
                ("0.1th percentile", "1st percentile", "median"),
                q(r, (0.001, 0.01, 0.5)),
                strict=True,
            )
        ],
        *[
            f"| minutes under {th:.0%} | {int((r < th).sum()):,} |"
            for th in (0.99, 0.98, 0.95, 0.90)
        ],
        "",
        f"## stale_quote (flag: Deribit's ticker older than {cfg['stale_quote_s']} s; v1 liquidity rule: under 2 minutes)",
        "",
        "| Quote age (s) | All options | v1-relevant legs (BTC_USDC, 7-30 days, abs delta 0.03-0.35) |",
        "| --- | --- | --- |",
        f"| rows | {len(a_all):,} | {len(a_v1):,} |",
        *[
            f"| {lab} | {x:.1f} | {y:.1f} |"
            for lab, x, y in zip(
                ("median", "90th percentile", "99th percentile", "99.9th percentile"),
                q(a_all, (0.5, 0.9, 0.99, 0.999)),
                q(a_v1, (0.5, 0.9, 0.99, 0.999)),
                strict=True,
            )
        ],
        *[
            f"| share over {s} s | {(a_all > s).mean():.3%} | {(a_v1 > s).mean():.3%} |"
            for s in (60, 120, 300)
        ],
        "",
        f"## iv_outlier (mark IV outside [{cfg['iv_min']}, {cfg['iv_max']}], or a one-minute move over {cfg['iv_jump']} with at least {cfg['iv_jump_min_days']} days to expiry)",
        "",
        "| Mark IV (decimal) | Value |",
        "| --- | --- |",
        *[
            f"| {lab} | {v:.3f} |"
            for lab, v in zip(
                ("minimum", "0.1th percentile", "median", "99.9th percentile", "maximum"),
                [ivs.min(), *q(ivs, (0.001, 0.5, 0.999)), ivs.max()],
                strict=True,
            )
        ],
        f"| rows outside [{cfg['iv_min']}, {cfg['iv_max']}] | {int(((ivs < cfg['iv_min']) | (ivs > cfg['iv_max'])).sum()):,} |",
        "",
        "| One-minute change in mark IV (abs) | Value |",
        "| --- | --- |",
        f"| pairs measured | {len(j):,} |",
        *[
            f"| {lab} | {v:.4f} |"
            for lab, v in zip(
                ("median", "99th percentile", "99.99th percentile", "maximum"),
                [*q(j, (0.5, 0.99, 0.9999)), j.max()],
                strict=True,
            )
        ],
        *[f"| moves over {th} | {int((j > th).sum()):,} |" for th in (0.02, 0.05, 0.10)],
        f"| options with a move over {cfg['iv_jump']} | {len(jump_names):,} (most: "
        + ", ".join(f"`{n}` {c}" for n, c in jump_names.most_common(3))
        + ") |",
        "",
        f"## stale_index (skip: missing, older than {cfg['index_stale_s']} s, or unchanged for {cfg['index_flat_minutes']} minutes)",
        "",
        "| Index | Ticks | Median age (s) | 99.9th pct age (s) | Max age (s) | Minutes missing | Longest unchanged run (minutes) | Minutes in runs of 5+ |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name in cfg["indexes"]:
        ag = np.array(idx_age[name])
        flat = idx_flat[name]
        longest = max(flat) if flat else 0
        in5 = sum(c for k, c in flat.items() if k >= cfg["index_flat_minutes"])
        med, p999 = q(ag, (0.5, 0.999))
        out.append(
            f"| {name} | {len(ag):,} | {med:.1f} | {p999:.1f} | {ag.max():.1f} | {idx_missing[name]:,} | {longest} | {in5:,} |"
        )
    out.append("")
    args.out.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
