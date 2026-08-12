from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

SMA_CROSS_DESCRIPTOR = StrategyDescriptor(
    id="sma-cross",
    name="SMA 双均线趋势",
    description="教学示例：快速与慢速简单移动平均线交叉；无 bracket，不建议直接用于 Paper。",
    version="1.0.0",
    source="QuantCanvas built-in; conventional moving-average crossover",
    capabilities=("ohlcv", "long-only", "trend", "example"),
    parameters=(
        StrategyParameter("fast_period", "快速均线", "integer", 10, 2, 200, 1),
        StrategyParameter("slow_period", "慢速均线", "integer", 30, 3, 500, 1),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)


@dataclass(slots=True)
class SmaCrossStrategy:
    fast_period: int = 10
    slow_period: int = 30
    order_quantity: float = 1.0
    name: str = "sma-cross"
    descriptor: StrategyDescriptor = field(default=SMA_CROSS_DESCRIPTOR, init=False)
    _closes: deque[float] = field(default_factory=deque, init=False, repr=False)
    _previous_relation: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.fast_period <= 0 or self.fast_period >= self.slow_period:
            raise ValueError("periods must satisfy 0 < fast_period < slow_period")
        if self.order_quantity <= 0:
            raise ValueError("order_quantity must be positive")

    def on_start(self) -> None:
        self._closes.clear()
        self._previous_relation = None

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._closes.append(bar.close)
        if len(self._closes) > self.slow_period:
            self._closes.popleft()
        if len(self._closes) < self.slow_period:
            return []

        closes = tuple(self._closes)
        fast = sum(closes[-self.fast_period :]) / self.fast_period
        slow = sum(closes) / self.slow_period
        relation = 1 if fast > slow else -1 if fast < slow else 0
        previous = self._previous_relation
        if relation != 0:
            self._previous_relation = relation

        if previous is None or previous == relation or relation == 0:
            return []
        if relation > 0 and context.position_quantity <= 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    self.order_quantity,
                    "fast SMA crossed up",
                )
            ]
        if relation < 0 and context.position_quantity > 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.EXIT,
                    None,
                    "fast SMA crossed down",
                )
            ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
