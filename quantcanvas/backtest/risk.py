from __future__ import annotations

from math import floor, isfinite


def risk_position_size(
    *,
    equity: float,
    risk_fraction: float,
    entry_price: float,
    stop_price: float,
    fee_rate: float,
    slippage_rate: float,
    max_position_fraction: float,
    lot_size: float = 0.000001,
) -> float:
    values = (
        equity,
        risk_fraction,
        entry_price,
        stop_price,
        fee_rate,
        slippage_rate,
        max_position_fraction,
        lot_size,
    )
    if not all(isfinite(value) for value in values):
        raise ValueError("risk sizing inputs must be finite")
    if equity <= 0 or entry_price <= 0 or stop_price <= 0 or lot_size <= 0:
        raise ValueError("equity, prices, and lot size must be positive")
    if not 0 < risk_fraction <= 1 or not 0 < max_position_fraction:
        raise ValueError("risk and maximum position fractions must be positive")
    if fee_rate < 0 or slippage_rate < 0:
        raise ValueError("fee and slippage rates must be non-negative")
    price_risk = abs(entry_price - stop_price)
    if price_risk <= 0:
        raise ValueError("entry and stop prices must differ")
    conservative_unit_risk = price_risk + (entry_price + stop_price) * fee_rate
    conservative_unit_risk += 2 * entry_price * slippage_rate
    risk_quantity = equity * risk_fraction / conservative_unit_risk
    notional_quantity = equity * max_position_fraction / entry_price
    quantity = min(risk_quantity, notional_quantity)
    return floor(quantity / lot_size + 1e-9) * lot_size
