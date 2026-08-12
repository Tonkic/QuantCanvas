from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.core import Bar, TradeAction
from quantcanvas.strategy import ObvRsiBreakoutStrategy, StrategyContext, builtin_strategy_registry


def bars_from_closes(closes: list[float], volumes: list[float]) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Bar(
            "TEST",
            "1m",
            start + timedelta(minutes=index),
            close - 0.2,
            close + 0.5,
            close - 0.5,
            close,
            volumes[index],
        )
        for index, close in enumerate(closes)
    ]


def run_strategy(
    closes: list[float],
    volumes: list[float],
    **configuration: object,
) -> tuple[ObvRsiBreakoutStrategy, list]:
    strategy = ObvRsiBreakoutStrategy(
        lookback=5,
        obv_ema_period=3,
        rsi_period=3,
        atr_period=3,
        stop_atr=1,
        target_atr=2,
        **configuration,
    )
    strategy.on_start()
    signals = []
    for bar in bars_from_closes(closes, volumes):
        signals.extend(strategy.on_bar(bar, StrategyContext(1_000, 0)))
    return strategy, signals


def test_obv_rsi_breakout_enters_long_with_atr_bracket_and_risk_sizing() -> None:
    strategy, signals = run_strategy(
        [10, 10.2, 10.4, 10.6, 10.8, 11, 12],
        [1, 2, 3, 4, 5, 6, 20],
        risk_sizing=True,
    )

    assert len(signals) == 1
    signal = signals[0]
    assert signal.action is TradeAction.ENTER_LONG
    assert signal.quantity is None
    assert signal.stop_loss == pytest.approx(10.8333333333)
    assert signal.take_profit == pytest.approx(14.3333333333)
    annotation = strategy.annotations()[0]
    assert annotation.kind == "volume-breakout"
    assert annotation.direction == "bullish"
    assert annotation.price == 11.5


def test_obv_rsi_breakout_enters_fixed_quantity_short() -> None:
    strategy, signals = run_strategy(
        [20, 19.8, 19.6, 19.4, 19.2, 19, 17],
        [1, 2, 3, 4, 5, 6, 20],
        risk_sizing=False,
        order_quantity=2,
    )

    assert len(signals) == 1
    signal = signals[0]
    assert signal.action is TradeAction.ENTER_SHORT
    assert signal.quantity == 2
    assert signal.stop_loss == pytest.approx(18.5)
    assert signal.take_profit == pytest.approx(14)
    assert strategy.annotations()[0].direction == "bearish"


def test_obv_rsi_breakout_rejects_zero_volume_breakout() -> None:
    strategy, signals = run_strategy(
        [10, 10.2, 10.4, 10.6, 10.8, 11, 12],
        [1, 2, 3, 4, 5, 6, 0],
    )
    assert signals == []
    assert strategy.annotations() == ()


def test_obv_rsi_breakout_is_prefix_stable_and_resets_cleanly() -> None:
    prefix = bars_from_closes(
        [10, 10.2, 10.4, 10.6, 10.8, 11, 12],
        [1, 2, 3, 4, 5, 6, 20],
    )
    future = bars_from_closes([13, 14], [30, 40])
    future = [
        Bar(
            item.symbol,
            item.timeframe,
            prefix[-1].timestamp + timedelta(minutes=index + 1),
            item.open,
            item.high,
            item.low,
            item.close,
            item.volume,
        )
        for index, item in enumerate(future)
    ]
    strategy = ObvRsiBreakoutStrategy(
        lookback=5,
        obv_ema_period=3,
        rsi_period=3,
        atr_period=3,
    )

    def replay(bars: list[Bar]) -> tuple[list, tuple]:
        strategy.on_start()
        signals = []
        for bar in bars:
            signals.extend(strategy.on_bar(bar, StrategyContext(1_000, 0)))
        return signals, strategy.annotations()

    prefix_result = replay(prefix)
    extended_result = replay(prefix + future)
    reset_result = replay(prefix)
    prefix_end = int(prefix[-1].timestamp.timestamp() * 1000)

    assert prefix_result == reset_result
    assert prefix_result[0] == extended_result[0][: len(prefix_result[0])]
    assert prefix_result[1] == tuple(
        item for item in extended_result[1] if item.timestamp <= prefix_end
    )


@pytest.mark.parametrize(
    ("rsi_short", "rsi_long"),
    [(50, 55), (45, 50), (55, 45)],
)
def test_obv_rsi_breakout_validates_rsi_threshold_order(
    rsi_short: float, rsi_long: float
) -> None:
    with pytest.raises(ValueError, match="rsi_short < 50 < rsi_long"):
        ObvRsiBreakoutStrategy(rsi_short=rsi_short, rsi_long=rsi_long)


def test_obv_rsi_breakout_registry_enforces_catalogue_bounds() -> None:
    registry = builtin_strategy_registry()
    strategy = registry.create("obv-rsi-breakout", {"lookback": 3})
    assert isinstance(strategy, ObvRsiBreakoutStrategy)
    with pytest.raises(ValueError, match="at least 3"):
        registry.create("obv-rsi-breakout", {"lookback": 2})
