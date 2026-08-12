from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from quantcanvas.core import Bar, CompletedBarHistory, Fill, OrderSide, TradeAction, TradeIntent
from quantcanvas.portfolio import Portfolio
from quantcanvas.strategy import Strategy, StrategyAnnotation, StrategyContext

from .risk import risk_position_size


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    initial_cash: float = 100_000.0
    fee_rate: float = 0.001
    slippage_rate: float = 0.0005
    risk_fraction: float = 0.01
    max_position_fraction: float = 1.0

    def __post_init__(self) -> None:
        values = (
            self.initial_cash,
            self.fee_rate,
            self.slippage_rate,
            self.risk_fraction,
            self.max_position_fraction,
        )
        if not all(isfinite(value) for value in values):
            raise ValueError("backtest configuration must be finite")
        if self.initial_cash <= 0 or self.fee_rate < 0 or self.slippage_rate < 0:
            raise ValueError("cash must be positive and rates non-negative")
        if not 0 < self.risk_fraction <= 1 or self.max_position_fraction <= 0:
            raise ValueError("risk and maximum position fractions must be positive")


@dataclass(frozen=True, slots=True)
class EquityPoint:
    timestamp: datetime
    equity: float


@dataclass(frozen=True, slots=True)
class ExecutionSnapshot:
    timestamp: datetime
    cash: float
    equity: float
    position_quantity: float
    average_price: float


@dataclass(frozen=True, slots=True)
class BacktestResult:
    initial_cash: float
    final_equity: float
    return_pct: float
    max_drawdown_pct: float
    total_fees: float
    fills: tuple[Fill, ...]
    equity_curve: tuple[EquityPoint, ...]
    annotations: tuple[StrategyAnnotation, ...] = ()
    orders: tuple[SimulatedOrder, ...] = ()
    snapshots: tuple[ExecutionSnapshot, ...] = ()


@dataclass(slots=True)
class SimulatedOrder:
    sequence: int
    intent: TradeIntent
    signal_timestamp: datetime
    status: str = "pending"
    fill_sequence: int | None = None


@dataclass(frozen=True, slots=True)
class ActiveBracket:
    symbol: str
    direction: int
    stop_loss: float | None
    take_profit: float | None


class BacktestEngine:
    """Deterministic broker with next-open intents and conservative OHLC brackets."""

    def __init__(self, config: BacktestConfig | None = None) -> None:
        self.config = config or BacktestConfig()

    def run(
        self,
        bars: Iterable[Bar],
        strategy: Strategy,
        *,
        trade_start_at: datetime | None = None,
    ) -> BacktestResult:
        ordered_bars = sorted(bars, key=lambda bar: bar.timestamp)
        self._validate_bars(ordered_bars)
        portfolio = Portfolio(self.config.initial_cash)
        fills: list[Fill] = []
        equity_curve: list[EquityPoint] = []
        marks: dict[str, float] = {}
        pending_orders: list[SimulatedOrder] = []
        orders: list[SimulatedOrder] = []
        brackets: dict[str, ActiveBracket] = {}
        completed_bars: list[Bar] = []
        snapshots: list[ExecutionSnapshot] = []

        strategy.on_start()
        try:
            for bar in ordered_bars:
                remaining_pending: list[SimulatedOrder] = []
                for order in pending_orders:
                    if order.intent.action is TradeAction.UPDATE_BRACKET:
                        order.status = (
                            "filled"
                            if self._update_bracket(order.intent, portfolio, brackets)
                            else "cancelled"
                        )
                    else:
                        remaining_pending.append(order)
                pending_orders = remaining_pending
                existing_bracket = brackets.get(bar.symbol)
                if existing_bracket:
                    bracket_fill = self._bracket_fill(bar, portfolio, existing_bracket)
                    if bracket_fill:
                        self._apply(portfolio, fills, bracket_fill)
                        brackets.pop(bar.symbol, None)

                next_pending: list[SimulatedOrder] = []
                bracket_created = False
                for order in pending_orders:
                    intent = order.intent
                    if intent.symbol != bar.symbol:
                        raise ValueError(
                            f"strategy intent symbol {intent.symbol} does not match {bar.symbol}"
                        )
                    fill_count = len(fills)
                    created = self._execute_intent(bar, intent, portfolio, fills, marks, brackets)
                    bracket_created = bracket_created or created
                    if len(fills) > fill_count:
                        order.status = "filled"
                        order.fill_sequence = len(fills)
                    else:
                        order.status = "cancelled"
                pending_orders = next_pending

                if bracket_created:
                    new_bracket = brackets.get(bar.symbol)
                    bracket_fill = (
                        self._bracket_fill(bar, portfolio, new_bracket) if new_bracket else None
                    )
                    if bracket_fill:
                        self._apply(portfolio, fills, bracket_fill)
                        brackets.pop(bar.symbol, None)

                marks[bar.symbol] = bar.close
                position = portfolio.position(bar.symbol)
                completed_bars.append(bar)
                history = (
                    CompletedBarHistory(tuple(completed_bars))
                    if "multi-timeframe" in strategy.descriptor.capabilities
                    else CompletedBarHistory()
                )
                context = StrategyContext(
                    portfolio.cash,
                    position.quantity,
                    history,
                )
                intents = strategy.on_bar(bar, context)
                if trade_start_at is not None and bar.timestamp < trade_start_at:
                    intents = []
                for intent in intents:
                    if intent.symbol != bar.symbol:
                        raise ValueError(
                            f"strategy intent symbol {intent.symbol} does not match {bar.symbol}"
                        )
                    order = SimulatedOrder(len(orders) + 1, intent, bar.timestamp)
                    orders.append(order)
                    pending_orders.append(order)
                equity = portfolio.equity(marks)
                equity_curve.append(EquityPoint(bar.timestamp, equity))
                snapshots.append(
                    ExecutionSnapshot(
                        bar.timestamp,
                        portfolio.cash,
                        equity,
                        position.quantity,
                        position.average_price,
                    )
                )
        finally:
            strategy.on_stop()

        final_equity = portfolio.equity(marks)
        peak = self.config.initial_cash
        max_drawdown = 0.0
        for point in equity_curve:
            peak = max(peak, point.equity)
            max_drawdown = max(max_drawdown, (peak - point.equity) / peak * 100)
        return BacktestResult(
            initial_cash=self.config.initial_cash,
            final_equity=final_equity,
            return_pct=(final_equity / self.config.initial_cash - 1) * 100,
            max_drawdown_pct=max_drawdown,
            total_fees=sum(fill.fee for fill in fills),
            fills=tuple(fills),
            equity_curve=tuple(equity_curve),
            annotations=strategy.annotations(),
            orders=tuple(orders),
            snapshots=tuple(snapshots),
        )

    @staticmethod
    def _validate_bars(bars: list[Bar]) -> None:
        if not bars:
            return
        first = bars[0]
        previous = None
        for bar in bars:
            if bar.symbol != first.symbol or bar.timeframe != first.timeframe:
                raise ValueError("a backtest run requires one symbol and one source timeframe")
            if previous is not None and bar.timestamp == previous:
                raise ValueError(f"duplicate bar timestamp: {bar.timestamp.isoformat()}")
            previous = bar.timestamp

    def _execute_intent(
        self,
        bar: Bar,
        intent: TradeIntent,
        portfolio: Portfolio,
        fills: list[Fill],
        marks: dict[str, float],
        brackets: dict[str, ActiveBracket],
    ) -> bool:
        position = portfolio.position(intent.symbol)
        if intent.action is TradeAction.EXIT:
            if position.quantity:
                self._close_position(bar, portfolio, fills, intent.reason or "strategy exit")
                brackets.pop(intent.symbol, None)
            return False

        if intent.action is TradeAction.TARGET_POSITION:
            self._rebalance_position(bar, intent, portfolio, fills, marks)
            brackets.pop(intent.symbol, None)
            return False

        direction = 1 if intent.action is TradeAction.ENTER_LONG else -1
        if position.quantity * direction < 0:
            self._close_position(bar, portfolio, fills, "strategy reversal")
            brackets.pop(intent.symbol, None)
            position = portfolio.position(intent.symbol)
        if position.quantity * direction > 0:
            return False

        side = OrderSide.BUY if direction > 0 else OrderSide.SELL
        entry_price = self._slipped(bar.open, side)
        if not self._valid_bracket(direction, entry_price, intent.stop_loss, intent.take_profit):
            return False
        equity = portfolio.equity(marks)
        quantity = intent.quantity
        if quantity is None:
            if intent.stop_loss is None:
                raise ValueError("risk-sized entries require a stop loss")
            quantity = risk_position_size(
                equity=equity,
                risk_fraction=self.config.risk_fraction,
                entry_price=entry_price,
                stop_price=intent.stop_loss,
                fee_rate=self.config.fee_rate,
                slippage_rate=self.config.slippage_rate,
                max_position_fraction=self.config.max_position_fraction,
            )
        notional_cap = equity * self.config.max_position_fraction / entry_price
        quantity = min(quantity, notional_cap)
        if direction > 0:
            quantity = min(quantity, portfolio.cash / (entry_price * (1 + self.config.fee_rate)))
        if quantity <= 1e-12:
            return False
        fill = self._fill(bar, side, quantity, entry_price, intent.reason or intent.action.value)
        self._apply(portfolio, fills, fill)
        if intent.stop_loss is not None or intent.take_profit is not None:
            brackets[intent.symbol] = ActiveBracket(
                intent.symbol, direction, intent.stop_loss, intent.take_profit
            )
            return True
        return False

    def _rebalance_position(
        self,
        bar: Bar,
        intent: TradeIntent,
        portfolio: Portfolio,
        fills: list[Fill],
        marks: dict[str, float],
    ) -> None:
        target_fraction = intent.target_fraction
        if target_fraction is None:
            return
        position = portfolio.position(intent.symbol)
        equity = portfolio.equity(marks)
        target_fraction = min(target_fraction, self.config.max_position_fraction)
        buy_price = self._slipped(bar.open, OrderSide.BUY)
        sell_price = self._slipped(bar.open, OrderSide.SELL)
        target_quantity = equity * target_fraction / buy_price
        delta = target_quantity - position.quantity
        if abs(delta) <= 1e-12:
            return
        side = OrderSide.BUY if delta > 0 else OrderSide.SELL
        price = buy_price if side is OrderSide.BUY else sell_price
        quantity = abs(delta)
        if side is OrderSide.BUY:
            quantity = min(quantity, portfolio.cash / (price * (1 + self.config.fee_rate)))
        if quantity <= 1e-12:
            return
        self._apply(
            portfolio,
            fills,
            self._fill(bar, side, quantity, price, intent.reason or intent.action.value),
        )

    @staticmethod
    def _update_bracket(
        intent: TradeIntent,
        portfolio: Portfolio,
        brackets: dict[str, ActiveBracket],
    ) -> bool:
        position = portfolio.position(intent.symbol)
        existing = brackets.get(intent.symbol)
        if not position.quantity or existing is None:
            return False
        stop = intent.stop_loss if intent.stop_loss is not None else existing.stop_loss
        target = intent.take_profit if intent.take_profit is not None else existing.take_profit
        if existing.direction > 0 and existing.stop_loss is not None and stop is not None:
            stop = max(existing.stop_loss, stop)
        if existing.direction < 0 and existing.stop_loss is not None and stop is not None:
            stop = min(existing.stop_loss, stop)
        brackets[intent.symbol] = ActiveBracket(
            intent.symbol,
            existing.direction,
            stop,
            target,
        )
        return True

    def _close_position(
        self,
        bar: Bar,
        portfolio: Portfolio,
        fills: list[Fill],
        reason: str,
        raw_price: float | None = None,
    ) -> None:
        position = portfolio.position(bar.symbol)
        if not position.quantity:
            return
        side = OrderSide.SELL if position.quantity > 0 else OrderSide.BUY
        price = self._slipped(raw_price if raw_price is not None else bar.open, side)
        self._apply(portfolio, fills, self._fill(bar, side, abs(position.quantity), price, reason))

    def _bracket_fill(self, bar: Bar, portfolio: Portfolio, bracket: ActiveBracket) -> Fill | None:
        position = portfolio.position(bar.symbol)
        if not position.quantity:
            return None
        stop = bracket.stop_loss
        target = bracket.take_profit
        if bracket.direction > 0:
            if stop is not None and bar.open <= stop:
                return self._exit_fill(bar, position.quantity, bar.open, "stop_loss_gap")
            if target is not None and bar.open >= target:
                return self._exit_fill(bar, position.quantity, bar.open, "take_profit_gap")
            stop_hit = stop is not None and bar.low <= stop
            target_hit = target is not None and bar.high >= target
        else:
            if stop is not None and bar.open >= stop:
                return self._exit_fill(bar, position.quantity, bar.open, "stop_loss_gap")
            if target is not None and bar.open <= target:
                return self._exit_fill(bar, position.quantity, bar.open, "take_profit_gap")
            stop_hit = stop is not None and bar.high >= stop
            target_hit = target is not None and bar.low <= target
        if stop_hit:
            reason = "stop_loss_same_bar" if target_hit else "stop_loss"
            return self._exit_fill(bar, position.quantity, stop, reason)
        if target_hit:
            return self._exit_fill(bar, position.quantity, target, "take_profit")
        return None

    def _exit_fill(self, bar: Bar, signed_quantity: float, raw_price: float, reason: str) -> Fill:
        side = OrderSide.SELL if signed_quantity > 0 else OrderSide.BUY
        return self._fill(bar, side, abs(signed_quantity), self._slipped(raw_price, side), reason)

    def _fill(self, bar: Bar, side: OrderSide, quantity: float, price: float, reason: str) -> Fill:
        return Fill(
            bar.symbol,
            side,
            quantity,
            price,
            bar.timestamp,
            quantity * price * self.config.fee_rate,
            reason,
        )

    @staticmethod
    def _apply(portfolio: Portfolio, fills: list[Fill], fill: Fill) -> None:
        portfolio.apply_fill(fill)
        fills.append(fill)

    def _slipped(self, price: float, side: OrderSide) -> float:
        direction = 1 if side is OrderSide.BUY else -1
        return price * (1 + self.config.slippage_rate * direction)

    @staticmethod
    def _valid_bracket(
        direction: int, entry: float, stop: float | None, target: float | None
    ) -> bool:
        if direction > 0:
            return (stop is None or stop < entry) and (target is None or target > entry)
        return (stop is None or stop > entry) and (target is None or target < entry)
