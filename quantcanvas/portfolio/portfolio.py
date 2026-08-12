from __future__ import annotations

from dataclasses import dataclass

from quantcanvas.core import Fill, OrderSide


@dataclass(slots=True)
class Position:
    symbol: str
    quantity: float = 0.0
    average_price: float = 0.0


class Portfolio:
    def __init__(self, initial_cash: float) -> None:
        if initial_cash <= 0:
            raise ValueError("initial cash must be positive")
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.positions: dict[str, Position] = {}

    def position(self, symbol: str) -> Position:
        return self.positions.setdefault(symbol, Position(symbol))

    def apply_fill(self, fill: Fill) -> None:
        position = self.position(fill.symbol)
        delta = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        new_quantity = position.quantity + delta
        if position.quantity == 0 or position.quantity * delta > 0:
            position.average_price = (
                position.average_price * abs(position.quantity) + fill.price * abs(delta)
            ) / abs(new_quantity)
        elif abs(delta) > abs(position.quantity):
            position.average_price = fill.price
        position.quantity = new_quantity
        self.cash -= delta * fill.price + fill.fee
        if abs(position.quantity) <= 1e-12:
            position.quantity = 0.0
            position.average_price = 0.0

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(
            position.quantity * marks.get(symbol, position.average_price)
            for symbol, position in self.positions.items()
        )
