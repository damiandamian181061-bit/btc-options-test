"""The Phase 8 gate tool: a paper run exported like the nightly export, then replayed."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest

from optlab.domain.clock import MS_PER_DAY, floor_ms, ms_to_datetime
from optlab.execution.replay import replay, report
from optlab.market_data.export import EXPORT_DIR, export_day
from tests.paper.db import load
from tests.paper.market import CONFIGS, RUN_START, source, times
from tests.paper.test_service import H, M, Rig
from tests.strategy.market import START

LAST = RUN_START + 32 * H


@pytest.fixture
def exported(database_url: str, tmp_path: Path) -> Iterator[tuple[Path, str]]:
    src = source()
    load(database_url, src)
    with psycopg.connect(database_url) as conn:  # the history was known when recording began
        conn.execute("UPDATE delivery_prices SET recorded_ms = %s WHERE recorded_ms < %s",
                     (START, START))  # fmt: skip
    rig = Rig(database_url, source())
    rig.src = src
    service = rig.service()
    rig.run(service, [t for t in times(src) if t <= LAST])
    first = ms_to_datetime(START).date()
    days = (floor_ms(LAST, MS_PER_DAY) - START) // MS_PER_DAY + 1
    for n in range(days):
        export_day(database_url, first + timedelta(days=n), tmp_path / EXPORT_DIR, now_ms=LAST)
    yield tmp_path, database_url
    for c in reversed(rig.closers):
        c.close()


@pytest.mark.db
def test_a_week_of_paper_matches_its_replay(exported: tuple[Path, str]) -> None:
    data_dir, _ = exported
    result = replay(data_dir, CONFIGS)
    assert result.ok, report(result)
    assert result.paper_minutes == result.replay_minutes > 30
    assert not result.differing
    assert result.paper_trades == result.replay_trades
    assert len(result.paper_trades) >= 2
    assert result.testnet_mismatches == 0
    text = report(result)
    assert "PASS" in text
    assert "testnet" in text.lower()


@pytest.mark.db
def test_a_differing_minute_is_shown(exported: tuple[Path, str]) -> None:
    data_dir, url = exported
    with psycopg.connect(url) as conn:
        conn.execute(
            "UPDATE paper_minutes SET record_hash = 'x' WHERE ts_ms = %s", (RUN_START + 8 * H,)
        )
    export_day(url, ms_to_datetime(RUN_START).date(), data_dir / EXPORT_DIR, now_ms=LAST + M)
    result = replay(data_dir, CONFIGS)
    assert not result.ok
    assert result.differing == [RUN_START + 8 * H]
    assert "FAIL" in report(result)
