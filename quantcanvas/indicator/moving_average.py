from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from .base import IndicatorMetadata, IndicatorResult


def sma(values: Sequence[float], period: int) -> tuple[float | None, ...]:
    if period <= 0:
        raise ValueError("period must be positive")
    window: deque[float] = deque()
    total = 0.0
    result: list[float | None] = []
    for value in values:
        window.append(float(value))
        total += value
        if len(window) > period:
            total -= window.popleft()
        result.append(total / period if len(window) == period else None)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class SimpleMovingAverage:
    period: int = 20
    metadata = IndicatorMetadata("sma", "Simple Moving Average", ("close",), ("value",))

    def compute(self, values: Sequence[float]) -> IndicatorResult:
        return IndicatorResult(sma(values, self.period))
