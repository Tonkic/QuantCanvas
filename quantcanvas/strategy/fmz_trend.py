from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

DYNAMIC_MACD_TREND_DESCRIPTOR = StrategyDescriptor(
    id="dynamic-macd-trend",
    name="MACD-ATR-EMA 动态趋势",
    description="MACD 零轴反转配合双 EMA 趋势过滤，以 Swing 和 ATR 设置保护止损。",
    version="1.0.0",
    source="Independently implemented from FMZ MACD-ATR-EMA multi-indicator concept",
    capabilities=("ohlcv", "long-short", "trend", "talib", "bracket", "risk-sized", "no-lookahead"),
    parameters=(
        StrategyParameter("macd_fast_period", "MACD 快线", "integer", 12, 2, 100, 1),
        StrategyParameter("macd_slow_period", "MACD 慢线", "integer", 26, 3, 200, 1),
        StrategyParameter("macd_signal_period", "MACD 信号线", "integer", 9, 2, 100, 1),
        StrategyParameter("fast_ema_period", "快速 EMA", "integer", 50, 2, 300, 1),
        StrategyParameter("slow_ema_period", "慢速 EMA", "integer", 200, 3, 600, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("swing_lookback", "Swing 回看", "integer", 10, 2, 100, 1),
        StrategyParameter("atr_stop_buffer", "止损 ATR 缓冲", "number", 0.5, 0.1, 10, 0.1),
        StrategyParameter("minimum_atr", "最低 ATR", "number", 0.1, 0, 1_000_000, 0.1),
        StrategyParameter("risk_sizing", "按账户风险定仓", "boolean", True),
        StrategyParameter("enable_short", "允许做空", "boolean", True),
        StrategyParameter(
            "order_quantity", "固定交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)

KELTNER_PROFIT_RUNNER_DESCRIPTOR = StrategyDescriptor(
    id="keltner-profit-runner",
    name="Keltner 突破盈利保护",
    description="成交量确认的 Keltner 上轨突破；6% 硬止损，盈利激活后沿中轨持有趋势。",
    version="1.0.0",
    source="Independently implemented from FMZ Keltner breakout and profit-runner concept",
    capabilities=("ohlcv", "volume", "long-only", "trend", "talib", "bracket", "no-lookahead"),
    parameters=(
        StrategyParameter("ema_period", "Keltner 中轨 EMA", "integer", 80, 3, 400, 1),
        StrategyParameter("range_ema_period", "波幅 EMA", "integer", 80, 3, 400, 1),
        StrategyParameter("channel_multiplier", "通道波幅倍数", "number", 3.0, 0.1, 10, 0.1),
        StrategyParameter("volume_multiplier", "成交量确认倍数", "number", 1.5, 0.1, 10, 0.1),
        StrategyParameter("hard_stop_pct", "硬止损比例", "number", 0.06, 0.001, 0.5, 0.001),
        StrategyParameter(
            "profit_activation_pct", "盈利保护激活比例", "number", 0.10, 0.001, 2, 0.01
        ),
        StrategyParameter("order_quantity", "交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01),
    ),
)


@dataclass(slots=True)
class DynamicMacdTrendStrategy:
    macd_fast_period: int = 12
    macd_slow_period: int = 26
    macd_signal_period: int = 9
    fast_ema_period: int = 50
    slow_ema_period: int = 200
    atr_period: int = 14
    swing_lookback: int = 10
    atr_stop_buffer: float = 0.5
    minimum_atr: float = 0.1
    risk_sizing: bool = True
    enable_short: bool = True
    order_quantity: float = 0.1
    name: str = "dynamic-macd-trend"
    descriptor: StrategyDescriptor = field(default=DYNAMIC_MACD_TREND_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _annotations: list[StrategyAnnotation] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.macd_fast_period >= self.macd_slow_period:
            raise ValueError("MACD fast period must be shorter than slow period")
        if self.fast_ema_period >= self.slow_ema_period:
            raise ValueError("fast EMA period must be shorter than slow EMA period")
        if min(self.atr_stop_buffer, self.order_quantity) <= 0 or self.minimum_atr < 0:
            raise ValueError("trend strategy multipliers and quantity must be positive")

    def on_start(self) -> None:
        self._bars.clear()
        self._annotations.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(
            self.macd_slow_period + self.macd_signal_period + 2,
            self.slow_ema_period + 2,
            self.atr_period + 2,
            self.swing_lookback + 2,
        )
        if len(self._bars) > required:
            self._bars.popleft()
        if len(self._bars) < required:
            return []
        values = tuple(self._bars)
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        macd, signal, _ = talib.MACD(
            closes,
            fastperiod=self.macd_fast_period,
            slowperiod=self.macd_slow_period,
            signalperiod=self.macd_signal_period,
        )
        fast_ema = talib.EMA(closes, timeperiod=self.fast_ema_period)
        slow_ema = talib.EMA(closes, timeperiod=self.slow_ema_period)
        atr_values = talib.ATR(highs, lows, closes, timeperiod=self.atr_period)
        numbers = (
            macd[-2],
            macd[-1],
            signal[-2],
            signal[-1],
            fast_ema[-1],
            slow_ema[-1],
            atr_values[-1],
        )
        if any(np.isnan(item) for item in numbers):
            return []
        previous_macd, current_macd, previous_signal, current_signal, fast, slow, atr = map(
            float, numbers
        )
        if context.position_quantity > 0 and bar.close < fast:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close below fast EMA")]
        if context.position_quantity < 0 and bar.close > fast:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close above fast EMA")]
        if context.position_quantity != 0 or atr < self.minimum_atr:
            return []
        quantity = None if self.risk_sizing else self.order_quantity
        crossed_up = previous_macd <= previous_signal and current_macd > current_signal
        crossed_down = previous_macd >= previous_signal and current_macd < current_signal
        if (
            crossed_up
            and current_macd < 0
            and current_signal < 0
            and bar.close > fast
            and bar.close > slow
        ):
            swing = min(item.low for item in values[-self.swing_lookback :])
            stop = swing - atr * self.atr_stop_buffer
            if stop > 0:
                return [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.ENTER_LONG,
                        quantity,
                        "MACD bullish reversal above EMA trend",
                        stop,
                    )
                ]
        if (
            self.enable_short
            and crossed_down
            and current_macd > 0
            and current_signal > 0
            and bar.close < fast
            and bar.close < slow
        ):
            swing = max(item.high for item in values[-self.swing_lookback :])
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_SHORT,
                    quantity,
                    "MACD bearish reversal below EMA trend",
                    swing + atr * self.atr_stop_buffer,
                )
            ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return tuple(self._annotations)


@dataclass(slots=True)
class KeltnerProfitRunnerStrategy:
    ema_period: int = 80
    range_ema_period: int = 80
    channel_multiplier: float = 3.0
    volume_multiplier: float = 1.5
    hard_stop_pct: float = 0.06
    profit_activation_pct: float = 0.10
    order_quantity: float = 0.1
    name: str = "keltner-profit-runner"
    descriptor: StrategyDescriptor = field(default=KELTNER_PROFIT_RUNNER_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _entry_price: float | None = field(default=None, init=False, repr=False)
    _profit_active: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if min(self.ema_period, self.range_ema_period) < 2:
            raise ValueError("Keltner periods must be at least two")
        if (
            min(
                self.channel_multiplier,
                self.volume_multiplier,
                self.hard_stop_pct,
                self.profit_activation_pct,
                self.order_quantity,
            )
            <= 0
        ):
            raise ValueError("Keltner parameters must be positive")

    def on_start(self) -> None:
        self._bars.clear()
        self._entry_price = None
        self._profit_active = False

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(self.ema_period, self.range_ema_period) + 4
        if len(self._bars) > max(required, 26):
            self._bars.popleft()
        if context.position_quantity == 0 and self._entry_price is not None:
            self._entry_price = None
            self._profit_active = False
        if len(self._bars) < required:
            return []
        values = tuple(self._bars)
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        true_ranges = talib.TRANGE(highs, lows, closes)
        middle_values = talib.EMA(closes, timeperiod=self.ema_period)
        range_values = talib.EMA(true_ranges, timeperiod=self.range_ema_period)
        middle, average_range = float(middle_values[-1]), float(range_values[-1])
        if np.isnan(middle) or np.isnan(average_range):
            return []
        if context.position_quantity > 0:
            if self._entry_price is None:
                self._entry_price = bar.close
            self._profit_active = self._profit_active or bar.close >= self._entry_price * (
                1 + self.profit_activation_pct
            )
            if not self._profit_active and bar.close < middle:
                return [
                    TradeIntent(bar.symbol, TradeAction.EXIT, reason="close below Keltner middle")
                ]
            if self._profit_active and len(values) >= 25 and bar.close <= values[-25].close * 0.90:
                return [
                    TradeIntent(
                        bar.symbol,
                        TradeAction.EXIT,
                        reason="24-hour drawdown after profit activation",
                    )
                ]
            return []
        upper = middle + average_range * self.channel_multiplier
        recent_volume = values[-1].volume + values[-2].volume
        baseline_volume = values[-4].volume + values[-5].volume
        if (
            bar.close > upper
            and baseline_volume > 0
            and recent_volume > baseline_volume * self.volume_multiplier
        ):
            self._entry_price = bar.close
            self._profit_active = False
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    self.order_quantity,
                    "volume-confirmed Keltner breakout",
                    bar.close * (1 - self.hard_stop_pct),
                )
            ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
