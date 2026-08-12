from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from math import sqrt

import numpy as np

from quantcanvas.core import Bar, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

MULTI_TREND_VOL_TARGET_DESCRIPTOR = StrategyDescriptor(
    id="multi-trend-vol-target",
    name="多周期趋势波动率配置",
    description="以四组趋势投票决定 BTC 暴露，并按已实现波动率缩放仓位，未配置部分持有现金。",
    version="1.0.0",
    source="Time-series momentum and volatility-targeting concepts; independently implemented",
    capabilities=(
        "ohlcv",
        "long-only",
        "trend",
        "volatility-target",
        "cash-allocation",
        "no-lookahead",
    ),
    parameters=(
        StrategyParameter("trend_fast", "快速趋势周期", "integer", 12, 2, 500, 1),
        StrategyParameter("trend_medium", "中速趋势周期", "integer", 48, 3, 500, 1),
        StrategyParameter("trend_slow", "慢速趋势周期", "integer", 120, 4, 1000, 1),
        StrategyParameter("trend_long", "长期趋势周期", "integer", 240, 5, 2000, 1),
        StrategyParameter("volatility_window", "波动率窗口", "integer", 168, 2, 2000, 1),
        StrategyParameter("target_volatility", "目标年化波动率", "number", 0.1, 0.01, 1, 0.01),
        StrategyParameter("rebalance_bars", "调仓间隔 K 线", "integer", 72, 1, 720, 1),
        StrategyParameter("minimum_trend_votes", "最低趋势票数", "integer", 4, 1, 4, 1),
    ),
)


@dataclass(slots=True)
class MultiTrendVolTargetStrategy:
    trend_fast: int = 12
    trend_medium: int = 48
    trend_slow: int = 120
    trend_long: int = 240
    volatility_window: int = 168
    target_volatility: float = 0.1
    rebalance_bars: int = 72
    minimum_trend_votes: int = 4
    name: str = "multi-trend-vol-target"
    descriptor: StrategyDescriptor = field(default=MULTI_TREND_VOL_TARGET_DESCRIPTOR, init=False)
    _closes: deque[float] = field(default_factory=deque, init=False, repr=False)
    _bars_since_rebalance: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        periods = (self.trend_fast, self.trend_medium, self.trend_slow, self.trend_long)
        if tuple(sorted(periods)) != periods or len(set(periods)) != len(periods):
            raise ValueError("trend periods must be strictly increasing")
        if self.volatility_window < 2 or self.target_volatility <= 0:
            raise ValueError("volatility settings must be positive")
        if self.rebalance_bars < 1:
            raise ValueError("rebalance interval must be positive")
        if not 1 <= self.minimum_trend_votes <= 4:
            raise ValueError("minimum trend votes must be between one and four")

    def on_start(self) -> None:
        self._closes.clear()
        self._bars_since_rebalance = 0

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._closes.append(bar.close)
        maximum = max(self.trend_long, self.volatility_window + 1)
        if len(self._closes) > maximum:
            self._closes.popleft()
        if len(self._closes) < maximum:
            return []
        if self._bars_since_rebalance:
            self._bars_since_rebalance = (self._bars_since_rebalance + 1) % self.rebalance_bars
            return []
        self._bars_since_rebalance = 1 % self.rebalance_bars

        values = np.asarray(self._closes, dtype=np.float64)
        votes = sum(bar.close > float(values[-period:].mean()) for period in self._periods())
        vote = votes / 4 if votes >= self.minimum_trend_votes else 0.0
        returns = np.diff(np.log(values[-(self.volatility_window + 1) :]))
        realized_volatility = float(returns.std(ddof=1)) * sqrt(24 * 365)
        volatility_weight = 1.0
        if realized_volatility > 1e-12:
            volatility_weight = min(self.target_volatility / realized_volatility, 1.0)
        target = vote * volatility_weight
        return [
            TradeIntent(
                bar.symbol,
                TradeAction.TARGET_POSITION,
                reason=f"trend vote {vote:.2f}, realized vol {realized_volatility:.3f}",
                target_fraction=target,
            )
        ]

    def _periods(self) -> tuple[int, int, int, int]:
        return self.trend_fast, self.trend_medium, self.trend_slow, self.trend_long

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()
