"""The kill switch you run by hand, and resume (Damian's decisions, 28 Nov 2026).

A kill blocks new entries and leaves exits running. A resume lifts it, and after a drawdown stop
restarts the peak from equity at that moment. Both are dated controls in the run's config, so a
replay applies them at the same minutes as the paper service did.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from optlab.domain.clock import MS_PER_HOUR, MS_PER_MINUTE
from optlab.domain.orders import Order, Ticket
from optlab.risk.gateway import RiskGateway
from optlab.risk.limits import load_risk_config
from optlab.simulator.config import BacktestConfig, Control, StrategyConfig
from optlab.simulator.engine import Backtest, BacktestResult
from optlab.simulator.fees import load_fees
from optlab.simulator.market import MarketState
from optlab.simulator.runinfo import config_hash
from optlab.strategy.base import PortfolioView
from tests.backtest.market import START, FakeMarket, option_name
from tests.conftest import REPO_ROOT

D = Decimal
H = MS_PER_HOUR
CONFIGS = REPO_ROOT / "configs"

SHORT = option_name(90_000, "call")
LONG = option_name(92_000, "call")
OPEN = Ticket((Order(SHORT, "sell", D("0.1")), Order(LONG, "buy", D("0.1"))), "open")


def close(group_id: str) -> Ticket:
    return Ticket(
        (Order(SHORT, "buy", D("0.1")), Order(LONG, "sell", D("0.1"))),
        "close",
        group_id=group_id,
        reason="take profit",
    )


@dataclass
class Scripted:
    script: dict[int, list[Ticket]]
    name: str = "scripted"
    can_open: dict[int, bool] = field(default_factory=dict)

    def on_snapshot(self, state: MarketState, portfolio: PortfolioView) -> Sequence[Ticket]:
        self.can_open[state.ts_ms] = portfolio.can_open
        return self.script.get(state.ts_ms, [])


def config(**kw: Any) -> BacktestConfig:
    base: dict[str, Any] = {
        "name": "controls",
        "start": datetime(2026, 11, 19, tzinfo=UTC),
        "end": datetime(2026, 11, 19, 6, tzinfo=UTC),
        "strategy": StrategyConfig(name="smoke", params={"amount": "0.1"}),
    }
    base.update(kw)
    return BacktestConfig(**base)


def run(
    controls: tuple[Control, ...], script: dict[int, list[Ticket]]
) -> tuple[BacktestResult, Scripted]:
    strategy = Scripted(script)
    source = FakeMarket(step_minutes=60, spot=lambda t: 90_000.0).build()
    bt = Backtest(config(controls=controls), source, strategy=strategy, config_dir=CONFIGS)
    return bt.run(), strategy


SCRIPT = {
    START: [OPEN],
    START + 2 * H: [OPEN],  # while killed
    START + 3 * H: [close("g1")],  # an exit while killed
    START + 4 * H: [OPEN],  # after the resume
}
KILL = Control(at_ms=START + H + MS_PER_MINUTE, action="kill", reason="testing")
RESUME = Control(at_ms=START + 3 * H + MS_PER_MINUTE, action="resume", reason="tested")


def test_a_kill_blocks_entries_and_leaves_exits_running() -> None:
    result, _ = run((KILL, RESUME), SCRIPT)
    tickets = {o.ticket_id: (o.ts_ms, o.intent, o.status) for o in result.orders}
    assert list(tickets.values()) == [
        (START, "open", "filled"),
        (START + 2 * H, "open", "rejected"),
        (START + 3 * H, "close", "filled"),
        (START + 4 * H, "open", "filled"),
    ]


def test_controls_apply_at_the_first_minute_at_or_after_their_time_and_are_logged() -> None:
    result, strategy = run((KILL, RESUME), SCRIPT)
    events = [(e.ts_ms, e.rule, e.action) for e in result.risk_events]
    assert events == [
        (START + 2 * H, "manual kill switch", "triggered"),
        (START + 2 * H, "manual kill switch", "rejected"),
        (START + 4 * H, "manual kill switch", "cleared"),
    ]
    assert "testing" in result.risk_events[0].detail
    assert "tested" in result.risk_events[-1].detail
    assert strategy.can_open[START + H] is True
    assert strategy.can_open[START + 2 * H] is False
    assert strategy.can_open[START + 3 * H] is False
    assert strategy.can_open[START + 4 * H] is True


def test_a_run_without_controls_is_unchanged_and_keeps_its_config_hash() -> None:
    plain = config()
    dumped = plain.model_dump(mode="json")
    dumped.pop("controls")
    text = json.dumps(dumped, sort_keys=True, separators=(",", ":"))
    assert config_hash(plain) == hashlib.sha256(text.encode()).hexdigest()
    assert config_hash(config(controls=(KILL,))) != config_hash(plain)


def test_only_kill_and_resume_exist() -> None:
    with pytest.raises(ValidationError):
        Control(at_ms=START, action="pause")  # type: ignore[arg-type]


def gateway() -> RiskGateway:
    return RiskGateway(load_risk_config(CONFIGS, "v1"), load_fees(CONFIGS))


def killed(gw: RiskGateway) -> bool:  # read afresh: mypy would keep an earlier value
    return gw.state.killed


def test_resume_after_a_drawdown_stop_restarts_the_peak_from_equity_then() -> None:
    gw = gateway()
    big = D("1000000")
    gw.on_minute(START, D("100000"), big, D(0))
    fired = gw.on_minute(START + H, D("89000"), big, D(0))
    assert "kill switch" in [e.rule for e in fired]
    assert killed(gw)

    cleared = gw.resume(START + 2 * H, "reviewed")
    assert [(e.rule, e.action) for e in cleared] == [("kill switch", "cleared")]
    assert not killed(gw)
    events = gw.on_minute(START + 2 * H, D("89000"), big, D(0))
    assert "kill switch" not in [e.rule for e in events]
    assert gw.state.peak_equity == D("89000")


def test_resume_after_a_manual_kill_keeps_the_peak() -> None:
    gw = gateway()
    big = D("1000000")
    gw.on_minute(START, D("100000"), big, D(0))
    gw.kill(START + H, "testing")
    gw.on_minute(START + H, D("99000"), big, D(0))
    cleared = gw.resume(START + 2 * H, "tested")
    assert [(e.rule, e.action) for e in cleared] == [("manual kill switch", "cleared")]
    assert gw.state.peak_equity == D("100000")


def test_resume_does_not_lift_the_daily_loss_limit() -> None:
    gw = gateway()
    big = D("1000000")
    gw.on_minute(START, D("100000"), big, D(0))
    gw.on_minute(START + H, D("96000"), big, D(0))  # a 4% day
    halted = gw.state.halted_day
    assert halted is not None
    gw.resume(START + 2 * H, "x")
    assert gw.state.halted_day == halted
