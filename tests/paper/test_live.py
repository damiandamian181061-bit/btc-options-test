"""The paper ledger is a backtest run forward: every minute's records equal a replay's.

This is the Phase 8 gate's property (Damian's option 1): the same trades at the same minutes and
sizes, with the same books, as a backtest of the same days, also after a restart and after the
kill switch.
"""

import pytest

from optlab.domain.clock import MS_PER_HOUR, MS_PER_MINUTE
from optlab.market_data.quality import load_quality_config
from optlab.simulator.config import Control
from optlab.simulator.live import LiveEngine, next_ready, warm_up
from optlab.simulator.minutes import MinuteRecords, replay_minutes
from optlab.volatility.signals import SignalRow
from tests.backtest.market import MemorySource
from tests.paper.market import CALM, CONFIGS, PARTIAL, RUN_START, config, market, source, times

H = MS_PER_HOUR
M = MS_PER_MINUTE
QUALITY = load_quality_config(CONFIGS)


def live(src: MemorySource, **kw: object) -> LiveEngine:
    return LiveEngine(src, config(), QUALITY, config_dir=CONFIGS, **kw)  # type: ignore[arg-type]


def process(engine: LiveEngine, minutes: list[int]) -> list[MinuteRecords]:
    out = []
    for t in minutes:
        out.append(engine.process(t).records)
        engine.trim()  # the service drops what it has saved
    return out


@pytest.fixture(scope="module")
def src() -> MemorySource:
    return source()


@pytest.fixture(scope="module")
def replayed(src: MemorySource) -> list[MinuteRecords]:
    return replay_minutes(config(times(src)[-1] + M), src, config_dir=CONFIGS)


def test_the_market_trades_both_ways(replayed: list[MinuteRecords]) -> None:
    intents = [o.intent for r in replayed for o in r.orders if o.status == "filled"]
    assert intents.count("open") >= 2
    assert intents.count("close") >= 2
    flagged = [r.ts_ms for r in replayed if r.flagged]
    assert flagged == [PARTIAL]


def test_live_minutes_equal_the_replay(src: MemorySource, replayed: list[MinuteRecords]) -> None:
    lived = process(live(src), times(src))
    assert [r.ts_ms for r in lived] == [r.ts_ms for r in replayed]
    assert [r.flagged for r in lived] == [r.flagged for r in replayed]
    assert [r.hash() for r in lived] == [r.hash() for r in replayed]


def test_a_restart_catches_up_on_the_stored_signals(
    src: MemorySource, replayed: list[MinuteRecords]
) -> None:
    minutes = times(src)
    half = len(minutes) // 2
    first = live(src)
    stored: dict[int, SignalRow] = {}
    before = []
    for t in minutes[:half]:
        before.append(first.process(t).records.hash())
        stored.update({r.ts_ms: r for r in first.new_signal_rows()})

    second = live(src, signal_rows=stored)
    again = [second.process(t).records.hash() for t in minutes[:half]]
    assert again == before
    assert second.new_signal_rows() == []  # nothing recomputed during the catch-up
    rest = process(second, minutes[half:])
    assert again + [r.hash() for r in rest] == [r.hash() for r in replayed]


def test_a_kill_and_resume_while_running_equal_a_replay_with_them(src: MemorySource) -> None:
    minutes = times(src)
    kill = Control(at_ms=RUN_START + 2 * M, action="kill", reason="test")
    resume = Control(at_ms=CALM + M, action="resume", reason="done")
    engine = live(src)
    lived = []
    for t in minutes:
        if t == RUN_START + H:
            engine.add_control(kill)
        if t == CALM + H:
            engine.add_control(resume)
        lived.append(engine.process(t).records)
    replay = replay_minutes(
        config(minutes[-1] + M, controls=(kill, resume)), src, config_dir=CONFIGS
    )
    assert [r.hash() for r in lived] == [r.hash() for r in replay]
    rules = [e.rule for r in lived for e in r.risk_events]
    assert "manual kill switch" in rules


def test_warm_up_leaves_the_first_minute_only_itself_to_compute(src: MemorySource) -> None:
    rows = warm_up(src, QUALITY, RUN_START)
    engine = live(src, signal_rows=rows)
    engine.process(RUN_START)
    assert [r.ts_ms for r in engine.new_signal_rows()] == [RUN_START]


def test_trim_keeps_what_the_next_minute_needs(src: MemorySource) -> None:
    engine = live(src)
    process(engine, times(src)[:30])
    assert engine.backtest.orders == []
    assert len(engine.backtest.equity) == 1


def test_a_minute_waits_until_both_snapshot_tables_are_there() -> None:
    def no_underlyings_at_the_last_minute(table: str, row: dict[str, object]) -> object:
        return None if table == "underlying_ticks" and row["ts_ms"] == RUN_START + 2 * H else row

    src = market(edit=no_underlyings_at_the_last_minute, end=RUN_START + 3 * H).build()
    last = RUN_START + 2 * H
    assert next_ready(src, RUN_START - M, last + 10_000) == [RUN_START, RUN_START + H]
    # Two minutes later the snapshot is taken as it is (the data checks flag it).
    assert next_ready(src, RUN_START - M, last + 2 * M) == [RUN_START, RUN_START + H, last]


def test_a_minute_is_not_read_in_its_first_seconds() -> None:
    src = market(end=RUN_START + 2 * H).build()
    assert next_ready(src, RUN_START - M, RUN_START + H + 2_000) == [RUN_START]
    assert next_ready(src, RUN_START, RUN_START + H + 10_000) == [RUN_START + H]
