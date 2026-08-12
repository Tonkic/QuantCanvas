from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"


class BrokerOrderStatus(StrEnum):
    PREPARED = "prepared"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    UNCERTAIN = "uncertain"


class TradeAction(StrEnum):
    ENTER_LONG = "enter_long"
    ENTER_SHORT = "enter_short"
    EXIT = "exit"
    UPDATE_BRACKET = "update_bracket"
    TARGET_POSITION = "target_position"


@dataclass(frozen=True, slots=True)
class Bar:
    symbol: str
    timeframe: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def __post_init__(self) -> None:
        if not self.symbol or not self.timeframe:
            raise ValueError("symbol and timeframe are required")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        values = (self.open, self.high, self.low, self.close, self.volume)
        if not all(isfinite(value) for value in values):
            raise ValueError("bar values must be finite")
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("prices must be positive")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("OHLC values are inconsistent")
        if self.low > self.high or self.volume < 0:
            raise ValueError("bar range and volume must be valid")

    @classmethod
    def from_milliseconds(cls, symbol: str, timeframe: str, values: list[float]) -> Bar:
        timestamp, open_, high, low, close, volume = values[:6]
        return cls(
            symbol=symbol,
            timeframe=timeframe,
            timestamp=datetime.fromtimestamp(timestamp / 1000, tz=UTC),
            open=float(open_),
            high=float(high),
            low=float(low),
            close=float(close),
            volume=float(volume),
        )


@dataclass(frozen=True, slots=True)
class TradeIntent:
    symbol: str
    action: TradeAction
    quantity: float | None = None
    reason: str = ""
    stop_loss: float | None = None
    take_profit: float | None = None
    target_fraction: float | None = None

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("trade intent symbol is required")
        if self.quantity is not None and (not isfinite(self.quantity) or self.quantity <= 0):
            raise ValueError("trade intent quantity must be positive")
        prices = (value for value in (self.stop_loss, self.take_profit) if value is not None)
        if any(not isfinite(value) or value <= 0 for value in prices):
            raise ValueError("bracket prices must be finite and positive")
        if self.action is TradeAction.EXIT and (
            self.stop_loss is not None
            or self.take_profit is not None
            or self.target_fraction is not None
        ):
            raise ValueError("exit intents cannot create a bracket")
        if self.action is TradeAction.UPDATE_BRACKET:
            if self.quantity is not None:
                raise ValueError("bracket updates cannot carry quantity")
            if self.stop_loss is None and self.take_profit is None:
                raise ValueError("bracket updates require a stop or target")
        if self.action is TradeAction.TARGET_POSITION:
            if (
                self.quantity is not None
                or self.stop_loss is not None
                or self.take_profit is not None
            ):
                raise ValueError("target position intents only carry a target fraction")
            if (
                self.target_fraction is None
                or not isfinite(self.target_fraction)
                or not 0 <= self.target_fraction <= 1
            ):
                raise ValueError("target fraction must be between zero and one")
        elif self.target_fraction is not None:
            raise ValueError("target fraction requires a target position intent")


Signal = TradeIntent


@dataclass(frozen=True, slots=True)
class OrderRequest:
    symbol: str
    side: OrderSide
    quantity: float
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError("order quantity must be positive")
        if self.order_type is OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit orders require limit_price")


@dataclass(frozen=True, slots=True)
class BrokerOrderRequest:
    exchange: str
    environment: str
    symbol: str
    side: OrderSide
    quantity: float
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    time_in_force: str | None = None
    reduce_only: bool = False

    def __post_init__(self) -> None:
        if not self.exchange or not self.environment or not self.symbol:
            raise ValueError("broker order exchange, environment and symbol are required")
        if not isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("broker order quantity must be finite and positive")
        if self.limit_price is not None and (
            not isfinite(self.limit_price) or self.limit_price <= 0
        ):
            raise ValueError("broker order price must be finite and positive")
        if self.order_type is OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit broker orders require limit_price")
        if self.order_type is OrderType.MARKET and self.limit_price is not None:
            raise ValueError("market broker orders cannot specify limit_price")
        if self.time_in_force is not None and self.time_in_force not in {"GTC", "IOC", "FOK"}:
            raise ValueError("time in force must be GTC, IOC or FOK")


@dataclass(frozen=True, slots=True)
class Fill:
    symbol: str
    side: OrderSide
    quantity: float
    price: float
    timestamp: datetime
    fee: float = 0.0
    reason: str = ""

    def __post_init__(self) -> None:
        if not all(isfinite(value) for value in (self.quantity, self.price, self.fee)):
            raise ValueError("fill values must be finite")
        if self.quantity <= 0 or self.price <= 0 or self.fee < 0:
            raise ValueError("fill quantity and price must be positive and fee non-negative")

    @property
    def notional(self) -> float:
        return self.quantity * self.price
