from datetime import UTC, datetime

import pytest

from quantcanvas.core import Bar, Event, EventBus, TradeAction, TradeIntent
from quantcanvas.indicator import sma


def test_bar_rejects_naive_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        Bar("BTC/USDT", "1m", datetime.now(), 1, 2, 0.5, 1.5)


def test_bar_rejects_non_finite_prices() -> None:
    with pytest.raises(ValueError, match="finite"):
        Bar("BTC/USDT", "1m", datetime.now(UTC), 1, float("nan"), 0.5, 1)


def test_sma_aligns_warmup_values() -> None:
    assert sma([1, 2, 3, 4], 3) == (None, None, 2, 3)


def test_event_bus_can_unsubscribe() -> None:
    received: list[int] = []
    bus = EventBus()
    unsubscribe = bus.subscribe("bar", lambda event: received.append(event.payload))
    bus.publish(Event("bar", 1, datetime.now(UTC)))
    unsubscribe()
    bus.publish(Event("bar", 2, datetime.now(UTC)))
    assert received == [1]


def test_exit_intent_rejects_bracket() -> None:
    with pytest.raises(ValueError, match="exit intents"):
        TradeIntent("BTC/USDT", TradeAction.EXIT, stop_loss=90)
