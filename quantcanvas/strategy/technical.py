from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

CHANNEL_BREAKOUT_DESCRIPTOR = StrategyDescriptor(
    id="channel-breakout",
    name="高低价通道突破",
    description="收盘突破此前 N 根 K 线最高价时做多，跌破此前最低价时退出。",
    version="1.0.0",
    source="Rule inspired by FMZ 5-day high/low breakout; independently implemented",
    capabilities=("ohlcv", "long-only", "breakout"),
    parameters=(
        StrategyParameter("lookback", "通道周期", "integer", 20, 2, 300, 1),
        StrategyParameter("breakout_buffer", "突破缓冲比例", "number", 0.003, 0, 0.1, 0.001),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)

ADX_RSI_DESCRIPTOR = StrategyDescriptor(
    id="adx-rsi",
    name="ADX + RSI 趋势回撤",
    description="ADX 确认趋势强度后，在 RSI 超卖时做多；RSI 超买或趋势减弱时退出。",
    version="1.0.0",
    source="Rule inspired by FMZ ADX-RSI strategy; independently implemented with TA-Lib",
    capabilities=("ohlcv", "long-only", "trend", "mean-reversion", "talib"),
    parameters=(
        StrategyParameter("rsi_period", "RSI 周期", "integer", 7, 2, 100, 1),
        StrategyParameter("adx_period", "ADX 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("rsi_low", "RSI 买入阈值", "number", 30, 1, 49, 1),
        StrategyParameter("rsi_high", "RSI 退出阈值", "number", 70, 51, 99, 1),
        StrategyParameter("adx_threshold", "ADX 趋势阈值", "number", 30, 1, 99, 1),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)


@dataclass(slots=True)
class ChannelBreakoutStrategy:
    lookback: int = 20
    breakout_buffer: float = 0.003
    order_quantity: float = 0.1
    name: str = "channel-breakout"
    descriptor: StrategyDescriptor = field(default=CHANNEL_BREAKOUT_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _annotations: list[StrategyAnnotation] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.lookback < 2 or self.breakout_buffer < 0 or self.order_quantity <= 0:
            raise ValueError("invalid channel breakout parameters")

    def on_start(self) -> None:
        self._bars.clear()
        self._annotations.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        signal: list[TradeIntent] = []
        if len(self._bars) == self.lookback:
            upper = max(item.high for item in self._bars)
            lower = min(item.low for item in self._bars)
            timestamp = int(bar.timestamp.timestamp() * 1000)
            if bar.close > upper * (1 + self.breakout_buffer) and context.position_quantity <= 0:
                self._annotations.append(
                    StrategyAnnotation(timestamp, "bos", "bullish", upper, label="Channel breakout")
                )
                signal = [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.ENTER_LONG,
                        self.order_quantity,
                        "channel breakout",
                    )
                ]
            elif bar.close < lower and context.position_quantity > 0:
                self._annotations.append(
                    StrategyAnnotation(timestamp, "bos", "bearish", lower, label="Channel exit")
                )
                signal = [TradeIntent(bar.symbol, TradeAction.EXIT, reason="channel exit")]
        self._bars.append(bar)
        if len(self._bars) > self.lookback:
            self._bars.popleft()
        return signal

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return tuple(self._annotations)


@dataclass(slots=True)
class AdxRsiStrategy:
    rsi_period: int = 7
    adx_period: int = 14
    rsi_low: float = 30
    rsi_high: float = 70
    adx_threshold: float = 30
    order_quantity: float = 0.1
    name: str = "adx-rsi"
    descriptor: StrategyDescriptor = field(default=ADX_RSI_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)

    def __post_init__(self) -> None:
        if not 0 < self.rsi_low < self.rsi_high < 100:
            raise ValueError("RSI thresholds must satisfy 0 < low < high < 100")
        if min(self.rsi_period, self.adx_period) < 2 or self.order_quantity <= 0:
            raise ValueError("invalid ADX-RSI parameters")

    def on_start(self) -> None:
        self._bars.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(self.rsi_period, self.adx_period * 2) + 3
        if len(self._bars) > required:
            self._bars.popleft()
        if len(self._bars) < required:
            return []
        bars = tuple(self._bars)
        highs = np.asarray([item.high for item in bars], dtype=np.float64)
        lows = np.asarray([item.low for item in bars], dtype=np.float64)
        closes = np.asarray([item.close for item in bars], dtype=np.float64)
        rsi = float(talib.RSI(closes, timeperiod=self.rsi_period)[-1])
        adx = float(talib.ADX(highs, lows, closes, timeperiod=self.adx_period)[-1])
        if np.isnan(rsi) or np.isnan(adx):
            return []
        if adx >= self.adx_threshold and rsi <= self.rsi_low and context.position_quantity <= 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    self.order_quantity,
                    "ADX trend + RSI pullback",
                )
            ]
        if context.position_quantity > 0 and (rsi >= self.rsi_high or adx < self.adx_threshold):
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="ADX-RSI exit")]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
