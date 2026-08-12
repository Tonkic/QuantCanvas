from datetime import UTC, datetime, timedelta

from quantcanvas.core import Bar, TradeAction
from quantcanvas.strategy import (
    DynamicMacdTrendStrategy,
    KeltnerProfitRunnerStrategy,
    StrategyContext,
)


def bars(closes: list[float]) -> list[Bar]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar(
            "BTC/USDT",
            "1h",
            start + timedelta(hours=index),
            close,
            close + 1,
            close - 1,
            close,
            100,
        )
        for index, close in enumerate(closes)
    ]


def test_dynamic_macd_trend_emits_risk_sized_long_with_swing_stop() -> None:
    strategy = DynamicMacdTrendStrategy(
        macd_fast_period=2,
        macd_slow_period=5,
        macd_signal_period=2,
        fast_ema_period=3,
        slow_ema_period=6,
        atr_period=2,
        swing_lookback=3,
        atr_stop_buffer=0.5,
        minimum_atr=0,
        risk_sizing=True,
    )
    strategy.on_start()
    intents = []
    for bar in bars(
        [
            100,
            99,
            103,
            101,
            105,
            102,
            101,
            99,
            96,
            100,
            103,
            107,
            106,
            110,
            109,
            107,
            105,
            104,
            103,
            106,
            110,
        ]
    ):
        intents.extend(strategy.on_bar(bar, StrategyContext(100_000, 0)))
    assert intents
    assert all(intent.action is TradeAction.ENTER_LONG for intent in intents)
    assert intents[0].quantity is None
    assert intents[0].stop_loss is not None
    assert intents[0].stop_loss < 110


def test_keltner_runner_enters_on_volume_confirmed_breakout_with_hard_stop() -> None:
    strategy = KeltnerProfitRunnerStrategy(
        ema_period=3,
        range_ema_period=3,
        channel_multiplier=0.2,
        volume_multiplier=1.2,
        hard_stop_pct=0.06,
        profit_activation_pct=0.10,
        order_quantity=0.5,
    )
    strategy.on_start()
    intents = []
    values = bars([100, 100, 100, 100, 100, 100, 106, 112])
    volumes = [10, 10, 10, 10, 10, 10, 30, 30]
    for bar, volume in zip(values, volumes, strict=True):
        enriched = Bar(
            bar.symbol, bar.timeframe, bar.timestamp, bar.open, bar.high, bar.low, bar.close, volume
        )
        intents.extend(strategy.on_bar(enriched, StrategyContext(100_000, 0)))
    assert intents
    assert intents[-1].action is TradeAction.ENTER_LONG
    assert intents[-1].quantity == 0.5
    assert intents[-1].stop_loss == 112 * 0.94


def test_keltner_runner_holds_middle_break_after_profit_activation() -> None:
    strategy = KeltnerProfitRunnerStrategy(
        ema_period=3,
        range_ema_period=3,
        channel_multiplier=0.2,
        volume_multiplier=1.2,
        hard_stop_pct=0.06,
        profit_activation_pct=0.10,
    )
    strategy.on_start()
    sequence = bars([100, 100, 100, 100, 100, 100, 106, 112])
    volumes = [10, 10, 10, 10, 10, 10, 30, 30]
    for bar, volume in zip(sequence, volumes, strict=True):
        strategy.on_bar(
            Bar(
                bar.symbol,
                bar.timeframe,
                bar.timestamp,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                volume,
            ),
            StrategyContext(100_000, 0),
        )
    activated = Bar(
        "BTC/USDT", "1h", sequence[-1].timestamp + timedelta(hours=1), 124, 125, 123, 124, 20
    )
    assert strategy.on_bar(activated, StrategyContext(100_000, 0.1)) == []
    pullback = Bar(
        "BTC/USDT", "1h", activated.timestamp + timedelta(hours=1), 113, 114, 112, 113, 20
    )
    assert strategy.on_bar(pullback, StrategyContext(100_000, 0.1)) == []
