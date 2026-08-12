from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.core import Bar, CompletedBarHistory, TradeAction
from quantcanvas.strategy import IchimokuCloudStrategy, StrategyContext, builtin_strategy_registry


def bars(prices: list[float]) -> list[Bar]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar(
            "TEST",
            "1h",
            start + timedelta(hours=index),
            price,
            price + 0.5,
            max(price - 0.5, 0.1),
            price,
            1,
        )
        for index, price in enumerate(prices)
    ]


def run(prices: list[float]) -> list:
    strategy = IchimokuCloudStrategy(2, 3, 4, 1, 2, 1, 2, 0.5)
    strategy.on_start()
    intents = []
    history: list[Bar] = []
    for bar in bars(prices):
        history.append(bar)
        intents.extend(
            strategy.on_bar(
                bar,
                StrategyContext(10_000, 0, CompletedBarHistory(tuple(history))),
            )
        )
    return intents


def test_ichimoku_uses_completed_displaced_cloud_and_emits_bracket() -> None:
    intents = run([10, 9, 8, 7, 6, 7, 10, 12])
    assert len(intents) == 1
    assert intents[0].action is TradeAction.ENTER_LONG
    assert intents[0].quantity == 0.5
    assert intents[0].stop_loss < 12 < intents[0].take_profit


def test_ichimoku_prefix_is_not_changed_by_future_bars() -> None:
    prefix = [10, 9, 8, 7, 6, 7, 10, 12]
    assert run(prefix) == run([*prefix, 30])[:1]


def test_ichimoku_registry_schema_and_period_relationship() -> None:
    registry = builtin_strategy_registry()
    descriptor = registry.descriptor("ichimoku-cloud")
    assert "no-lookahead" in descriptor.capabilities
    with pytest.raises(ValueError, match="conversion_period < base_period"):
        registry.create(
            "ichimoku-cloud",
            {"conversion_period": 3, "base_period": 3, "span_b_period": 4},
        )
