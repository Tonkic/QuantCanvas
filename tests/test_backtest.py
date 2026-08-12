from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.backtest import BacktestConfig, BacktestEngine
from quantcanvas.core import Bar, TradeAction, TradeIntent
from quantcanvas.strategy import SmaCrossStrategy


def make_bars(prices: list[float]) -> list[Bar]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar("TEST", "1d", start + timedelta(days=index), price, price, price, price, 1)
        for index, price in enumerate(prices)
    ]


def test_sma_cross_backtest_buys_and_sells() -> None:
    prices = [10, 10, 9, 8, 9, 11, 12, 10, 8, 7]
    result = BacktestEngine(BacktestConfig(initial_cash=1_000, fee_rate=0, slippage_rate=0)).run(
        make_bars(prices), SmaCrossStrategy(2, 3, 10)
    )

    assert [fill.side for fill in result.fills] == ["buy", "sell"]
    assert result.final_equity == 950
    assert result.return_pct == pytest.approx(-5)
    assert result.max_drawdown_pct == pytest.approx(5)


def test_signal_fills_at_next_bar_open() -> None:
    bars = make_bars([10, 10, 9, 8, 9, 11, 12])
    buy_signal_bar = bars[5]
    next_bar = bars[6]
    next_bar = Bar(
        next_bar.symbol,
        next_bar.timeframe,
        next_bar.timestamp,
        50,
        50,
        12,
        12,
        next_bar.volume,
    )
    result = BacktestEngine(BacktestConfig(initial_cash=1_000, fee_rate=0, slippage_rate=0)).run(
        [*bars[:6], next_bar], SmaCrossStrategy(2, 3, 1)
    )

    assert buy_signal_bar.close == 11
    assert result.fills[0].timestamp == next_bar.timestamp
    assert result.fills[0].price == 50


def test_backtest_rejects_mixed_timeframes_and_duplicate_timestamps() -> None:
    bars = make_bars([10, 11, 12])
    mixed = Bar(
        bars[1].symbol,
        "1h",
        bars[1].timestamp,
        bars[1].open,
        bars[1].high,
        bars[1].low,
        bars[1].close,
        bars[1].volume,
    )
    engine = BacktestEngine()
    with pytest.raises(ValueError, match="one symbol and one source timeframe"):
        engine.run([bars[0], mixed, bars[2]], SmaCrossStrategy(1, 2, 1))
    with pytest.raises(ValueError, match="duplicate bar timestamp"):
        engine.run([bars[0], bars[0], bars[1]], SmaCrossStrategy(1, 2, 1))


def test_strategy_exit_order_is_filled_and_linked_to_its_fill() -> None:
    result = BacktestEngine(
        BacktestConfig(initial_cash=1_000, fee_rate=0, slippage_rate=0)
    ).run(make_bars([10, 10, 9, 8, 9, 11, 12, 10, 8, 7]), SmaCrossStrategy(2, 3, 1))
    assert [order.status for order in result.orders] == ["filled", "filled"]
    assert [order.fill_sequence for order in result.orders] == [1, 2]


class WrongSymbolStrategy:
    descriptor = SmaCrossStrategy().descriptor

    def on_start(self) -> None:
        pass

    def on_bar(self, _bar: Bar, _context: object) -> list[TradeIntent]:
        return [TradeIntent("OTHER", TradeAction.ENTER_LONG, 1)]

    def on_stop(self) -> None:
        pass

    def annotations(self) -> tuple:
        return ()


def test_backtest_rejects_cross_symbol_strategy_intent() -> None:
    with pytest.raises(ValueError, match="intent symbol OTHER does not match TEST"):
        BacktestEngine().run(make_bars([10]), WrongSymbolStrategy())
