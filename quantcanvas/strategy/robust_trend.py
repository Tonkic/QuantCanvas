from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

DONCHIAN_ATR_TREND_DESCRIPTOR = StrategyDescriptor(
    id="donchian-atr-trend",
    name="Donchian ATR 趋势",
    description="突破前序 Donchian 上轨做多，以下通道退出，并用 ATR 风险止损。",
    version="1.0.0",
    source="Independently implemented from FMZ Donchian no-repaint trend concept",
    capabilities=(
        "ohlcv",
        "long-only",
        "trend",
        "breakout",
        "talib",
        "bracket",
        "risk-sized",
        "no-lookahead",
    ),
    parameters=(
        StrategyParameter("entry_period", "入场通道周期", "integer", 55, 2, 500, 1),
        StrategyParameter("exit_period", "退出通道周期", "integer", 20, 2, 500, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 20, 2, 100, 1),
        StrategyParameter("stop_atr", "初始止损 ATR 倍数", "number", 2.0, 0.1, 10, 0.1),
    ),
)

ABRAHAM_ATR_TREND_DESCRIPTOR = StrategyDescriptor(
    id="abraham-atr-trend",
    name="Abraham ATR 动态通道",
    description="最高/最低收盘价减加平均真实波幅形成动态通道，突破后按 ATR 风险入场。",
    version="1.0.0",
    source="Independently implemented from Andrew Abraham dynamic ATR channel concept",
    capabilities=(
        "ohlcv",
        "long-only",
        "trend",
        "breakout",
        "talib",
        "bracket",
        "risk-sized",
        "no-lookahead",
    ),
    parameters=(
        StrategyParameter("channel_period", "动态通道周期", "integer", 21, 2, 300, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 21, 2, 100, 1),
        StrategyParameter("channel_atr", "通道 ATR 倍数", "number", 3.0, 0.1, 10, 0.1),
        StrategyParameter("stop_atr", "止损 ATR 倍数", "number", 2.0, 0.1, 10, 0.1),
    ),
)

SMA_ATR_TRAILING_DESCRIPTOR = StrategyDescriptor(
    id="sma-atr-trailing",
    name="SMA ATR 跟踪趋势",
    description="长周期均线金叉做多，以收盘价减 ATR 倍数形成只上移的动态止损。",
    version="1.0.0",
    source="Independently implemented from backtesting.py SMA crossover and ATR trailing concept",
    capabilities=(
        "ohlcv",
        "long-only",
        "trend",
        "talib",
        "trailing-stop",
        "bracket",
        "risk-sized",
        "no-lookahead",
    ),
    parameters=(
        StrategyParameter("fast_period", "快速 SMA", "integer", 20, 2, 300, 1),
        StrategyParameter("slow_period", "慢速 SMA", "integer", 100, 3, 600, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 100, 2, 300, 1),
        StrategyParameter("trailing_atr", "跟踪止损 ATR 倍数", "number", 2.0, 0.1, 10, 0.1),
    ),
)


@dataclass(slots=True)
class DonchianAtrTrendStrategy:
    entry_period: int = 55
    exit_period: int = 20
    atr_period: int = 20
    stop_atr: float = 2.0
    name: str = "donchian-atr-trend"
    descriptor: StrategyDescriptor = field(default=DONCHIAN_ATR_TREND_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)

    def on_start(self) -> None:
        self._bars.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        required = max(self.entry_period, self.exit_period, self.atr_period + 1)
        previous = tuple(self._bars)
        self._bars.append(bar)
        if len(self._bars) > required:
            self._bars.popleft()
        if len(previous) < required:
            return []
        highs = np.asarray([item.high for item in (*previous, bar)], dtype=np.float64)
        lows = np.asarray([item.low for item in (*previous, bar)], dtype=np.float64)
        closes = np.asarray([item.close for item in (*previous, bar)], dtype=np.float64)
        atr = float(talib.ATR(highs, lows, closes, timeperiod=self.atr_period)[-1])
        if np.isnan(atr) or atr <= 0:
            return []
        if context.position_quantity > 0 and bar.close < min(
            item.low for item in previous[-self.exit_period :]
        ):
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="Donchian lower exit")]
        if context.position_quantity == 0 and bar.close > max(
            item.high for item in previous[-self.entry_period :]
        ):
            stop = bar.close - atr * self.stop_atr
            if stop > 0:
                return [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.ENTER_LONG,
                        None,
                        "prior Donchian upper breakout",
                        stop,
                    )
                ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()


@dataclass(slots=True)
class AbrahamAtrTrendStrategy:
    channel_period: int = 21
    atr_period: int = 21
    channel_atr: float = 3.0
    stop_atr: float = 2.0
    name: str = "abraham-atr-trend"
    descriptor: StrategyDescriptor = field(default=ABRAHAM_ATR_TREND_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)

    def on_start(self) -> None:
        self._bars.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        required = max(self.channel_period, self.atr_period + 1)
        previous = tuple(self._bars)
        self._bars.append(bar)
        if len(self._bars) > required:
            self._bars.popleft()
        if len(previous) < required:
            return []
        data = (*previous, bar)
        highs = np.asarray([item.high for item in data], dtype=np.float64)
        lows = np.asarray([item.low for item in data], dtype=np.float64)
        closes = np.asarray([item.close for item in data], dtype=np.float64)
        atr = float(talib.ATR(highs, lows, closes, timeperiod=self.atr_period)[-1])
        if np.isnan(atr) or atr <= 0:
            return []
        channel = previous[-self.channel_period :]
        upper = max(item.close for item in channel) - atr * self.channel_atr
        lower = min(item.close for item in channel) + atr * self.channel_atr
        if context.position_quantity > 0 and bar.close < lower:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="Abraham lower channel")]
        if context.position_quantity == 0 and bar.close > upper:
            stop = bar.close - atr * self.stop_atr
            if stop > 0:
                return [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.ENTER_LONG,
                        None,
                        "Abraham upper channel breakout",
                        stop,
                    )
                ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()


@dataclass(slots=True)
class SmaAtrTrailingStrategy:
    fast_period: int = 20
    slow_period: int = 100
    atr_period: int = 100
    trailing_atr: float = 2.0
    name: str = "sma-atr-trailing"
    descriptor: StrategyDescriptor = field(default=SMA_ATR_TRAILING_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _previous_fast: float | None = field(default=None, init=False, repr=False)
    _previous_slow: float | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.fast_period >= self.slow_period:
            raise ValueError("fast SMA period must be shorter than slow SMA period")
        if self.trailing_atr <= 0:
            raise ValueError("trailing ATR multiplier must be positive")

    def on_start(self) -> None:
        self._bars.clear()
        self._previous_fast = None
        self._previous_slow = None

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(self.slow_period, self.atr_period + 1) + 1
        if len(self._bars) > required:
            self._bars.popleft()
        if len(self._bars) < required:
            if len(self._bars) >= self.slow_period:
                closes = np.asarray([item.close for item in self._bars], dtype=np.float64)
                self._previous_fast = float(talib.SMA(closes, timeperiod=self.fast_period)[-1])
                self._previous_slow = float(talib.SMA(closes, timeperiod=self.slow_period)[-1])
            return []
        values = tuple(self._bars)
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        fast = float(talib.SMA(closes, timeperiod=self.fast_period)[-1])
        slow = float(talib.SMA(closes, timeperiod=self.slow_period)[-1])
        atr = float(talib.ATR(highs, lows, closes, timeperiod=self.atr_period)[-1])
        if any(np.isnan(item) for item in (fast, slow, atr)) or atr <= 0:
            return []
        crossed_up = (
            self._previous_fast is not None
            and self._previous_slow is not None
            and self._previous_fast <= self._previous_slow
            and fast > slow
        )
        self._previous_fast, self._previous_slow = fast, slow
        stop = bar.close - atr * self.trailing_atr
        if context.position_quantity > 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.UPDATE_BRACKET,
                    reason="ATR trailing stop",
                    stop_loss=stop,
                )
            ]
        if crossed_up and stop > 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    None,
                    "SMA bullish crossover",
                    stop,
                )
            ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
