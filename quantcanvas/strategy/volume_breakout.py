from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

OBV_RSI_BREAKOUT_DESCRIPTOR = StrategyDescriptor(
    id="obv-rsi-breakout",
    name="OBV-RSI 成交量突破",
    description=(
        "收盘突破前序 Donchian 通道后，以 OBV 相对 EMA 和 RSI 中轴确认成交量与动量，"
        "使用 ATR bracket；普通 OHLCV 成交量不宣称为订单流。"
    ),
    version="1.0.0",
    source=(
        "Volume-confirmed breakout concept inspired by FMZ strategy catalogue; "
        "independently implemented with TA-Lib and completed OHLCV bars"
    ),
    capabilities=(
        "ohlcv",
        "volume",
        "long-short",
        "breakout",
        "talib",
        "bracket",
        "risk-sized",
        "no-lookahead",
    ),
    parameters=(
        StrategyParameter("lookback", "突破通道周期", "integer", 20, 3, 300, 1),
        StrategyParameter("obv_ema_period", "OBV EMA 周期", "integer", 21, 2, 200, 1),
        StrategyParameter("rsi_period", "RSI 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("rsi_long", "多头 RSI 下限", "number", 55, 50, 90, 1),
        StrategyParameter("rsi_short", "空头 RSI 上限", "number", 45, 10, 50, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("stop_atr", "止损 ATR 倍数", "number", 1.5, 0.1, 10, 0.1),
        StrategyParameter("target_atr", "止盈 ATR 倍数", "number", 3.0, 0.1, 20, 0.1),
        StrategyParameter("enable_short", "允许做空", "boolean", True),
        StrategyParameter("risk_sizing", "按账户风险定仓", "boolean", True),
        StrategyParameter(
            "order_quantity", "固定交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)


@dataclass(slots=True)
class ObvRsiBreakoutStrategy:
    lookback: int = 20
    obv_ema_period: int = 21
    rsi_period: int = 14
    rsi_long: float = 55
    rsi_short: float = 45
    atr_period: int = 14
    stop_atr: float = 1.5
    target_atr: float = 3.0
    enable_short: bool = True
    risk_sizing: bool = True
    order_quantity: float = 0.1
    name: str = "obv-rsi-breakout"
    descriptor: StrategyDescriptor = field(default=OBV_RSI_BREAKOUT_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _annotations: list[StrategyAnnotation] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        periods = (self.lookback, self.obv_ema_period, self.rsi_period, self.atr_period)
        if min(periods) < 2 or min(self.stop_atr, self.target_atr, self.order_quantity) <= 0:
            raise ValueError("volume breakout periods, ATR multiples and quantity must be positive")
        if not self.rsi_short < 50 < self.rsi_long:
            raise ValueError("RSI thresholds must satisfy rsi_short < 50 < rsi_long")

    def on_start(self) -> None:
        self._bars.clear()
        self._annotations.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(
            self.lookback + 1,
            self.obv_ema_period + 2,
            self.rsi_period + 2,
            self.atr_period + 2,
        )
        if len(self._bars) > required:
            self._bars.popleft()
        if len(self._bars) < required:
            return []
        values = tuple(self._bars)
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        volumes = np.asarray([item.volume for item in values], dtype=np.float64)
        if bar.volume <= 0 or not np.any(volumes > 0):
            return []
        obv = talib.OBV(closes, volumes)
        obv_ema = talib.EMA(obv, timeperiod=self.obv_ema_period)
        rsi = talib.RSI(closes, timeperiod=self.rsi_period)
        atr = talib.ATR(highs, lows, closes, timeperiod=self.atr_period)
        indicators = (obv[-1], obv_ema[-1], rsi[-1], atr[-1])
        if any(np.isnan(item) for item in indicators) or atr[-1] <= 0:
            return []
        channel = values[-self.lookback - 1 : -1]
        prior_high = max(item.high for item in channel)
        prior_low = min(item.low for item in channel)
        current_atr = float(atr[-1])
        current_rsi = float(rsi[-1])

        if context.position_quantity > 0 and current_rsi < 50:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="RSI lost bullish midpoint")]
        if context.position_quantity < 0 and current_rsi > 50:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="RSI lost bearish midpoint")]
        quantity = None if self.risk_sizing else self.order_quantity
        if (
            context.position_quantity == 0
            and bar.close > prior_high
            and obv[-1] > obv_ema[-1]
            and current_rsi >= self.rsi_long
        ):
            self._add(bar, "bullish", prior_high, "OBV-confirmed channel breakout")
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    quantity,
                    "OBV + RSI bullish breakout",
                    bar.close - current_atr * self.stop_atr,
                    bar.close + current_atr * self.target_atr,
                )
            ]
        short_target = bar.close - current_atr * self.target_atr
        if (
            self.enable_short
            and context.position_quantity == 0
            and bar.close < prior_low
            and obv[-1] < obv_ema[-1]
            and current_rsi <= self.rsi_short
            and short_target > 0
        ):
            self._add(bar, "bearish", prior_low, "OBV-confirmed channel breakdown")
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_SHORT,
                    quantity,
                    "OBV + RSI bearish breakout",
                    bar.close + current_atr * self.stop_atr,
                    short_target,
                )
            ]
        return []

    def _add(self, bar: Bar, direction: str, price: float, label: str) -> None:
        self._annotations.append(
            StrategyAnnotation(
                int(bar.timestamp.timestamp() * 1000),
                "volume-breakout",
                direction,
                price,
                None,
                label,
            )
        )

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return tuple(self._annotations)
