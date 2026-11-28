"""The time split and when the locked test counts (Damian, 27 Nov 2026).

Whole recorded UTC days from 14 Nov 2026 (13 Nov, a partial first day, only warms up the
filters), split in time order: 60% train, 20% validation, 20% locked test. Nothing is tuned on
the locked test. It counts once it covers at least a month (30 days as 20% of the recording: 150
days in all) and holds at least 20 closed v1 trades; the earliest is about 13 April 2027.

``walk_forward`` gives expanding train / validate folds inside train and validation.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

FIRST_FULL_DAY = date(2026, 11, 14)
MIN_TEST_DAYS = 30
MIN_TEST_TRADES = 20
MIN_DAYS = MIN_TEST_DAYS * 5  # so that 20% of the recording is at least the month


def full_days(listed: Sequence[date], *, first_full: date = FIRST_FULL_DAY) -> list[date]:
    return sorted(d for d in listed if d >= first_full)


def split_days(days: Sequence[date]) -> tuple[list[date], list[date], list[date]]:
    """(train, validation, locked test) in time order."""
    ordered = sorted(days)
    n = len(ordered)
    first, second = n * 3 // 5, n * 4 // 5
    return ordered[:first], ordered[first:second], ordered[second:]


@dataclass(frozen=True)
class LockedTestStatus:
    ready: bool
    total_days: int
    test_days: int
    closed_in_test: int
    closed_total: int
    earliest: date  # the first date it could count, with enough trades
    projected: date | None  # at the trade rate seen so far; None with no closed trade yet


def locked_test_status(
    days: Sequence[date], *, closed_in_test: int, closed_total: int
) -> LockedTestStatus:
    ordered = sorted(days)
    first = ordered[0]
    test = split_days(ordered)[2]
    ready = len(ordered) >= MIN_DAYS and closed_in_test >= MIN_TEST_TRADES
    projected = None
    if closed_total:
        rate = closed_total / len(ordered)
        test_needed = max(MIN_TEST_DAYS, math.ceil(MIN_TEST_TRADES / rate - 1e-9))
        projected = first + timedelta(days=test_needed * 5)
    return LockedTestStatus(
        ready=ready,
        total_days=len(ordered),
        test_days=len(test),
        closed_in_test=closed_in_test,
        closed_total=closed_total,
        earliest=first + timedelta(days=MIN_DAYS),
        projected=projected,
    )


@dataclass(frozen=True)
class Fold:
    train: list[date]
    validate: list[date]


def walk_forward(days: Sequence[date], *, folds: int = 3) -> list[Fold]:
    """Expanding folds over train and validation (never the locked test): the later part is cut
    into ``folds`` equal validation blocks, each trained on everything before it."""
    train, validation, _ = split_days(days)
    usable = train + validation
    block = len(usable) // (folds + 1)
    if block < 1:
        return []
    start = len(usable) - folds * block
    return [
        Fold(usable[: start + i * block], usable[start + i * block : start + (i + 1) * block])
        for i in range(folds)
    ]
