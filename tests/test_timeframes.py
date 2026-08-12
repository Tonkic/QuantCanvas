from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.core import Bar, CompletedBarHistory, Timeframe, resample_completed


def minute_bars(count: int, *, start_minute: int = 0) -> list[Bar]:
    start = datetime(2026, 1, 1, 0, start_minute, tzinfo=UTC)
    return [
        Bar(
            "TEST",
            "1m",
            start + timedelta(minutes=index),
            100 + index,
            102 + index,
            99 + index,
            101 + index,
            index + 1,
        )
        for index in range(count)
    ]


def test_timeframe_uses_utc_epoch_boundaries() -> None:
    timeframe = Timeframe.parse("4h")
    assert timeframe.seconds == 14_400
    assert timeframe.floor(datetime(2026, 1, 1, 6, 30, tzinfo=UTC)) == datetime(
        2026, 1, 1, 4, tzinfo=UTC
    )
    with pytest.raises(ValueError, match="unsupported timeframe"):
        Timeframe.parse("1M")


def test_resample_aggregates_ohlcv_only_after_bucket_closes() -> None:
    bars = minute_bars(5)
    before_close = resample_completed(
        bars, "5m", as_of=datetime(2026, 1, 1, 0, 4, 59, tzinfo=UTC)
    )
    completed = resample_completed(
        bars, "5m", as_of=datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    )

    assert before_close == ()
    assert len(completed) == 1
    bar = completed[0]
    assert (bar.open, bar.high, bar.low, bar.close, bar.volume) == (100, 106, 99, 105, 15)


def test_resample_does_not_create_a_bar_from_a_gapped_bucket() -> None:
    bars = minute_bars(5)
    assert resample_completed([*bars[:2], *bars[3:]], "5m") == ()


def test_completed_history_never_exposes_a_forming_higher_timeframe_bar() -> None:
    four_minutes = CompletedBarHistory(tuple(minute_bars(4)))
    five_minutes = CompletedBarHistory(tuple(minute_bars(5)))

    assert four_minutes.as_of == datetime(2026, 1, 1, 0, 4, tzinfo=UTC)
    assert four_minutes.bars("5m") == ()
    assert len(five_minutes.bars("5m")) == 1


def test_resample_rejects_mixed_sources_and_non_multiple_target() -> None:
    bars = minute_bars(2)
    with pytest.raises(ValueError, match="one symbol"):
        resample_completed([bars[0], Bar("OTHER", "1m", bars[1].timestamp, 1, 1, 1, 1)], "5m")
    with pytest.raises(ValueError, match="exact multiple"):
        resample_completed(bars, "90s")
