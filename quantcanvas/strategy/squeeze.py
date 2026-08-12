from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

BB_KELTNER_SQUEEZE_DESCRIPTOR = StrategyDescriptor(
    id="bb-keltner-squeeze",
    name="BB-Keltner 波动率挤压",
    description=(
        "布林带收进 Keltner 通道时记录波动率压缩；压缩释放并突破布林带时入场，"
        "回到布林中轨退出。"
    ),
    version="1.0.0",
    source=(
        "Rule inspired by FMZ BB-Keltner Squeeze; independently implemented "
        "with TA-Lib and completed OHLC bars"
    ),
    capabilities=("ohlcv", "long-short", "volatility", "talib", "bracket", "no-lookahead"),
    parameters=(
        StrategyParameter("bb_period", "布林周期", "integer", 20, 5, 200, 1),
        StrategyParameter("bb_deviation", "布林标准差", "number", 2.0, 0.5, 5, 0.1),
        StrategyParameter("kc_period", "Keltner 中轨周期", "integer", 20, 5, 200, 1),
        StrategyParameter("atr_period", "ATR 周期", "integer", 14, 2, 100, 1),
        StrategyParameter("kc_atr", "Keltner ATR 倍数", "number", 1.5, 0.1, 10, 0.1),
        StrategyParameter("stop_atr", "止损 ATR 倍数", "number", 1.5, 0.1, 10, 0.1),
        StrategyParameter("target_atr", "止盈 ATR 倍数", "number", 3.0, 0.1, 20, 0.1),
        StrategyParameter("enable_short", "允许做空", "boolean", True),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
    ),
)


@dataclass(slots=True)
class BbKeltnerSqueezeStrategy:
    bb_period: int = 20
    bb_deviation: float = 2.0
    kc_period: int = 20
    atr_period: int = 14
    kc_atr: float = 1.5
    stop_atr: float = 1.5
    target_atr: float = 3.0
    enable_short: bool = True
    order_quantity: float = 0.1
    name: str = "bb-keltner-squeeze"
    descriptor: StrategyDescriptor = field(default=BB_KELTNER_SQUEEZE_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _squeeze_seen: bool = field(default=False, init=False, repr=False)
    _annotations: list[StrategyAnnotation] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        periods = (self.bb_period, self.kc_period, self.atr_period)
        multipliers = (self.bb_deviation, self.kc_atr, self.stop_atr, self.target_atr)
        if min(periods) < 2 or min(multipliers) <= 0 or self.order_quantity <= 0:
            raise ValueError("squeeze periods, multipliers and quantity must be positive")

    def on_start(self) -> None:
        self._bars.clear()
        self._squeeze_seen = False
        self._annotations.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._bars.append(bar)
        required = max(self.bb_period, self.kc_period, self.atr_period) + 2
        if len(self._bars) > required:
            self._bars.popleft()
        if len(self._bars) < required:
            return []
        values = tuple(self._bars)
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        upper, middle, lower = talib.BBANDS(
            closes,
            timeperiod=self.bb_period,
            nbdevup=self.bb_deviation,
            nbdevdn=self.bb_deviation,
            matype=0,
        )
        kc_middle = talib.EMA(closes, timeperiod=self.kc_period)
        atr_values = talib.ATR(highs, lows, closes, timeperiod=self.atr_period)
        numbers = (upper[-1], middle[-1], lower[-1], kc_middle[-1], atr_values[-1])
        if any(np.isnan(item) for item in numbers):
            return []
        bb_upper, bb_middle, bb_lower, kc_mid, atr = (float(item) for item in numbers)
        squeeze = bb_upper < kc_mid + atr * self.kc_atr and bb_lower > kc_mid - atr * self.kc_atr
        if squeeze:
            if not self._squeeze_seen:
                self._annotations.append(
                    StrategyAnnotation(
                        int(bar.timestamp.timestamp() * 1000),
                        "volatility-squeeze",
                        "neutral",
                        bb_lower,
                        bb_upper,
                        "BB inside Keltner",
                    )
                )
            self._squeeze_seen = True
            return []

        released = self._squeeze_seen
        if released:
            self._squeeze_seen = False
        if context.position_quantity > 0 and bar.close < bb_middle:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close below BB middle")]
        if context.position_quantity < 0 and bar.close > bb_middle:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="close above BB middle")]
        if not released or atr <= 0:
            return []
        if bar.close > bb_upper and context.position_quantity == 0:
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    self.order_quantity,
                    "bullish BB-Keltner squeeze release",
                    bar.close - atr * self.stop_atr,
                    bar.close + atr * self.target_atr,
                )
            ]
        if (
            self.enable_short
            and bar.close < bb_lower
            and context.position_quantity == 0
            and bar.close - atr * self.target_atr > 0
        ):
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_SHORT,
                    self.order_quantity,
                    "bearish BB-Keltner squeeze release",
                    bar.close + atr * self.stop_atr,
                    bar.close - atr * self.target_atr,
                )
            ]
        return []

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return tuple(self._annotations)
