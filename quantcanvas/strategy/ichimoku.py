from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

ICHIMOKU_DESCRIPTOR = StrategyDescriptor(
    id="ichimoku-cloud",
    name="一目均衡云趋势",
    description=(
        "转换线/基准线交叉并由已形成云层确认方向；信号在收盘确认，"
        "下一根 K 线开盘成交，并用 ATR 设置保护区间。"
    ),
    version="1.0.0",
    source=(
        "Rule inspired by FMZ BVs Ichimoku Cloud All Signals; independently "
        "implemented with completed OHLC bars"
    ),
    capabilities=("ohlcv", "long-short", "trend", "bracket", "no-lookahead"),
    parameters=(
        StrategyParameter("conversion_period", "转换线周期", "integer", 9, 2, 100, 1),
        StrategyParameter("base_period", "基准线周期", "integer", 26, 3, 200, 1),
        StrategyParameter("span_b_period", "先行带 B 周期", "integer", 52, 4, 400, 1),
        StrategyParameter("displacement", "云层位移", "integer", 26, 1, 200, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("stop_atr", "止损 ATR 倍数", "number", 1.5, 0.1, 10, 0.1),
        StrategyParameter("target_atr", "止盈 ATR 倍数", "number", 3.0, 0.1, 20, 0.1),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)


def _midpoint(bars: tuple[Bar, ...], period: int) -> float:
    window = bars[-period:]
    return (max(item.high for item in window) + min(item.low for item in window)) / 2


@dataclass(slots=True)
class IchimokuCloudStrategy:
    conversion_period: int = 9
    base_period: int = 26
    span_b_period: int = 52
    displacement: int = 26
    atr_period: int = 14
    stop_atr: float = 1.5
    target_atr: float = 3.0
    order_quantity: float = 0.1
    name: str = "ichimoku-cloud"
    descriptor: StrategyDescriptor = field(default=ICHIMOKU_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _spans: deque[tuple[float, float]] = field(default_factory=deque, init=False, repr=False)
    _previous_relation: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not 1 < self.conversion_period < self.base_period < self.span_b_period:
            raise ValueError(
                "periods must satisfy 1 < conversion_period < base_period < span_b_period"
            )
        if min(self.displacement, self.atr_period) < 1:
            raise ValueError("displacement and ATR period must be positive")
        if min(self.stop_atr, self.target_atr, self.order_quantity) <= 0:
            raise ValueError("ATR multipliers and order quantity must be positive")

    def on_start(self) -> None:
        self._bars.clear()
        self._spans.clear()
        self._previous_relation = None

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required_bars = max(self.span_b_period, self.atr_period + 1)
        maximum_bars = required_bars + self.displacement + 2
        if len(self._bars) > maximum_bars:
            self._bars.popleft()
        bars = tuple(self._bars)
        if len(bars) < self.span_b_period:
            return []

        conversion = _midpoint(bars, self.conversion_period)
        base = _midpoint(bars, self.base_period)
        self._spans.append(((conversion + base) / 2, _midpoint(bars, self.span_b_period)))
        if len(self._spans) > self.displacement + 1:
            self._spans.popleft()
        relation = 1 if conversion > base else -1 if conversion < base else 0
        previous = self._previous_relation
        if relation:
            self._previous_relation = relation
        if len(self._spans) <= self.displacement or previous is None or not relation:
            return []

        span_a, span_b = self._spans[0]
        cloud_top, cloud_bottom = max(span_a, span_b), min(span_a, span_b)
        crossed_up = previous < 0 < relation
        crossed_down = previous > 0 > relation
        atr = self._atr(bars)
        if atr is None:
            return []

        if crossed_up and bar.close > cloud_top:
            if context.position_quantity < 0:
                return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="bullish cloud reversal")]
            if context.position_quantity == 0:
                return [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.ENTER_LONG,
                        self.order_quantity,
                        "bullish Ichimoku cloud confirmation",
                        stop_loss=bar.close - atr * self.stop_atr,
                        take_profit=bar.close + atr * self.target_atr,
                    )
                ]
        if crossed_down and bar.close < cloud_bottom:
            if context.position_quantity > 0:
                return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="bearish cloud reversal")]
            if context.position_quantity == 0:
                stop = bar.close + atr * self.stop_atr
                target = bar.close - atr * self.target_atr
                if target > 0:
                    return [
                        TradeIntent(
                            bar.symbol,
                            TradeAction.ENTER_SHORT,
                            self.order_quantity,
                            "bearish Ichimoku cloud confirmation",
                            stop_loss=stop,
                            take_profit=target,
                        )
                    ]
        if context.position_quantity > 0 and bar.close < cloud_bottom:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close below cloud")]
        if context.position_quantity < 0 and bar.close > cloud_top:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close above cloud")]
        return []

    def _atr(self, bars: tuple[Bar, ...]) -> float | None:
        if len(bars) < self.atr_period + 1:
            return None
        ranges = []
        window = bars[-(self.atr_period + 1) :]
        for previous, current in zip(window[:-1], window[1:], strict=True):
            ranges.append(
                max(
                    current.high - current.low,
                    abs(current.high - previous.close),
                    abs(current.low - previous.close),
                )
            )
        value = sum(ranges) / len(ranges)
        return value if value > 0 else None

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
