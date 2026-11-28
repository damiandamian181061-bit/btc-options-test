"""The time split and the locked-test rule (Damian, 27 Nov 2026)."""

from datetime import date, timedelta

from optlab.evaluation.split import (
    full_days,
    locked_test_status,
    split_days,
    walk_forward,
)

FIRST = date(2026, 11, 14)


def days(n: int, first: date = FIRST) -> list[date]:
    return [first + timedelta(days=i) for i in range(n)]


def test_the_first_partial_day_is_warm_up_only() -> None:
    listed = days(15, date(2026, 11, 13))
    assert full_days(listed, first_full=FIRST) == days(14)


def test_the_split_is_60_20_20_in_time_order() -> None:
    train, validation, test = split_days(days(14))
    assert (len(train), len(validation), len(test)) == (8, 3, 3)
    assert train + validation + test == days(14)
    train, validation, test = split_days(days(150))
    assert (len(train), len(validation), len(test)) == (90, 30, 30)


def test_the_locked_test_counts_after_30_days_and_20_closed_trades() -> None:
    short = locked_test_status(days(14), closed_in_test=0, closed_total=0)
    assert not short.ready
    assert short.earliest == date(2027, 4, 13)  # the day after 150 full days from 14 Nov
    assert short.projected is None  # no trades yet: nothing to project from
    assert not locked_test_status(days(150), closed_in_test=19, closed_total=95).ready
    assert not locked_test_status(days(149), closed_in_test=25, closed_total=100).ready
    assert locked_test_status(days(150), closed_in_test=20, closed_total=100).ready


def test_a_slow_trade_count_pushes_the_date_out() -> None:
    # 2 closed trades in 40 days: 20 in the test needs 400 test days, 2,000 days in all.
    status = locked_test_status(days(40), closed_in_test=0, closed_total=2)
    assert status.projected == FIRST + timedelta(days=2_000)
    # One trade a day: the 30-day minimum decides.
    quick = locked_test_status(days(40), closed_in_test=8, closed_total=40)
    assert quick.projected == date(2027, 4, 13)


def test_walk_forward_folds_expand_and_never_touch_the_locked_test() -> None:
    folds = walk_forward(days(150), folds=3)
    train, validation, test = split_days(days(150))
    usable = train + validation
    assert len(folds) == 3
    for fold in folds:
        assert fold.train == usable[: len(fold.train)]
        assert fold.validate[0] == fold.train[-1] + timedelta(days=1)
        assert not set(fold.validate) & set(test)
    assert [len(f.train) for f in folds] == sorted(len(f.train) for f in folds)
    assert folds[-1].validate[-1] == usable[-1]
    assert walk_forward(days(3), folds=3) == []
