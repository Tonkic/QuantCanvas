from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from quantcanvas.core import Bar
from quantcanvas.market.ccxt_public import CcxtPublicMarket


class FakeExchange:
    name = "Fake Exchange"
    has = {"fetchOHLCV": True, "fetchTicker": True}
    timeframes = {"1m": "1m", "1h": "1h"}
    markets = {
        "BTC/USDT": {"symbol": "BTC/USDT", "active": True, "spot": True},
        "OLD/USDT": {"symbol": "OLD/USDT", "active": False, "spot": True},
        "BTC/USDT:USDT": {
            "symbol": "BTC/USDT:USDT",
            "active": True,
            "spot": False,
        },
    }

    def __init__(self, rows: list[list[float]]) -> None:
        self.rows = rows
        self.closed = False
        self.load_markets_calls = 0
        self.set_markets_calls = 0

    async def load_markets(self) -> None:
        self.load_markets_calls += 1
        return None

    def set_markets(self, markets: dict, currencies: dict | None = None) -> None:
        self.set_markets_calls += 1
        self.markets = markets

    async def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int) -> list[list[float]]:
        return self.rows[-limit:]

    async def fetch_ticker(self, symbol: str) -> dict:
        return {"last": 11, "high": 12, "low": 9, "baseVolume": 100, "percentage": 10}

    async def close(self) -> None:
        self.closed = True


class FakeAdapter:
    exchange_instance: FakeExchange

    def __init__(self, exchange_id: str) -> None:
        self.exchange = self.exchange_instance

    async def close(self) -> None:
        await self.exchange.close()


@pytest.mark.asyncio
async def test_ccxt_catalogue_returns_active_spot_symbols_and_timeframes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    exchange = FakeExchange([[int(start.timestamp() * 1000), 10, 11, 9, 10, 1]])
    FakeAdapter.exchange_instance = exchange
    monkeypatch.setattr("quantcanvas.market.ccxt_public.CcxtMarketData", FakeAdapter)
    monkeypatch.setattr(CcxtPublicMarket, "_validate_exchange", lambda *_: None)
    catalogue = await CcxtPublicMarket().catalogue("fake")
    assert catalogue["symbols"] == ["BTC/USDT"]
    assert catalogue["timeframes"] == ["1m", "1h"]
    assert exchange.closed


@pytest.mark.asyncio
async def test_ccxt_snapshot_excludes_forming_bar_and_normalizes_ticker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    completed_at = now.replace(second=0, microsecond=0) - timedelta(minutes=1)
    forming_at = now.replace(second=0, microsecond=0)
    exchange = FakeExchange(
        [
            [int(completed_at.timestamp() * 1000), 10, 11, 9, 10, 1],
            [int(forming_at.timestamp() * 1000), 10, 12, 9, 11, 1],
        ]
    )
    FakeAdapter.exchange_instance = exchange
    monkeypatch.setattr("quantcanvas.market.ccxt_public.CcxtMarketData", FakeAdapter)
    monkeypatch.setattr(CcxtPublicMarket, "_validate_exchange", lambda *_: None)
    snapshot = await CcxtPublicMarket().snapshot("fake", "BTC/USDT", "1m", 30)
    assert snapshot.exchange == "fake"
    assert snapshot.bars == (
        Bar("BTC/USDT", "1m", completed_at, 10, 11, 9, 10, 1),
    )
    assert snapshot.ticker.last == 11
    assert snapshot.ticker.change_pct_24h == 10
    assert exchange.load_markets_calls == 1
    assert exchange.set_markets_calls == 1
    assert exchange.closed


@pytest.mark.asyncio
async def test_ccxt_snapshot_rejects_symbol_outside_exchange_catalogue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exchange = FakeExchange([])
    FakeAdapter.exchange_instance = exchange
    monkeypatch.setattr("quantcanvas.market.ccxt_public.CcxtMarketData", FakeAdapter)
    monkeypatch.setattr(CcxtPublicMarket, "_validate_exchange", lambda *_: None)
    with pytest.raises(ValueError, match="requested symbol"):
        await CcxtPublicMarket().snapshot("fake", "DOGE/USDT", "1m", 30)
