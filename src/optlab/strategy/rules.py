"""The v1 trading rules (``configs/strategies/v1.yaml``) and the events of the event-skip
variant (``configs/events/fomc.yaml``)."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from optlab.domain.clock import datetime_to_ms

RULE_FILE = Path("strategies") / "v1.yaml"
EVENT_FILE = Path("events") / "fomc.yaml"
Side = Literal["bull put", "bear call"]
SIDES: tuple[Side, ...] = ("bull put", "bear call")
ObjectiveGate = Literal["expected_pnl_positive", "rank_only", "score_positive"]


def option_type_of(side: Side) -> str:
    return "put" if side == "bull put" else "call"


class V1Rules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    label: Literal["v1"]
    book: Literal["linear"]
    index_name: str
    dte_min_days: float
    dte_max_days: float
    no_entry_within_hours: float
    short_delta_min: float
    short_delta_max: float
    short_delta_target: float
    width_min_of_forward: Decimal
    width_max_of_forward: Decimal
    min_credit_of_width: Decimal
    iv_minus_rv_min: float
    max_spread_of_mid: Decimal
    max_quote_age_s: float
    max_new_per_day: int
    shock_move: float
    shock_iv_rise: float
    shock_pause_hours: float
    shock_reference_tolerance_minutes: float
    event_pause_hours: float
    take_profit_of_credit: Decimal
    stop_loss_of_credit: Decimal
    time_exit_hours: float
    cooldown_hours: float
    risk_per_spread_of_equity: Decimal
    alpha: float
    lambda_: float = Field(alias="lambda")
    kappa: float
    mu: float
    physical_points: int
    objective_gate: ObjectiveGate
    one_open_spread_per_strikes: bool
    close_short_alone_when_long_unbid: bool
    exit_protection: Literal["mark_stop", "liquid_quotes", "none"]


def load_v1_rules(config_dir: Path = Path("configs")) -> V1Rules:
    data = yaml.safe_load((config_dir / RULE_FILE).read_text(encoding="utf-8"))
    return V1Rules.model_validate(data)


class Events(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    read_on: date
    page_updated: date
    announcements_utc: tuple[datetime, ...]

    def times_ms(self) -> tuple[int, ...]:
        return tuple(datetime_to_ms(t) for t in self.announcements_utc)


def load_events(config_dir: Path = Path("configs")) -> Events:
    data = yaml.safe_load((config_dir / EVENT_FILE).read_text(encoding="utf-8"))
    return Events.model_validate(data)
