from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import ccxt

from connectors.ccxt.market_data import CcxtMarketData
from quantcanvas.core import Bar, completed_as_of


class MarketDataUnavailable(RuntimeError):
    """Safe public-market failure without vendor response details."""


@dataclass(frozen=True, slots=True)
class Ticker:
    last: float
    change_pct_24h: float
    high_24h: float
    low_24h: float
    volume_24h: float


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    exchange: str
    symbol: str
    timeframe: str
    source: str
    fetched_at: datetime
    bars: tuple[Bar, ...]
    ticker: Ticker


class CcxtPublicMarket:
    """Public OHLCV catalogue and snapshots for installed CCXT exchanges."""

    def __init__(self, catalogue_ttl: float = 300) -> None:
        self.catalogue_ttl = catalogue_ttl
        self._catalogues: dict[str, tuple[float, dict[str, Any]]] = {}
        self._market_definitions: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    @lru_cache(maxsize=1)
    def exchanges() -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for exchange_id in ccxt.exchanges:
            exchange_class = getattr(ccxt, exchange_id)
            exchange = exchange_class()
            try:
                if exchange.has.get("fetchOHLCV") is True:
                    items.append({"id": exchange_id, "name": exchange.name})
            finally:
                close = getattr(exchange, "close", None)
                if callable(close):
                    close()
        return sorted(items, key=lambda item: (item["name"].lower(), item["id"]))

    async def catalogue(self, exchange_id: str) -> dict[str, Any]:
        self._validate_exchange(exchange_id)
        cached = self._catalogues.get(exchange_id)
        if cached and time.monotonic() - cached[0] < self.catalogue_ttl:
            return cached[1]
        lock = self._locks.setdefault(exchange_id, asyncio.Lock())
        async with lock:
            cached = self._catalogues.get(exchange_id)
            if cached and time.monotonic() - cached[0] < self.catalogue_ttl:
                return cached[1]
            adapter = CcxtMarketData(exchange_id)
            try:
                await adapter.exchange.load_markets()
                if adapter.exchange.has.get("fetchOHLCV") is not True:
                    raise MarketDataUnavailable("exchange does not support OHLCV")
                symbols = sorted(
                    market["symbol"]
                    for market in adapter.exchange.markets.values()
                    if market.get("symbol")
                    and market.get("active") is not False
                    and market.get("spot") is not False
                )
                timeframes = list((adapter.exchange.timeframes or {}).keys())
                if not symbols or not timeframes:
                    raise MarketDataUnavailable("exchange returned no usable markets")
                result = {
                    "exchange": exchange_id,
                    "name": adapter.exchange.name,
                    "symbols": symbols,
                    "timeframes": self._sort_timeframes(timeframes),
                }
                self._market_definitions[exchange_id] = dict(adapter.exchange.markets)
                self._catalogues[exchange_id] = (time.monotonic(), result)
                return result
            except MarketDataUnavailable:
                raise
            except Exception as error:
                raise MarketDataUnavailable("CCXT market catalogue request failed") from error
            finally:
                await adapter.close()

    async def snapshot(
        self, exchange_id: str, symbol: str, timeframe: str, limit: int
    ) -> MarketSnapshot:
        if not 30 <= limit <= 2_000:
            raise ValueError("limit must be between 30 and 2000")
        catalogue = await self.catalogue(exchange_id)
        if symbol not in catalogue["symbols"]:
            raise ValueError("exchange does not support requested symbol")
        if timeframe not in catalogue["timeframes"]:
            raise ValueError("exchange does not support requested timeframe")
        adapter = CcxtMarketData(exchange_id)
        try:
            markets = self._market_definitions.get(exchange_id)
            if markets:
                adapter.exchange.set_markets(markets)
            else:
                await adapter.exchange.load_markets()
            if adapter.exchange.has.get("fetchTicker") is True:
                rows, ticker_payload = await asyncio.gather(
                    adapter.exchange.fetch_ohlcv(symbol, timeframe, limit=limit),
                    adapter.exchange.fetch_ticker(symbol),
                )
            else:
                rows = await adapter.exchange.fetch_ohlcv(
                    symbol, timeframe, limit=limit
                )
                ticker_payload = {}
            fetched_at = datetime.now(UTC)
            raw_bars = tuple(Bar.from_milliseconds(symbol, timeframe, row) for row in rows)
            bars = completed_as_of(raw_bars, fetched_at)
            if not bars:
                raise MarketDataUnavailable("exchange returned no completed OHLCV bars")
            ticker = self._ticker(ticker_payload, bars)
            return MarketSnapshot(
                exchange_id,
                symbol,
                timeframe,
                exchange_id,
                fetched_at,
                bars,
                ticker,
            )
        except (ValueError, MarketDataUnavailable):
            raise
        except Exception as error:
            raise MarketDataUnavailable("CCXT public market request failed") from error
        finally:
            await adapter.close()

    @staticmethod
    def _validate_exchange(exchange_id: str) -> None:
        if exchange_id not in ccxt.exchanges:
            raise ValueError("unsupported CCXT exchange")

    @staticmethod
    def _sort_timeframes(values: list[str]) -> list[str]:
        units = {"s": 1, "m": 60, "h": 3_600, "d": 86_400, "w": 604_800}

        def seconds(value: str) -> tuple[int, str]:
            try:
                return int(value[:-1]) * units[value[-1]], value
            except (KeyError, ValueError):
                return 10**18, value

        return sorted(set(values), key=seconds)

    @staticmethod
    def _ticker(payload: dict[str, Any], bars: tuple[Bar, ...]) -> Ticker:
        last = float(payload.get("last") or bars[-1].close)
        high = float(payload.get("high") or max(bar.high for bar in bars))
        low = float(payload.get("low") or min(bar.low for bar in bars))
        volume = float(payload.get("baseVolume") or sum(bar.volume for bar in bars))
        percentage = payload.get("percentage")
        if percentage is None:
            first = bars[0].open
            percentage = (last / first - 1) * 100 if first else 0
        return Ticker(last, float(percentage), high, low, volume)
