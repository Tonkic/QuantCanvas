from datetime import UTC, datetime, timedelta

from quantcanvas.core import Bar, TradeAction
from quantcanvas.strategy import BbKeltnerSqueezeStrategy, StrategyContext


def make_bars(closes: list[float]) -> list[Bar]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar(
            "TEST",
            "1h",
            start + timedelta(hours=index),
            close,
            close + 1,
            close - 1,
            close,
            1,
        )
        for index, close in enumerate(closes)
    ]


def run(closes: list[float]) -> tuple[list, BbKeltnerSqueezeStrategy]:
    strategy = BbKeltnerSqueezeStrategy(
        bb_period=5,
        bb_deviation=1,
        kc_period=5,
        atr_period=3,
        kc_atr=0.5,
        stop_atr=1,
        target_atr=2,
        order_quantity=0.5,
    )
    strategy.on_start()
    intents = []
    for bar in make_bars(closes):
        intents.extend(strategy.on_bar(bar, StrategyContext(10_000, 0)))
    return intents, strategy


def test_squeeze_waits_for_release_then_enters_with_bracket() -> None:
    intents, strategy = run([100] * 8 + [110])
    assert len(intents) == 1
    assert intents[0].action is TradeAction.ENTER_LONG
    assert intents[0].quantity == 0.5
    assert intents[0].stop_loss < 110 < intents[0].take_profit
    assert any(item.kind == "volatility-squeeze" for item in strategy.annotations())


def test_squeeze_prefix_does_not_change_when_future_bars_are_appended() -> None:
    prefix = [100] * 8 + [110]
    first, _ = run(prefix)
    longer, _ = run([*prefix, 130])
    assert first == longer[: len(first)]
