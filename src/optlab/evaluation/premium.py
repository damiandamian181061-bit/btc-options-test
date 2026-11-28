"""H1: is implied vol above the realised vol that follows?

For each day with ``horizon`` later daily closes: the ATM implied vol of that tenor at the first
unflagged minute from 08:05 UTC (the 08:00 expiry minute shows one-minute spikes), against the
realised vol of the next ``horizon`` daily returns (docs/formulas.md). The 30-day figure is the
hypothesis; the 7-day one is only context while the recording is short.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from optlab.domain.clock import MS_PER_MINUTE
from optlab.strategy.filters import Signals
from optlab.volatility.realised import DailyClose, close_ms, realised_vol

AFTER_MIN = 5
WINDOW_MIN = 60


@dataclass(frozen=True)
class Observation:
    day: date
    ts_ms: int
    implied: float
    realised: float

    @property
    def premium(self) -> float:
        return self.implied - self.realised


def observations(
    signals: Signals, closes: Sequence[DailyClose], *, horizon: int, first: date
) -> list[Observation]:
    """One observation per day from ``first`` whose later closes are all known."""
    by_day = {c.day: c for c in closes}
    out: list[Observation] = []
    if not closes:
        return out
    day = first
    while day + timedelta(days=horizon) <= max(by_day):
        window = [by_day.get(day + timedelta(days=i)) for i in range(horizon + 1)]
        complete = [c for c in window if c is not None]
        later = realised_vol(complete, horizon) if len(complete) == horizon + 1 else None
        start = close_ms(day) + AFTER_MIN * MS_PER_MINUTE
        for t in signals.minutes(start, start + WINDOW_MIN * MS_PER_MINUTE):
            row = signals.at(t)
            implied = row.atm_iv_7d if horizon == 7 else row.atm_iv_30d
            if later is not None and not row.flags and implied is not None:
                out.append(Observation(day, t, implied, later.vol))
                break
        day += timedelta(days=1)
    return out
