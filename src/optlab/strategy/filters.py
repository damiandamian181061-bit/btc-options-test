"""The v1 market filters: volatility, trend, shock and the event pause."""

from collections.abc import Sequence
from typing import Literal, Protocol

from optlab.domain.clock import MS_PER_DAY, MS_PER_HOUR, MS_PER_MINUTE
from optlab.strategy.rules import Side, V1Rules
from optlab.volatility.signals import SignalRow

EPSILON = 1e-9  # 0.48 - 0.45 is 0.02999999999999997, which is 3 points


class Signals(Protocol):
    def minutes(self, start_ms: int, end_ms: int) -> list[int]: ...

    def at(self, ts_ms: int) -> SignalRow: ...


def volatility_ok(row: SignalRow, rules: V1Rules) -> bool:
    """30-day ATM implied vol at least 3 points over 30-day realised vol."""
    if row.atm_iv_30d is None or row.rv_30d is None:
        return False
    return row.atm_iv_30d - row.rv_30d >= rules.iv_minus_rv_min - EPSILON


def trend_side(row: SignalRow) -> Side | None:
    """Bull put above the 20-day average, bear call below, nothing if equal or unknown."""
    if row.index is None or row.average is None or row.index == row.average:
        return None
    return "bull put" if row.index > row.average else "bear call"


def event_block(ts_ms: int, events: Sequence[int], hours: float) -> bool:
    """Within ``hours`` before a scheduled event (the event's own minute is out)."""
    return any(e - hours * MS_PER_HOUR <= ts_ms < e for e in events)


Reading = Literal["shock", "calm", "no reference", "unusable"]


class ShockFilter:
    """No new entries for 24 hours after BTC moves more than 8% against 24 hours earlier, or
    30-day ATM implied vol rises more than 10 points against 24 hours earlier.

    Every recorded minute without a data-quality flag is read, in order, up to the minute asked
    about; each is compared with the latest unflagged minute at or before 24 hours earlier, no
    more than an hour older than that. A minute with nothing to compare with can't be cleared:
    entries are blocked at that minute.
    """

    def __init__(self, rules: V1Rules, signals: Signals) -> None:
        self.rules = rules
        self.signals = signals
        self._read_to: int | None = None
        self._last_shock: int | None = None

    def blocked(self, ts_ms: int) -> bool:
        pause = int(self.rules.shock_pause_hours * MS_PER_HOUR)
        start = ts_ms - pause if self._read_to is None else self._read_to + 1
        if self._read_to is not None and ts_ms < self._read_to:
            raise ValueError("the shock filter reads forwards in time only")
        now: Reading | None = None
        for minute in self.signals.minutes(start, ts_ms):
            reading = self._read(minute)
            if reading == "shock":
                self._last_shock = minute
            if minute == ts_ms:
                now = reading
        self._read_to = ts_ms
        if self._last_shock is not None and ts_ms - self._last_shock < pause:
            return True
        return (now or self._read(ts_ms)) == "no reference"

    def _read(self, ts_ms: int) -> Reading:
        row = self.signals.at(ts_ms)
        if row.flags or row.index is None:
            return "unusable"
        before = self._reference(ts_ms - MS_PER_DAY)
        if before is None or before.index is None:
            return "no reference"
        moved = abs(row.index / before.index - 1) > self.rules.shock_move + EPSILON
        rose = (
            row.atm_iv_30d is not None
            and before.atm_iv_30d is not None
            and row.atm_iv_30d - before.atm_iv_30d > self.rules.shock_iv_rise + EPSILON
        )
        return "shock" if moved or rose else "calm"

    def _reference(self, at_ms: int) -> SignalRow | None:
        tolerance = int(self.rules.shock_reference_tolerance_minutes * MS_PER_MINUTE)
        for minute in reversed(self.signals.minutes(at_ms - tolerance, at_ms)):
            row = self.signals.at(minute)
            if not row.flags and row.index is not None:
                return row
        return None
