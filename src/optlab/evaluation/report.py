"""The Phase 5 report (research/phase5_report.md) from the runs' summaries.

Numbers only; the reading of them is written by hand in docs/results.md. Every table says how
many days stand behind it, and while the locked test is too short the report says so first.
"""

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from optlab.domain.clock import ms_to_datetime
from optlab.evaluation.experiments import COST_MULTIPLES, Period, RunSummary
from optlab.evaluation.premium import Observation
from optlab.evaluation.split import MIN_DAYS, MIN_TEST_TRADES, LockedTestStatus

MAX_TOTAL_LOSS = 0.10  # the risk budget: open maximum losses at most 10% of equity


@dataclass(frozen=True)
class Header:
    run_at: datetime
    commit: str
    dirty: bool
    dataset_hash: str
    warm_up_days: tuple[date, ...]
    rules_note: str


def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _shown(v: float, places: int) -> float:
    return 0.0 if round(v, places) == 0 else v  # nothing prints as "-0.00"


def _pct(v: float | None, places: int = 2) -> str:
    return "-" if v is None else f"{_shown(v * 100, places):.{places}f}%"


def _num(v: float | None, places: int = 2) -> str:
    return "-" if v is None else f"{_shown(v, places):.{places}f}"


def _usd(v: float) -> str:
    return f"{_shown(v, 2):+,.2f}"


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return [*out, ""]


def _grouped(summaries: Sequence[RunSummary], period: str) -> dict[str, list[RunSummary]]:
    out: dict[str, list[RunSummary]] = {}
    for s in summaries:
        if s.period == period:
            out.setdefault(s.experiment, []).append(s)
    return out


def _middle(runs: list[RunSummary], value: Callable[[RunSummary], float | None]) -> str:
    """One run's value, or the median with the range over seeds."""
    found = [v for r in runs if (v := value(r)) is not None]
    if not found:
        return "-"
    if len(runs) == 1:
        return f"{found[0]:+,.2f}"
    return f"{statistics.median(found):+,.2f} ({min(found):+,.0f} to {max(found):+,.0f})"


def _first(runs: list[RunSummary]) -> RunSummary:
    """The run a table shows when several seeds ran: the one with the median P&L."""
    ordered = sorted(runs, key=lambda r: (r.pnl, r.seed))
    return ordered[(len(ordered) - 1) // 2]


def performance(summaries: Sequence[RunSummary], period: str) -> list[str]:
    rows = []
    for runs in _grouped(summaries, period).values():
        s = _first(runs)
        if s.set in ("costs", "decisions", "tuning"):
            continue
        m, t = s.metrics, s.trades
        hit = "-" if not t.thesis_judged else f"{t.thesis_met}/{t.thesis_judged}"
        label = s.label + (f" (median of {len(runs)} seeds)" if len(runs) > 1 else "")
        rows.append(
            [
                s.set,
                label,
                _middle(runs, lambda r: float(r.pnl)),
                _pct(m.total_return),
                _num(m.sharpe),
                _num(m.sortino),
                _num(m.calmar),
                _pct(m.max_drawdown),
                _pct(m.es95),
                _pct(m.worst_day),
                f"{t.opened} / {t.closed}" if t.opened else str(s.groups),
                hit,
                f"{float(s.parts.fees):,.2f}",
                f"{float(s.parts.slippage):,.2f}",
            ]
        )
    head = [
        "Set",
        "Strategy",
        "P&L USDC",
        "Return",
        "Sharpe",
        "Sortino",
        "Calmar",
        "Max DD",
        "ES 95",
        "Worst day",
        "Spreads opened / closed (other: trades)",
        "Thesis met",
        "Fees",
        "Slippage",
    ]
    return _table(head, rows)


def tails(summaries: Sequence[RunSummary], period: str) -> list[str]:
    rows = []
    for runs in _grouped(summaries, period).values():
        s = _first(runs)
        if s.set in ("costs", "decisions", "tuning"):
            continue
        m = s.metrics
        rows.append(
            [
                s.label,
                str(m.days),
                _pct(m.cagr),
                _pct(m.volatility),
                _pct(m.var95),
                _pct(m.es95),
                _pct(m.var99),
                _pct(m.es99),
                _pct(s.worst_drawdown_minute),
                _pct(s.max_loss_share),
                _pct(s.max_delta_share, 1),
                _pct(s.max_margin_share, 1),
                str(s.rejected_tickets),
            ]
        )
    head = [
        "Strategy",
        "Days",
        "CAGR",
        "Volatility",
        "VaR 95",
        "ES 95",
        "VaR 99",
        "ES 99",
        "Worst drawdown (every minute)",
        "Largest open max loss",
        "Largest delta",
        "Largest margin",
        "Rejected tickets",
    ]
    return _table(head, rows)


def attribution(summaries: Sequence[RunSummary], period: str) -> list[str]:
    rows = []
    for runs in _grouped(summaries, period).values():
        s = _first(runs)
        if s.set in ("costs", "decisions", "tuning") or not s.groups:
            continue
        p, g = s.parts, s.greeks
        rows.append(
            [
                s.label,
                _usd(float(s.pnl)),
                _usd(float(p.strategy)),
                _usd(float(p.hedge)),
                _usd(-float(p.slippage)),
                _usd(-float(p.fees)),
                _usd(float(p.funding)),
                _usd(g.delta),
                _usd(g.gamma),
                _usd(g.vega),
                _usd(g.theta),
                _usd(g.residual),
            ]
        )
    head = [
        "Strategy",
        "P&L",
        "Options at mark",
        "Hedge",
        "Slippage",
        "Fees",
        "Funding",
        "of options: delta",
        "gamma",
        "vega",
        "theta",
        "residual",
    ]
    return _table(head, rows)


def stress(summaries: Sequence[RunSummary], period: str) -> list[str]:
    chosen = [
        _first(runs)
        for runs in _grouped(summaries, period).values()
        if runs[0].set not in ("costs", "decisions", "tuning") and runs[0].groups
    ]
    if not chosen:
        return ["No positions were held.", ""]
    names = [r.scenario for r in chosen[0].stress]
    rows = [
        [s.label]
        + [f"{r.worst_usdc:+,.0f} ({_pct(r.worst_of_equity)})" for r in s.stress]
        + [str(s.stress[0].evaluations)]
        for s in chosen
    ]
    return _table(["Strategy", *names, "Minutes stressed"], rows)


def costs(summaries: Sequence[RunSummary], period: str) -> list[str]:
    runs = _grouped(summaries, period)
    if "v1" not in runs:
        return []
    v1 = runs["v1"][0]
    out = [
        f"The same v1 trades ({v1.trades.opened} spreads) with fees (rows) and the cost of "
        "crossing the spread against the mark (columns) multiplied; P&L in USDC.",
        "",
    ]
    head = ["Fees \\ slippage", *(f"x{k:g}" for k in COST_MULTIPLES)]
    rows = [
        [f"x{f:g}", *(f"{v1.cost_scaled_pnl(f, k):+,.2f}" for k in COST_MULTIPLES)]
        for f in COST_MULTIPLES
    ]
    out += _table(head, rows)
    redone = [r[0] for r in runs.values() if r[0].set == "costs"]
    if redone:
        out += ["Run again with the fees changed, so that the entry rules see them too:", ""]
        out += _table(
            ["Run", "P&L USDC", "Spreads opened", "Fees"],
            [
                [s.label, _usd(float(s.pnl)), str(s.trades.opened), f"{float(s.parts.fees):,.2f}"]
                for s in [v1, *redone]
            ],
        )
    return out


def activity(summaries: Sequence[RunSummary], period: str) -> list[str]:
    runs = _grouped(summaries, period)
    if "v1" not in runs:
        return []
    v1 = runs["v1"][0]
    total = sum(v1.blocked.values())
    out = [
        "Why v1 did or did not open a spread, minute by minute (first rule that stopped it):",
        "",
    ]
    rows = [
        [why, f"{n:,}", _pct(n / total, 1)]
        for why, n in sorted(v1.blocked.items(), key=lambda kv: -kv[1])
    ]
    out += _table(["Outcome", "Minutes", "Share"], rows)
    if v1.failures:
        out += [
            "Candidate spreads rejected, by failed check (one spread can fail several; "
            "counted in every minute screened):",
            "",
        ]
        ordered = sorted(v1.failures.items(), key=lambda kv: -kv[1])[:15]
        out += _table(["Failed check", "Spread-minutes"], [[k, f"{n:,}"] for k, n in ordered])
    if v1.choices:
        screened = sum(v1.choices.values())
        one = v1.choices.get(1, 0)
        more = sum(n for k, n in v1.choices.items() if k > 1)
        out += [
            f"Minutes in which candidates were screened: {screened:,}. With no passing spread "
            f"{v1.choices.get(0, 0):,}; with exactly one {one:,}; with two or more {more:,} "
            "(only then can the ranking, or random selection, choose differently).",
            "",
        ]
    return out


def spread_list(summaries: Sequence[RunSummary], period: str) -> list[str]:
    runs = _grouped(summaries, period)
    if "v1" not in runs or not runs["v1"][0].spreads:
        return []
    rows = [
        [
            f"{ms_to_datetime(t.opened_ms):%d %b %H:%M}",
            t.side,
            f"{t.short_strike:,.0f} / {t.long_strike:,.0f}",
            f"{t.size}",
            f"{float(t.credit_per_btc):,.0f}",
            "-" if t.closed_ms is None else f"{ms_to_datetime(t.closed_ms):%d %b %H:%M}",
            t.exit_reason or "still open",
            "-" if t.pnl is None else _usd(float(t.pnl)),
            "-" if t.thesis_met is None else ("met" if t.thesis_met else "not met"),
        ]
        for t in runs["v1"][0].spreads
    ]
    head = [
        "Opened (UTC)",
        "Side",
        "Short / long strike",
        "BTC",
        "Credit a BTC",
        "Closed",
        "Exit",
        "P&L USDC",
        "Thesis",
    ]
    return ["v1's spreads:", "", *_table(head, rows)]


def comparison(summaries: Sequence[RunSummary], period: str, kinds: Sequence[str]) -> list[str]:
    """A short table of v1 beside the runs of the given sets."""
    runs = _grouped(summaries, period)
    chosen = [r[0] for r in runs.values() if r[0].experiment == "v1" or r[0].set in kinds]
    if len(chosen) < 2:
        return []
    rows = [
        [
            s.label,
            _usd(float(s.pnl)),
            f"{s.trades.opened} / {s.trades.closed}",
            "-"
            if not s.trades.thesis_judged
            else f"{s.trades.thesis_met}/{s.trades.thesis_judged}",
            _pct(s.metrics.max_drawdown),
            _num(s.metrics.sortino),
            _pct(s.metrics.es95),
        ]
        for s in chosen
    ]
    head = ["Run", "P&L USDC", "Opened / closed", "Thesis met", "Max DD", "Sortino", "ES 95"]
    return _table(head, rows)


def premium_table(found: Sequence[Observation], horizon: int) -> list[str]:
    if not found:
        return [f"No complete {horizon}-day observation yet.", ""]
    rows = [
        [
            _day(o.day),
            f"{ms_to_datetime(o.ts_ms):%H:%M}",
            _pct(o.implied),
            _pct(o.realised),
            f"{o.premium * 100:+.2f} pts",
        ]
        for o in found
    ]
    out = _table(
        [
            "Day",
            "Read at",
            f"Implied ({horizon}-day)",
            f"Realised, next {horizon} days",
            "Implied - realised",
        ],
        rows,
    )
    mean = sum(o.premium for o in found) / len(found)
    above = sum(o.premium > 0 for o in found)
    out += [
        f"Mean implied minus realised: **{mean * 100:+.2f} points**; implied above realised on "
        f"{above} of {len(found)} days (overlapping windows: not independent observations).",
        "",
    ]
    return out


def locked_test_note(status: LockedTestStatus) -> list[str]:
    if status.ready:
        return [
            f"The locked test counts: {status.test_days} days, {status.closed_in_test} "
            "closed v1 spreads.",
            "",
        ]
    projected = (
        "no v1 spread has closed yet, so no date can be projected from the trade rate"
        if status.projected is None
        else f"at the rate so far ({status.closed_total} closed in {status.total_days} days) "
        f"the trade count would be reached about **{_day(max(status.projected, status.earliest))}**"
    )
    return [
        "## NOT ENOUGH DATA YET",
        "",
        f"The locked test needs at least {MIN_DAYS} recorded days (20% of them, a month) and "
        f"{MIN_TEST_TRADES} closed v1 spreads inside it. Now: {status.total_days} full days, "
        f"{status.test_days} in the locked test, {status.closed_in_test} closed v1 spreads there. "
        f"Earliest possible: **{_day(status.earliest)}**; {projected}.",
        "",
        "**Nothing below is a result.** The tables show that the code runs, on the days there "
        "are. No rule, benchmark or setting may be judged or tuned from them.",
        "",
    ]


def render(
    header: Header,
    periods: Sequence[Period],
    summaries: Sequence[RunSummary],
    status: LockedTestStatus,
    premiums: dict[int, list[Observation]],
) -> str:
    by_name = {p.name: p for p in periods}
    out = [
        "# Phase 5 report: v1 against the benchmarks",
        "",
        f"Generated {header.run_at:%d %b %Y %H:%M} UTC by `research/phase5_report.py` at commit "
        f"`{header.commit[:7]}`"
        + (" (with uncommitted changes)" if header.dirty else "")
        + f". Dataset hash `{header.dataset_hash}`. {header.rules_note}",
        "",
        *locked_test_note(status),
        "## The split",
        "",
        "Full recorded UTC days in time order, 60 / 20 / 20. Warm-up only: "
        + ", ".join(_day(d) for d in header.warm_up_days)
        + ".",
        "",
    ]
    out += _table(
        ["Period", "Days", "From", "To"],
        [[p.name, str(len(p.days)), _day(p.days[0]), _day(p.days[-1])] for p in periods],
    )
    out += [
        "Each period starts flat with 100,000 USDC; positions still open at its end are valued at "
        "mark. P&L is after fees, at executable bid/ask. Returns and risk figures are on daily "
        "equity cut at 00:00 UTC (docs/formulas.md): with this few days they say very little.",
        "",
    ]
    for name, title in (
        ("test", "Locked test"),
        ("all", "All full days"),
        ("train", "Train"),
        ("validation", "Validation"),
    ):
        if name not in by_name:
            continue
        out += [f"## {title} ({len(by_name[name].days)} days)", "", *performance(summaries, name)]
        if name in ("test", "all"):
            out += ["### Risk", "", *tails(summaries, name)]
            out += ["### P&L attribution (USDC)", "", *attribution(summaries, name)]
            out += [
                "### Stress tests (worst minute stressed: USDC and share of equity)",
                "",
                *stress(summaries, name),
            ]
    if "all" in by_name:
        out += ["## Cost sensitivity (all full days)", "", *costs(summaries, "all")]
        out += [
            "## What v1 did (all full days)",
            "",
            *spread_list(summaries, "all"),
            *activity(summaries, "all"),
        ]
        out += [
            "## The hypotheses' variants (all full days)",
            "",
            *comparison(summaries, "all", ("H3", "H4", "events")),
        ]
        out += [
            "### H5: exits against holding to expiry (all full days)",
            "",
            *comparison(
                [s for s in summaries if s.experiment in ("v1", "hold_to_expiry", "tp_stop")],
                "all",
                ("A",),
            ),
        ]
        changed = comparison(summaries, "all", ("decisions",))
        if changed:
            out += ["## What the proposed definitions change (all full days)", "", *changed]
    folds = [p for p in periods if p.kind == "folds"]
    if folds:
        out += ["## Walk-forward validation blocks", ""]
        rows = []
        for p in folds:
            for runs in _grouped(summaries, p.name).values():
                s = runs[0]
                rows.append(
                    [
                        p.name,
                        f"{_day(p.days[0])} to {_day(p.days[-1])}",
                        s.label,
                        _usd(float(s.pnl)),
                        f"{s.trades.opened} / {s.trades.closed}",
                    ]
                )
        out += _table(["Fold", "Days", "Strategy", "P&L USDC", "Spreads opened / closed"], rows)
    if "validation" in by_name:
        tuned = comparison(summaries, "validation", ("tuning",))
        if tuned:
            out += [
                f"## Settings tried on validation only ({len(by_name['validation'].days)} "
                "days; nothing is changed from this)",
                "",
                *tuned,
            ]
    out += [
        "## H1: implied vol against what followed",
        "",
        "### 30-day (the hypothesis)",
        "",
        *premium_table(premiums.get(30, []), 30),
        "### 7-day (context only, not H1)",
        "",
        *premium_table(premiums.get(7, []), 7),
    ]
    out += ["## Runs", ""]
    out += _table(
        ["Run", "Result hash"],
        [[f"`{s.config_name}`", f"`{s.result_hash[:16]}`"] for s in summaries],
    )
    return "\n".join(out)
