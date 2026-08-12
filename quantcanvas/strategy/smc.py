from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
import talib

from quantcanvas.core import Bar, Timeframe, TradeAction, TradeIntent

from .base import StrategyAnnotation, StrategyContext, StrategyDescriptor, StrategyParameter

SMC_STRUCTURE_DESCRIPTOR = StrategyDescriptor(
    id="smc-structure",
    name="SMC 结构与流动性",
    description=(
        "客观化识别 Swing、BOS/CHoCH、流动性扫掠和 FVG；扫掠后发生同向结构突破才产生信号。"
    ),
    version="0.5.0",
    source="Tangly SMC article + local ICT/SMC notes; independently implemented",
    capabilities=(
        "ohlcv",
        "long-short",
        "market-structure",
        "fvg",
        "liquidity",
        "bracket",
        "risk-sized",
        "incremental-multi-timeframe",
        "order-block",
        "breaker",
        "premium-discount",
    ),
    parameters=(
        StrategyParameter("swing_length", "Swing 确认长度", "integer", 3, 1, 20, 1),
        StrategyParameter("setup_window", "扫掠有效 K 线数", "integer", 12, 1, 100, 1),
        StrategyParameter("atr_period", "位移 ATR 周期", "integer", 14, 2, 100, 1),
        StrategyParameter(
            "displacement_atr",
            "位移实体 ATR 倍数",
            "number",
            0.8,
            0.1,
            5,
            0.1,
            description="仅严格订单块回测模式使用；突破 K 线实体必须达到该 ATR 倍数。",
        ),
        StrategyParameter(
            "order_quantity", "每次交易数量", "number", 0.1, 0.000001, 1_000_000, 0.01
        ),
        StrategyParameter("require_fvg", "要求同时出现 FVG", "boolean", False),
        StrategyParameter("risk_sizing", "按账户风险定仓", "boolean", True),
        StrategyParameter("risk_reward", "目标盈亏比 R", "number", 2.0, 0.5, 10, 0.25),
        StrategyParameter("enable_short", "允许做空", "boolean", True),
        StrategyParameter(
            "entry_mode",
            "入场模式",
            "choice",
            "structure-break",
            description="结构突破立即确认，或等待合格订单块回测后确认。",
            choices=("structure-break", "order-block-retest"),
        ),
        StrategyParameter(
            "require_value_zone",
            "要求折价/溢价区",
            "boolean",
            False,
            description="多头只在最近结构中点下方、空头只在中点上方确认回测。",
        ),
        StrategyParameter(
            "minimum_pullbacks",
            "OB 回测前最少确认回撤",
            "integer",
            0,
            0,
            4,
            1,
            description=(
                "仅订单块回测模式使用；多头统计 OB 创建后的已确认 Swing Low，空头统计 "
                "Swing High。设为 2 对应 ICT 笔记中的右侧流动性严格过滤。"
            ),
        ),
        StrategyParameter(
            "higher_timeframe",
            "高周期方向过滤",
            "choice",
            "off",
            description="仅使用已经闭合的高周期 K 线；off 表示不启用。",
            choices=("off", "5m", "15m", "1h", "4h", "1d"),
        ),
    ),
)


@dataclass(slots=True)
class _OrderBlock:
    direction: int
    low: float
    high: float
    created_index: int
    active: bool = True


@dataclass(slots=True)
class _PendingRetest:
    direction: int
    zone: _OrderBlock
    sweep_price: float
    expires_index: int
    pullbacks: int = 0
    last_pullback_index: int | None = None


@dataclass(slots=True)
class _HigherTimeframeStructure:
    swing_length: int
    bars: deque[Bar] = field(default_factory=deque)
    swing_high: tuple[int, float] | None = None
    swing_low: tuple[int, float] | None = None
    broken_high_timestamp: int | None = None
    broken_low_timestamp: int | None = None
    direction: int = 0

    def update(self, bar: Bar) -> int | None:
        self.bars.append(bar)
        maximum = self.swing_length * 2 + 1
        if len(self.bars) > maximum:
            self.bars.popleft()
        self._confirm_swing()
        bullish = bool(
            self.swing_high
            and bar.close > self.swing_high[1]
            and self.broken_high_timestamp != self.swing_high[0]
        )
        bearish = bool(
            self.swing_low
            and bar.close < self.swing_low[1]
            and self.broken_low_timestamp != self.swing_low[0]
        )
        changed: int | None = None
        if bullish:
            self.broken_high_timestamp = self.swing_high[0]
            changed = 1 if self.direction != 1 else None
            self.direction = 1
        if bearish:
            self.broken_low_timestamp = self.swing_low[0]
            changed = -1 if self.direction != -1 else None
            self.direction = -1
        return changed

    def _confirm_swing(self) -> None:
        if len(self.bars) != self.swing_length * 2 + 1:
            return
        bars = tuple(self.bars)
        candidate = bars[self.swing_length]
        timestamp = int(candidate.timestamp.timestamp() * 1000)
        others = bars[: self.swing_length] + bars[self.swing_length + 1 :]
        if all(candidate.high > item.high for item in others):
            self.swing_high = (timestamp, candidate.high)
            self.broken_high_timestamp = None
        if all(candidate.low < item.low for item in others):
            self.swing_low = (timestamp, candidate.low)
            self.broken_low_timestamp = None


@dataclass(slots=True)
class SmcStructureStrategy:
    swing_length: int = 3
    setup_window: int = 12
    atr_period: int = 14
    displacement_atr: float = 0.8
    order_quantity: float = 0.1
    require_fvg: bool = False
    risk_sizing: bool = True
    risk_reward: float = 2.0
    enable_short: bool = True
    entry_mode: str = "structure-break"
    require_value_zone: bool = False
    minimum_pullbacks: int = 0
    higher_timeframe: str = "off"
    name: str = "smc-structure"
    descriptor: StrategyDescriptor = field(default=SMC_STRUCTURE_DESCRIPTOR, init=False)
    _bars: deque[Bar] = field(default_factory=deque, init=False, repr=False)
    _swing_high: tuple[int, float] | None = field(default=None, init=False, repr=False)
    _swing_low: tuple[int, float] | None = field(default=None, init=False, repr=False)
    _broken_high_timestamp: int | None = field(default=None, init=False, repr=False)
    _broken_low_timestamp: int | None = field(default=None, init=False, repr=False)
    _trend: int = field(default=0, init=False, repr=False)
    _last_sweep: tuple[str, int, float] | None = field(default=None, init=False, repr=False)
    _last_fvg: tuple[str, int] | None = field(default=None, init=False, repr=False)
    _order_blocks: list[_OrderBlock] = field(default_factory=list, init=False, repr=False)
    _pending_retest: _PendingRetest | None = field(default=None, init=False, repr=False)
    _index: int = field(default=-1, init=False, repr=False)
    _annotations: list[StrategyAnnotation] = field(default_factory=list, init=False, repr=False)
    _higher_structure: _HigherTimeframeStructure = field(init=False, repr=False)
    _higher_bucket: list[Bar] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.swing_length < 1 or self.setup_window < 1 or self.atr_period < 2:
            raise ValueError("SMC window parameters must be positive")
        if self.order_quantity <= 0:
            raise ValueError("order_quantity must be positive")
        if self.risk_reward <= 0:
            raise ValueError("risk_reward must be positive")
        if self.displacement_atr <= 0:
            raise ValueError("displacement_atr must be positive")
        if self.higher_timeframe != "off":
            Timeframe.parse(self.higher_timeframe)
        if self.entry_mode not in {"structure-break", "order-block-retest"}:
            raise ValueError("unknown SMC entry mode")
        if not 0 <= self.minimum_pullbacks <= 4:
            raise ValueError("minimum_pullbacks must be between 0 and 4")
        self._higher_structure = _HigherTimeframeStructure(self.swing_length)

    def on_start(self) -> None:
        self._bars.clear()
        self._swing_high = self._swing_low = None
        self._broken_high_timestamp = self._broken_low_timestamp = None
        self._trend = 0
        self._last_sweep = None
        self._last_fvg = None
        self._order_blocks.clear()
        self._pending_retest = None
        self._index = -1
        self._annotations.clear()
        self._higher_structure = _HigherTimeframeStructure(self.swing_length)
        self._higher_bucket.clear()

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self._update_higher_timeframe(bar, context)
        self._index += 1
        self._bars.append(bar)
        maximum = max(self.swing_length * 2 + 1, self.atr_period + 1)
        if len(self._bars) > maximum:
            self._bars.popleft()
        self._detect_fvg(bar)
        confirmed_high, confirmed_low = self._confirm_swing()
        self._record_pending_pullback(confirmed_high, confirmed_low, bar)
        bullish_sweep, bearish_sweep = self._detect_sweeps(bar)
        retest_signal = self._process_order_blocks_and_retest(bar, context)
        if retest_signal:
            return retest_signal
        bullish_break, bearish_break = self._detect_structure(bar)
        if bullish_sweep:
            self._last_sweep = ("bullish", self._index, bar.low)
        elif bearish_sweep:
            self._last_sweep = ("bearish", self._index, bar.high)

        fvg_direction = self._recent_fvg_direction()
        sweep = self._last_sweep
        recent = bool(sweep and self._index - sweep[1] <= self.setup_window)
        if (
            bullish_break
            and recent
            and sweep[0] == "bullish"
            and context.position_quantity <= 0
            and self._higher_bias_allows(1)
            and (not self.require_fvg or fvg_direction == "bullish")
        ):
            self._last_sweep = None
            zone = self._create_order_block(bar, 1, sweep[1])
            if self.entry_mode == "order-block-retest":
                if zone is not None:
                    self._pending_retest = _PendingRetest(
                        1, zone, sweep[2], self._index + self.setup_window
                    )
                return []
            stop = sweep[2]
            target = bar.close + (bar.close - stop) * self.risk_reward
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_LONG,
                    None if self.risk_sizing else self.order_quantity,
                    "SMC bullish sweep + structure break",
                    stop,
                    target,
                )
            ]
        if (
            bearish_break
            and recent
            and sweep[0] == "bearish"
            and self.enable_short
            and context.position_quantity >= 0
            and self._higher_bias_allows(-1)
            and (not self.require_fvg or fvg_direction == "bearish")
        ):
            self._last_sweep = None
            zone = self._create_order_block(bar, -1, sweep[1])
            if self.entry_mode == "order-block-retest":
                if zone is not None:
                    self._pending_retest = _PendingRetest(
                        -1, zone, sweep[2], self._index + self.setup_window
                    )
                return []
            stop = sweep[2]
            target = bar.close - (stop - bar.close) * self.risk_reward
            if target <= 0:
                return []
            return [
                TradeIntent(
                    bar.symbol,
                    TradeAction.ENTER_SHORT,
                    None if self.risk_sizing else self.order_quantity,
                    "SMC bearish sweep + structure break",
                    stop,
                    target,
                )
            ]
        if bearish_break and context.position_quantity > 0:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="SMC bearish structure break")]
        if bullish_break and context.position_quantity < 0:
            return [TradeIntent(bar.symbol, TradeAction.EXIT, reason="SMC bullish structure break")]
        return []

    def _update_higher_timeframe(self, bar: Bar, context: StrategyContext) -> None:
        if self.higher_timeframe == "off":
            return
        source = Timeframe.parse(bar.timeframe)
        target = Timeframe.parse(self.higher_timeframe)
        if target.seconds <= source.seconds:
            raise ValueError(
                f"higher timeframe {target.value} must be greater than source {source.value}"
            )
        if target.seconds % source.seconds:
            raise ValueError(
                f"higher timeframe {target.value} must be an exact multiple of {source.value}"
            )
        bucket_open = target.floor(bar.timestamp)
        if self._higher_bucket and target.floor(self._higher_bucket[0].timestamp) != bucket_open:
            self._higher_bucket.clear()
        self._higher_bucket.append(bar)
        expected = target.seconds // source.seconds
        if len(self._higher_bucket) != expected:
            return
        expected_opens = {
            bucket_open + source.duration * index for index in range(expected)
        }
        if {item.timestamp for item in self._higher_bucket} != expected_opens:
            self._higher_bucket.clear()
            return
        higher_bar = Bar(
            bar.symbol,
            target.value,
            bucket_open,
            self._higher_bucket[0].open,
            max(item.high for item in self._higher_bucket),
            min(item.low for item in self._higher_bucket),
            self._higher_bucket[-1].close,
            sum(item.volume for item in self._higher_bucket),
        )
        self._higher_bucket.clear()
        changed = self._higher_structure.update(higher_bar)
        if changed:
            direction = "bullish" if changed > 0 else "bearish"
            self._add(
                bar,
                "htf-bias",
                direction,
                higher_bar.close,
                f"{self.higher_timeframe} {direction} bias",
            )

    def _higher_bias_allows(self, direction: int) -> bool:
        return self.higher_timeframe == "off" or self._higher_structure.direction == direction

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return tuple(self._annotations)

    def _confirm_swing(self) -> tuple[bool, bool]:
        window = self.swing_length * 2 + 1
        if len(self._bars) < window:
            return False, False
        bars = tuple(self._bars)[-window:]
        candidate = bars[self.swing_length]
        timestamp = int(candidate.timestamp.timestamp() * 1000)
        others = bars[: self.swing_length] + bars[self.swing_length + 1 :]
        confirmed_high = all(candidate.high > item.high for item in others)
        confirmed_low = all(candidate.low < item.low for item in others)
        if confirmed_high:
            self._swing_high = (timestamp, candidate.high)
            self._broken_high_timestamp = None
            self._add(candidate, "swing", "high", candidate.high, "Swing High")
        if confirmed_low:
            self._swing_low = (timestamp, candidate.low)
            self._broken_low_timestamp = None
            self._add(candidate, "swing", "low", candidate.low, "Swing Low")
        return confirmed_high, confirmed_low

    def _record_pending_pullback(
        self,
        confirmed_high: bool,
        confirmed_low: bool,
        bar: Bar,
    ) -> None:
        pending = self._pending_retest
        if pending is None or self.minimum_pullbacks == 0:
            return
        candidate_index = self._index - self.swing_length
        eligible = confirmed_low if pending.direction > 0 else confirmed_high
        if (
            not eligible
            or candidate_index <= pending.zone.created_index
            or pending.last_pullback_index == candidate_index
        ):
            return
        pending.pullbacks += 1
        pending.last_pullback_index = candidate_index
        direction = "bullish" if pending.direction > 0 else "bearish"
        candidate = tuple(self._bars)[-(self.swing_length + 1)]
        price = candidate.low if pending.direction > 0 else candidate.high
        self._add(
            candidate,
            "pullback",
            direction,
            price,
            f"Confirmed pullback {pending.pullbacks}/{self.minimum_pullbacks}",
        )

    def _detect_sweeps(self, bar: Bar) -> tuple[bool, bool]:
        bullish = bool(self._swing_low and bar.low < self._swing_low[1] < bar.close)
        bearish = bool(self._swing_high and bar.high > self._swing_high[1] > bar.close)
        if bullish:
            self._add(bar, "liquidity-sweep", "bullish", self._swing_low[1], "Sell-side sweep")
        if bearish:
            self._add(bar, "liquidity-sweep", "bearish", self._swing_high[1], "Buy-side sweep")
        return bullish, bearish

    def _detect_structure(self, bar: Bar) -> tuple[bool, bool]:
        bullish = bool(
            self._swing_high
            and bar.close > self._swing_high[1]
            and self._broken_high_timestamp != self._swing_high[0]
        )
        bearish = bool(
            self._swing_low
            and bar.close < self._swing_low[1]
            and self._broken_low_timestamp != self._swing_low[0]
        )
        if bullish:
            kind = "choch" if self._trend < 0 else "bos"
            self._add(bar, kind, "bullish", self._swing_high[1], kind.upper())
            self._broken_high_timestamp = self._swing_high[0]
            self._trend = 1
        if bearish:
            kind = "choch" if self._trend > 0 else "bos"
            self._add(bar, kind, "bearish", self._swing_low[1], kind.upper())
            self._broken_low_timestamp = self._swing_low[0]
            self._trend = -1
        return bullish, bearish

    def _detect_fvg(self, bar: Bar) -> None:
        if len(self._bars) < 3:
            return
        first = tuple(self._bars)[-3]
        if bar.low > first.high:
            self._add(bar, "fvg", "bullish", first.high, "Bullish FVG", bar.low)
            self._last_fvg = ("bullish", self._index)
        elif bar.high < first.low:
            self._add(bar, "fvg", "bearish", bar.high, "Bearish FVG", first.low)
            self._last_fvg = ("bearish", self._index)

    def _recent_fvg_direction(self) -> str | None:
        if (
            self._last_fvg
            and self._index - self._last_fvg[1] <= self.setup_window
            and (not self._last_sweep or self._last_fvg[1] >= self._last_sweep[1])
        ):
            return self._last_fvg[0]
        return None

    def _create_order_block(
        self, bar: Bar, direction: int, sweep_index: int
    ) -> _OrderBlock | None:
        expected = "bullish" if direction > 0 else "bearish"
        if (
            not self._last_fvg
            or self._last_fvg[0] != expected
            or self._last_fvg[1] < sweep_index
            or self._index - self._last_fvg[1] > self.setup_window
            or not self._has_displacement(bar)
        ):
            return None
        candidates = tuple(self._bars)[:-1]
        opposing = next(
            (
                item
                for item in reversed(candidates)
                if (item.close < item.open if direction > 0 else item.close > item.open)
            ),
            None,
        )
        if opposing is None:
            return None
        zone = _OrderBlock(direction, opposing.low, opposing.high, self._index)
        self._order_blocks.append(zone)
        self._add(
            opposing,
            "order-block",
            expected,
            zone.low,
            "Bullish order block" if direction > 0 else "Bearish order block",
            zone.high,
        )
        self._annotate_value_zone(bar, direction)
        return zone

    def _has_displacement(self, bar: Bar) -> bool:
        values = tuple(self._bars)
        if len(values) < self.atr_period + 1:
            return False
        highs = np.asarray([item.high for item in values], dtype=np.float64)
        lows = np.asarray([item.low for item in values], dtype=np.float64)
        closes = np.asarray([item.close for item in values], dtype=np.float64)
        atr = float(talib.ATR(highs, lows, closes, timeperiod=self.atr_period)[-1])
        return (
            not np.isnan(atr)
            and atr > 0
            and abs(bar.close - bar.open) >= atr * self.displacement_atr
        )

    def _annotate_value_zone(self, bar: Bar, direction: int) -> None:
        if not self._swing_low or not self._swing_high:
            return
        low, high = self._swing_low[1], self._swing_high[1]
        if low >= high:
            return
        midpoint = (low + high) / 2
        if direction > 0:
            self._add(bar, "value-zone", "bullish", low, "Discount zone", midpoint)
        else:
            self._add(bar, "value-zone", "bearish", midpoint, "Premium zone", high)

    def _process_order_blocks_and_retest(
        self, bar: Bar, context: StrategyContext
    ) -> list[TradeIntent]:
        for zone in self._order_blocks:
            if not zone.active:
                continue
            invalidated = bar.close < zone.low if zone.direction > 0 else bar.close > zone.high
            if invalidated:
                zone.active = False
                self._add(
                    bar,
                    "breaker",
                    "bearish" if zone.direction > 0 else "bullish",
                    zone.low,
                    "Bearish breaker" if zone.direction > 0 else "Bullish breaker",
                    zone.high,
                )
        pending = self._pending_retest
        if pending is None:
            return []
        if self._index > pending.expires_index or not pending.zone.active:
            self._pending_retest = None
            return []
        if self._index <= pending.zone.created_index:
            return []
        if pending.pullbacks < self.minimum_pullbacks:
            return []
        if (
            pending.last_pullback_index is not None
            and self._index <= pending.last_pullback_index + self.swing_length
        ):
            # The Bar that confirms a Swing is also its right-side window.
            # Require a later completed Bar for the eligible retest so the
            # unknown intrabar order cannot make the filter look ahead.
            return []
        touched = (
            bar.low <= pending.zone.high and bar.close >= pending.zone.low
            if pending.direction > 0
            else bar.high >= pending.zone.low and bar.close <= pending.zone.high
        )
        if not touched or not self._value_zone_allows(bar.close, pending.direction):
            return []
        if not self._higher_bias_allows(pending.direction):
            return []
        if pending.direction > 0 and context.position_quantity <= 0:
            stop = min(pending.sweep_price, pending.zone.low)
            target = bar.close + (bar.close - stop) * self.risk_reward
            action = TradeAction.ENTER_LONG
            reason = "SMC qualified bullish order-block retest"
        elif pending.direction < 0 and self.enable_short and context.position_quantity >= 0:
            stop = max(pending.sweep_price, pending.zone.high)
            target = bar.close - (stop - bar.close) * self.risk_reward
            if target <= 0:
                return []
            action = TradeAction.ENTER_SHORT
            reason = "SMC qualified bearish order-block retest"
        else:
            return []
        self._pending_retest = None
        return [
            TradeIntent(
                bar.symbol,
                action,
                None if self.risk_sizing else self.order_quantity,
                reason,
                stop,
                target,
            )
        ]

    def _value_zone_allows(self, price: float, direction: int) -> bool:
        if not self.require_value_zone:
            return True
        if not self._swing_low or not self._swing_high:
            return False
        midpoint = (self._swing_low[1] + self._swing_high[1]) / 2
        return price <= midpoint if direction > 0 else price >= midpoint

    def _add(
        self,
        bar: Bar,
        kind: str,
        direction: str,
        price: float,
        label: str,
        price_end: float | None = None,
    ) -> None:
        self._annotations.append(
            StrategyAnnotation(
                int(bar.timestamp.timestamp() * 1000),
                kind,
                direction,
                price,
                price_end,
                label,
            )
        )
