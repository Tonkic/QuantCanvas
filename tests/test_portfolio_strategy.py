from datetime import UTC, datetime, timedelta

from quantcanvas.core import Bar, TradeAction
from quantcanvas.strategy import MultiTrendVolTargetStrategy, StrategyContext


def make_bar(index: int, close: float) -> Bar:
    return Bar(
        "BTC/USDT",
        "1h",
        datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=index),
        close,
        close * 1.001,
        close * 0.999,
        close,
        1,
    )


def test_multi_trend_vol_target_caps_a_full_bullish_vote_at_one() -> None:
    strategy = MultiTrendVolTargetStrategy(
        trend_fast=2,
        trend_medium=3,
        trend_slow=4,
        trend_long=5,
        volatility_window=3,
        target_volatility=0.15,
        rebalance_bars=1,
    )
    strategy.on_start()

    intents = []
    for index, close in enumerate((100, 101, 102, 103, 104, 105)):
        intents.extend(strategy.on_bar(make_bar(index, close), StrategyContext(10_000, 0)))

    assert len(intents) == 2
    assert intents[-1].action is TradeAction.TARGET_POSITION
    assert intents[-1].target_fraction == 1


def test_multi_trend_vol_target_waits_for_the_rebalance_interval() -> None:
    strategy = MultiTrendVolTargetStrategy(
        trend_fast=2,
        trend_medium=3,
        trend_slow=4,
        trend_long=5,
        volatility_window=3,
        target_volatility=0.15,
        rebalance_bars=3,
    )
    strategy.on_start()

    generated = []
    for index, close in enumerate((100, 101, 102, 103, 104, 105, 106, 107)):
        current = strategy.on_bar(make_bar(index, close), StrategyContext(10_000, 0))
        if current:
            generated.append((index, current[0]))

    assert [index for index, _ in generated] == [4, 7]


def test_multi_trend_vol_target_holds_cash_below_the_vote_threshold() -> None:
    strategy = MultiTrendVolTargetStrategy(
        trend_fast=2,
        trend_medium=3,
        trend_slow=4,
        trend_long=5,
        volatility_window=3,
        target_volatility=0.15,
        rebalance_bars=1,
        minimum_trend_votes=4,
    )
    strategy.on_start()

    intent = None
    for index, close in enumerate((100, 100, 100, 100, 101, 100.6)):
        current = strategy.on_bar(make_bar(index, close), StrategyContext(10_000, 0))
        if current:
            intent = current[0]

    assert intent is not None
    assert intent.target_fraction == 0
