from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.backtest import BacktestConfig, BacktestEngine, risk_position_size
from quantcanvas.core import Bar, TradeAction, TradeIntent
from quantcanvas.strategy import StrategyAnnotation, StrategyContext, StrategyDescriptor


def make_bar(index: int, open_: float, high: float, low: float, close: float) -> Bar:
    return Bar(
        "TEST",
        "1m",
        datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index),
        open_,
        high,
        low,
        close,
        1,
    )


@dataclass(slots=True)
class IntentStrategy:
    intents: dict[int, list[TradeIntent]]
    descriptor: StrategyDescriptor = field(
        default=StrategyDescriptor("fixture", "Fixture", "", "1", (), "tests"), init=False
    )
    name: str = "fixture"
    index: int = field(default=-1, init=False)

    def on_start(self) -> None:
        self.index = -1

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]:
        self.index += 1
        return self.intents.get(self.index, [])

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple[StrategyAnnotation, ...]:
        return ()


def engine() -> BacktestEngine:
    return BacktestEngine(
        BacktestConfig(
            initial_cash=10_000,
            fee_rate=0,
            slippage_rate=0,
            risk_fraction=0.01,
            max_position_fraction=1,
        )
    )


def test_long_bracket_same_bar_is_conservatively_stopped_first() -> None:
    strategy = IntentStrategy(
        {0: [TradeIntent("TEST", TradeAction.ENTER_LONG, 10, "entry", 95, 110)]}
    )
    result = engine().run(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 112, 94, 105)], strategy
    )
    assert [fill.reason for fill in result.fills] == ["entry", "stop_loss_same_bar"]
    assert [fill.price for fill in result.fills] == [100, 95]
    assert result.final_equity == 9_950


def test_long_stop_gap_fills_at_worse_open() -> None:
    strategy = IntentStrategy(
        {0: [TradeIntent("TEST", TradeAction.ENTER_LONG, 10, "entry", 95, 110)]}
    )
    result = engine().run(
        [
            make_bar(0, 100, 101, 99, 100),
            make_bar(1, 100, 104, 98, 103),
            make_bar(2, 90, 92, 85, 88),
        ],
        strategy,
    )
    assert result.fills[-1].reason == "stop_loss_gap"
    assert result.fills[-1].price == 90


def test_long_bracket_stop_can_tighten_before_a_later_bar() -> None:
    strategy = IntentStrategy(
        {
            0: [TradeIntent("TEST", TradeAction.ENTER_LONG, 10, "entry", 90)],
            1: [TradeIntent("TEST", TradeAction.UPDATE_BRACKET, reason="trail", stop_loss=95)],
        }
    )
    result = engine().run(
        [
            make_bar(0, 100, 101, 99, 100),
            make_bar(1, 100, 102, 98, 101),
            make_bar(2, 101, 102, 94, 96),
        ],
        strategy,
    )
    assert [fill.reason for fill in result.fills] == ["entry", "stop_loss"]
    assert result.fills[-1].price == 95


def test_short_bracket_and_take_profit() -> None:
    strategy = IntentStrategy(
        {0: [TradeIntent("TEST", TradeAction.ENTER_SHORT, 5, "short", 105, 90)]}
    )
    result = engine().run(
        [
            make_bar(0, 100, 101, 99, 100),
            make_bar(1, 100, 102, 98, 99),
            make_bar(2, 98, 100, 89, 91),
        ],
        strategy,
    )
    assert [fill.side for fill in result.fills] == ["sell", "buy"]
    assert result.fills[-1].reason == "take_profit"
    assert result.final_equity == 10_050


def test_risk_sizing_respects_budget_and_notional_cap() -> None:
    quantity = risk_position_size(
        equity=100_000,
        risk_fraction=0.01,
        entry_price=100,
        stop_price=98,
        fee_rate=0.001,
        slippage_rate=0,
        max_position_fraction=1,
        lot_size=1,
    )
    assert quantity == 454
    assert quantity * (2 + 198 * 0.001) <= 1_000


def test_risk_sized_intent_requires_stop() -> None:
    strategy = IntentStrategy({0: [TradeIntent("TEST", TradeAction.ENTER_LONG)]})
    with pytest.raises(ValueError, match="require a stop loss"):
        engine().run([make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 101, 99, 100)], strategy)


def test_invalid_bracket_is_rejected_without_fill() -> None:
    strategy = IntentStrategy(
        {0: [TradeIntent("TEST", TradeAction.ENTER_LONG, 1, stop_loss=101, take_profit=99)]}
    )
    result = engine().run(
        [make_bar(0, 100, 101, 99, 100), make_bar(1, 100, 101, 99, 100)], strategy
    )
    assert result.fills == ()


def test_target_position_rebalances_long_exposure_at_the_next_open() -> None:
    strategy = IntentStrategy(
        {
            0: [
                TradeIntent(
                    "TEST",
                    TradeAction.TARGET_POSITION,
                    reason="half exposure",
                    target_fraction=0.5,
                )
            ],
            1: [
                TradeIntent(
                    "TEST",
                    TradeAction.TARGET_POSITION,
                    reason="quarter exposure",
                    target_fraction=0.25,
                )
            ],
        }
    )
    result = engine().run(
        [
            make_bar(0, 100, 101, 99, 100),
            make_bar(1, 100, 101, 99, 100),
            make_bar(2, 100, 101, 99, 100),
        ],
        strategy,
    )

    assert [(fill.side.value, fill.quantity, fill.reason) for fill in result.fills] == [
        ("buy", 50, "half exposure"),
        ("sell", 25, "quarter exposure"),
    ]
    assert result.snapshots[-1].position_quantity == 25


@pytest.mark.parametrize("target", [-0.1, 1.1, float("nan")])
def test_target_position_rejects_invalid_fraction(target: float) -> None:
    with pytest.raises(ValueError, match="target fraction"):
        TradeIntent("TEST", TradeAction.TARGET_POSITION, target_fraction=target)
