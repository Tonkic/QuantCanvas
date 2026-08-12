from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.core import Bar, CompletedBarHistory
from quantcanvas.strategy import (
    ChannelBreakoutStrategy,
    SmcStructureStrategy,
    StrategyContext,
    builtin_strategy_registry,
)


def bars_from_ohlc(rows: list[tuple[float, float, float, float]]) -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Bar("TEST", "1m", start + timedelta(minutes=index), *row, 1)
        for index, row in enumerate(rows)
    ]


def test_registry_supplies_defaults_and_rejects_unknown_parameters() -> None:
    registry = builtin_strategy_registry()
    strategy = registry.create("smc-structure", {"swing_length": 2})
    assert isinstance(strategy, SmcStructureStrategy)
    assert strategy.setup_window == 12
    try:
        registry.create("smc-structure", {"invented": 1})
    except ValueError as error:
        assert "unknown strategy parameters" in str(error)
    else:
        raise AssertionError("unknown parameter must be rejected")


def test_smc_detects_fvg_swing_sweep_and_structure_break() -> None:
    bars = bars_from_ohlc(
        [
            (9, 10, 8.5, 9.5),
            (9.5, 12, 8, 11),
            (11, 15, 11, 14),
            (14, 14.5, 10, 11),
            (11, 13, 7.5, 9),  # sell-side liquidity sweep below swing low
            (10.5, 16, 10.2, 15.5),  # close above confirmed swing high
        ]
    )
    strategy = SmcStructureStrategy(
        swing_length=1, setup_window=4, order_quantity=1, risk_sizing=False
    )
    strategy.on_start()
    signals = []
    for bar in bars:
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    annotations = strategy.annotations()
    assert any(item.kind == "swing" and item.direction == "high" for item in annotations)
    assert any(
        item.kind == "liquidity-sweep" and item.direction == "bullish" for item in annotations
    )
    assert any(
        item.kind in {"bos", "choch"} and item.direction == "bullish" for item in annotations
    )
    assert any(item.kind == "fvg" for item in annotations)
    assert len(signals) == 1
    assert "sweep + structure break" in signals[0].reason
    assert signals[0].stop_loss == 7.5
    assert signals[0].take_profit == 31.5


def test_smc_bearish_chain_creates_risk_sized_short_bracket() -> None:
    bars = bars_from_ohlc(
        [
            (11, 12, 10.5, 11),
            (11, 13, 10, 12),
            (12, 12.5, 8, 9),
            (9, 11, 8.5, 10),
            (10, 13.5, 9, 12),  # buy-side sweep above swing high
            (12, 12.2, 7, 7.5),  # close below confirmed swing low
        ]
    )
    strategy = SmcStructureStrategy(swing_length=1, setup_window=4, risk_reward=1)
    strategy.on_start()
    signals = []
    for bar in bars:
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    assert len(signals) == 1
    assert signals[0].action.value == "enter_short"
    assert signals[0].quantity is None
    assert signals[0].stop_loss == 13.5
    assert signals[0].take_profit == 1.5


def test_smc_sweep_requires_close_back_inside_liquidity_level() -> None:
    bars = bars_from_ohlc([(10, 11, 9, 10), (10, 12, 10, 11), (11, 11.5, 8, 8.5)])
    strategy = SmcStructureStrategy(swing_length=1)
    strategy.on_start()
    for bar in bars:
        strategy.on_bar(bar, StrategyContext(1000, 0))
    assert not any(item.kind == "liquidity-sweep" for item in strategy.annotations())


def test_channel_breakout_uses_only_prior_bars() -> None:
    strategy = ChannelBreakoutStrategy(lookback=3, breakout_buffer=0, order_quantity=2)
    strategy.on_start()
    signals = []
    for bar in bars_from_ohlc(
        [(10, 11, 9, 10), (10, 12, 9, 11), (11, 13, 10, 12), (12, 15, 12, 14)]
    ):
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    assert len(signals) == 1
    assert signals[0].quantity == 2
    assert strategy.annotations()[0].price == 13


def test_boolean_strategy_parameter_remains_boolean() -> None:
    strategy = builtin_strategy_registry().create("smc-structure", {"require_fvg": True})
    assert isinstance(strategy, SmcStructureStrategy)
    assert strategy.require_fvg is True


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "2"])
def test_number_strategy_parameter_rejects_non_finite_or_non_numeric_values(value: object) -> None:
    with pytest.raises(ValueError, match="finite number"):
        builtin_strategy_registry().create("smc-structure", {"risk_reward": value})


def test_higher_timeframe_parameter_is_validated_as_a_choice() -> None:
    registry = builtin_strategy_registry()
    strategy = registry.create("smc-structure", {"higher_timeframe": "15m"})
    assert isinstance(strategy, SmcStructureStrategy)
    assert strategy.higher_timeframe == "15m"
    with pytest.raises(ValueError, match="must be one of"):
        registry.create("smc-structure", {"higher_timeframe": "2h"})


def test_smc_higher_timeframe_bias_sees_only_closed_bars() -> None:
    strategy = SmcStructureStrategy(swing_length=1, higher_timeframe="5m")
    strategy.on_start()
    bars = bars_from_ohlc(
        [(10, 11, 9, 10), (10, 13, 9, 12), (12, 12, 8, 9), (9, 10, 8, 9), (9, 11, 8, 10)]
    )
    for index, bar in enumerate(bars):
        context = StrategyContext(1000, 0, CompletedBarHistory(tuple(bars[: index + 1])))
        strategy.on_bar(bar, context)
        assert not any(item.kind == "htf-bias" for item in strategy.annotations())


def test_smc_publishes_higher_timeframe_bias_at_bucket_close_not_before() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    higher_rows = [
        (9, 10, 8, 9),
        (9, 12, 9, 11),
        (11, 11, 9, 10),
        (10, 14, 10, 13),
    ]
    bars = [
        Bar("TEST", "1m", start + timedelta(minutes=index * 5 + offset), *row, 1)
        for index, row in enumerate(higher_rows)
        for offset in range(5)
    ]
    strategy = SmcStructureStrategy(swing_length=1, higher_timeframe="5m")
    strategy.on_start()
    bias = []
    for index, bar in enumerate(bars):
        strategy.on_bar(
            bar,
            StrategyContext(1000, 0, CompletedBarHistory(tuple(bars[: index + 1]))),
        )
        bias = [item for item in strategy.annotations() if item.kind == "htf-bias"]
        if index < 19:
            assert bias == []

    assert len(bias) == 1
    assert bias[0].direction == "bullish"
    assert bias[0].timestamp == int(bars[19].timestamp.timestamp() * 1000)


def test_smc_rejects_non_higher_timeframe_at_runtime() -> None:
    strategy = SmcStructureStrategy(higher_timeframe="1m")
    strategy.on_start()
    bar = bars_from_ohlc([(10, 11, 9, 10)])[0]
    with pytest.raises(ValueError, match="must be greater than source"):
        strategy.on_bar(bar, StrategyContext(1000, 0, CompletedBarHistory((bar,))))


def test_smc_order_block_mode_waits_for_retest_and_marks_discount_zone() -> None:
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        atr_period=2,
        displacement_atr=0.1,
        order_quantity=1,
        risk_sizing=False,
        entry_mode="order-block-retest",
    )
    strategy.on_start()
    signals = []
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (14.7, 16.5, 14.6, 16),
        (15, 15.5, 10.5, 12),
    ]
    for index, bar in enumerate(bars_from_ohlc(rows)):
        current = strategy.on_bar(bar, StrategyContext(1000, 0))
        if index < len(rows) - 1:
            assert current == []
        signals.extend(current)
    assert len(signals) == 1
    assert signals[0].reason == "SMC qualified bullish order-block retest"
    annotations = strategy.annotations()
    block = next(item for item in annotations if item.kind == "order-block")
    assert block.direction == "bullish"
    assert block.price == 7.5
    assert block.price_end == 13
    assert any(item.kind == "value-zone" and item.label == "Discount zone" for item in annotations)


def test_smc_invalidated_order_block_becomes_breaker_and_does_not_enter() -> None:
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        atr_period=2,
        displacement_atr=0.1,
        risk_sizing=False,
        entry_mode="order-block-retest",
    )
    strategy.on_start()
    signals = []
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (14.7, 16.5, 14.6, 16),
        (12, 12.5, 6.5, 7),
    ]
    for bar in bars_from_ohlc(rows):
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    assert signals == []
    assert any(
        item.kind == "breaker" and item.direction == "bearish"
        for item in strategy.annotations()
    )


def test_smc_order_block_requires_post_sweep_fvg_and_displacement() -> None:
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),  # FVG occurs before the sweep and is not eligible
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (9, 16.5, 8.8, 15.5),  # structure break without a post-sweep FVG
    ]
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        atr_period=2,
        displacement_atr=0.1,
        entry_mode="order-block-retest",
    )
    strategy.on_start()
    for bar in bars_from_ohlc(rows):
        assert strategy.on_bar(bar, StrategyContext(1000, 0)) == []
    assert not any(item.kind == "order-block" for item in strategy.annotations())

    weak = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        atr_period=2,
        displacement_atr=5,
        entry_mode="order-block-retest",
    )
    weak.on_start()
    valid_fvg_rows = rows[:-1] + [(14.7, 16.5, 14.6, 16)]
    for bar in bars_from_ohlc(valid_fvg_rows):
        assert weak.on_bar(bar, StrategyContext(1000, 0)) == []
    assert not any(item.kind == "order-block" for item in weak.annotations())


def test_smc_structure_break_mode_is_not_blocked_by_strict_order_block_filters() -> None:
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (9, 16.5, 8.8, 15.5),
    ]
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        atr_period=2,
        displacement_atr=5,
        entry_mode="structure-break",
        risk_sizing=False,
    )
    strategy.on_start()
    signals = []
    for bar in bars_from_ohlc(rows):
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    assert len(signals) == 1
    assert signals[0].action.value == "enter_long"


def test_smc_required_fvg_must_form_after_the_liquidity_sweep() -> None:
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),  # bullish FVG before the sweep
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (9, 16.5, 8.8, 15.5),
    ]
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=4,
        require_fvg=True,
        entry_mode="structure-break",
    )
    strategy.on_start()

    signals = []
    for bar in bars_from_ohlc(rows):
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))

    assert signals == []


def test_smc_prefix_is_stable_and_on_start_resets_state() -> None:
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (10.5, 16, 10.2, 15.5),
    ]
    prefix = bars_from_ohlc(rows)
    future = bars_from_ohlc([(15, 17, 14, 16), (16, 18, 15, 17)])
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
    strategy = SmcStructureStrategy(swing_length=1, setup_window=4)

    def replay(bars: list[Bar]) -> tuple[list, tuple]:
        strategy.on_start()
        signals = []
        for bar in bars:
            signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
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


def test_smc_optional_pullback_filter_requires_confirmed_post_block_swings() -> None:
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=12,
        atr_period=2,
        displacement_atr=0.1,
        risk_sizing=False,
        entry_mode="order-block-retest",
        minimum_pullbacks=2,
    )
    strategy.on_start()
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (14.7, 16.5, 14.6, 16),  # create bullish OB
        (16, 17, 14, 16),
        (16, 16.5, 13.5, 14.5),  # first candidate pullback
        (14.5, 16.2, 14.2, 15.8),  # confirms first Swing Low
        (15.8, 16, 13.8, 14.6),  # second candidate pullback
        (14.6, 16.1, 14.5, 15.7),  # confirms second Swing Low
        (15, 15.5, 10.5, 12),  # retest after two confirmations
    ]
    signals = []
    for index, bar in enumerate(bars_from_ohlc(rows)):
        current = strategy.on_bar(bar, StrategyContext(1000, 0))
        if index < len(rows) - 1:
            assert current == []
        signals.extend(current)

    assert len(signals) == 1
    assert signals[0].reason == "SMC qualified bullish order-block retest"
    pullbacks = [item for item in strategy.annotations() if item.kind == "pullback"]
    assert [item.label for item in pullbacks] == [
        "Confirmed pullback 1/2",
        "Confirmed pullback 2/2",
    ]
    assert [item.price for item in pullbacks] == [13.5, 13.8]


def test_smc_pullback_filter_blocks_direct_order_block_touch() -> None:
    strategy = SmcStructureStrategy(
        swing_length=1,
        setup_window=6,
        atr_period=2,
        displacement_atr=0.1,
        entry_mode="order-block-retest",
        minimum_pullbacks=2,
    )
    strategy.on_start()
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (14.7, 16.5, 14.6, 16),
        (15, 15.5, 10.5, 12),
    ]
    signals = []
    for bar in bars_from_ohlc(rows):
        signals.extend(strategy.on_bar(bar, StrategyContext(1000, 0)))
    assert signals == []
    assert not any(item.kind == "pullback" for item in strategy.annotations())
