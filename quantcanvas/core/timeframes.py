from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .models import Bar

_TIMEFRAME_PATTERN = re.compile(r"^(?P<count>[1-9]\d*)(?P<unit>[smhdw])$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3_600, "d": 86_400, "w": 604_800}


@dataclass(frozen=True, slots=True)
class Timeframe:
    """A fixed UTC market interval with explicit open/close boundaries."""

    value: str
    seconds: int

    @classmethod
    def parse(cls, value: str) -> Timeframe:
        match = _TIMEFRAME_PATTERN.fullmatch(value)
        if match is None:
            raise ValueError(f"unsupported timeframe: {value}")
        seconds = int(match.group("count")) * _UNIT_SECONDS[match.group("unit")]
        return cls(value, seconds)

    @property
    def duration(self) -> timedelta:
        return timedelta(seconds=self.seconds)

    def floor(self, timestamp: datetime) -> datetime:
        _require_aware(timestamp)
        epoch_seconds = int(timestamp.timestamp())
        return datetime.fromtimestamp(epoch_seconds - epoch_seconds % self.seconds, tz=UTC)

    def close_time(self, open_time: datetime) -> datetime:
        _require_aware(open_time)
        if self.floor(open_time) != open_time.astimezone(UTC):
            raise ValueError(f"timestamp is not aligned to {self.value}: {open_time.isoformat()}")
        return open_time.astimezone(UTC) + self.duration


def bar_close_time(bar: Bar) -> datetime:
    """Return when a candle-open timestamp becomes observable as a completed Bar."""

    return Timeframe.parse(bar.timeframe).close_time(bar.timestamp)


def completed_as_of(bars: Iterable[Bar], as_of: datetime) -> tuple[Bar, ...]:
    """Keep only Bars whose close boundary is at or before ``as_of``."""

    _require_aware(as_of)
    candidates = tuple(bars)
    if candidates:
        first = candidates[0]
        if any(
            bar.symbol != first.symbol or bar.timeframe != first.timeframe
            for bar in candidates[1:]
        ):
            raise ValueError("completed history requires one symbol and one source timeframe")
    available_at = as_of.astimezone(UTC)
    return tuple(bar for bar in candidates if bar_close_time(bar) <= available_at)


def resample_completed(
    bars: Iterable[Bar], target_timeframe: str, *, as_of: datetime | None = None
) -> tuple[Bar, ...]:
    """Aggregate only complete, gap-free UTC buckets from one lower timeframe.

    Input and output timestamps are candle-open timestamps. A target Bar is omitted
    until its close boundary is observable and every expected source slot exists.
    """

    ordered = tuple(sorted(bars, key=lambda item: item.timestamp))
    if not ordered:
        return ()
    symbol = ordered[0].symbol
    source_value = ordered[0].timeframe
    source = Timeframe.parse(source_value)
    target = Timeframe.parse(target_timeframe)
    if target.seconds < source.seconds or target.seconds % source.seconds:
        raise ValueError(
            f"target timeframe {target.value} must be an exact multiple of {source.value}"
        )
    seen: set[datetime] = set()
    for bar in ordered:
        if bar.symbol != symbol or bar.timeframe != source_value:
            raise ValueError("resampling requires one symbol and one source timeframe")
        open_time = bar.timestamp.astimezone(UTC)
        if source.floor(open_time) != open_time:
            raise ValueError(
                f"bar timestamp is not aligned to {source.value}: {open_time.isoformat()}"
            )
        if open_time in seen:
            raise ValueError(f"duplicate bar timestamp: {open_time.isoformat()}")
        seen.add(open_time)

    if as_of is not None:
        _require_aware(as_of)
    available_at = (
        as_of.astimezone(UTC) if as_of is not None else max(bar_close_time(bar) for bar in ordered)
    )
    _require_aware(available_at)
    if target.seconds == source.seconds:
        return tuple(bar for bar in ordered if bar_close_time(bar) <= available_at)

    grouped: dict[datetime, list[Bar]] = {}
    for bar in ordered:
        if bar_close_time(bar) > available_at:
            continue
        grouped.setdefault(target.floor(bar.timestamp), []).append(bar)

    expected_count = target.seconds // source.seconds
    completed: list[Bar] = []
    for bucket_open in sorted(grouped):
        bucket_close = target.close_time(bucket_open)
        if bucket_close > available_at:
            continue
        source_bars = grouped[bucket_open]
        expected_opens = {
            bucket_open + timedelta(seconds=index * source.seconds)
            for index in range(expected_count)
        }
        if {bar.timestamp.astimezone(UTC) for bar in source_bars} != expected_opens:
            continue
        source_bars.sort(key=lambda item: item.timestamp)
        completed.append(
            Bar(
                symbol=symbol,
                timeframe=target.value,
                timestamp=bucket_open,
                open=source_bars[0].open,
                high=max(item.high for item in source_bars),
                low=min(item.low for item in source_bars),
                close=source_bars[-1].close,
                volume=sum(item.volume for item in source_bars),
            )
        )
    return tuple(completed)


@dataclass(frozen=True, slots=True)
class CompletedBarHistory:
    """Immutable as-of view used by a Strategy during one replay step."""

    _source_bars: tuple[Bar, ...] = ()

    def __post_init__(self) -> None:
        if not self._source_bars:
            return
        first = self._source_bars[0]
        previous: datetime | None = None
        for bar in self._source_bars:
            if bar.symbol != first.symbol or bar.timeframe != first.timeframe:
                raise ValueError("completed history requires one symbol and one source timeframe")
            if previous is not None and bar.timestamp <= previous:
                raise ValueError("completed history timestamps must be strictly increasing")
            bar_close_time(bar)
            previous = bar.timestamp

    @property
    def symbol(self) -> str | None:
        return self._source_bars[0].symbol if self._source_bars else None

    @property
    def source_timeframe(self) -> str | None:
        return self._source_bars[0].timeframe if self._source_bars else None

    @property
    def as_of(self) -> datetime | None:
        return bar_close_time(self._source_bars[-1]) if self._source_bars else None

    def bars(self, timeframe: str, limit: int | None = None) -> tuple[Bar, ...]:
        if limit is not None and limit < 1:
            raise ValueError("history limit must be positive")
        result = resample_completed(self._source_bars, timeframe, as_of=self.as_of)
        return result[-limit:] if limit is not None else result


def _require_aware(timestamp: datetime) -> None:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
