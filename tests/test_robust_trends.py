from datetime import UTC, datetime, timedelta

from quantcanvas.core import Bar, TradeAction
from quantcanvas.strategy import (
    AbrahamAtrTrendStrategy,
    DonchianAtrTrendStrategy,
    SmaAtrTrailingStrategy,
    StrategyContext,
)


def make_bars(closes: list[float]) -> list[Bar]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar("BTC/USDT", "1h", start + timedelta(hours=i), c, c + 1, c - 1, c, 100)
        for i, c in enumerate(closes)
    ]


def test_donchian_uses_prior_channel_and_risk_sized_atr_stop() -> None:
    strategy = DonchianAtrTrendStrategy(entry_period=3, exit_period=2, atr_period=2, stop_atr=2)
    strategy.on_start()
    intents = []
    for bar in make_bars([100, 101, 100, 105]):
        intents.extend(strategy.on_bar(bar, StrategyContext(100_000, 0)))
    assert len(intents) == 1
    assert intents[0].action is TradeAction.ENTER_LONG
    assert intents[0].quantity is None
    assert intents[0].stop_loss is not None and intents[0].stop_loss < 105


def test_abraham_dynamic_channel_enters_with_atr_stop() -> None:
    strategy = AbrahamAtrTrendStrategy(channel_period=3, atr_period=2, channel_atr=1, stop_atr=2)
    strategy.on_start()
    intents = []
    for bar in make_bars([100, 101, 100, 106]):
        intents.extend(strategy.on_bar(bar, StrategyContext(100_000, 0)))
    assert intents
    assert intents[0].action is TradeAction.ENTER_LONG
    assert intents[0].quantity is None
    assert intents[0].stop_loss is not None


def test_sma_atr_trailing_enters_and_tightens_stop() -> None:
    strategy = SmaAtrTrailingStrategy(fast_period=2, slow_period=3, atr_period=2, trailing_atr=2)
    strategy.on_start()
    generated = []
    sequence = make_bars([100, 99, 98, 101, 104, 108])
    position = 0.0
    for bar in sequence:
        intents = strategy.on_bar(bar, StrategyContext(100_000, position))
        generated.extend(intents)
        if any(intent.action is TradeAction.ENTER_LONG for intent in intents):
            position = 0.1
    assert any(intent.action is TradeAction.ENTER_LONG for intent in generated)
    updates = [intent for intent in generated if intent.action is TradeAction.UPDATE_BRACKET]
    assert updates
    assert updates[-1].stop_loss is not None
