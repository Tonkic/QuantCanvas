from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

from quantcanvas.core import Bar, Timeframe

SYMBOL_PATTERN = re.compile(
    r"^[A-Z0-9][A-Z0-9._-]{0,31}/[A-Z0-9][A-Z0-9._-]{0,31}(?::[A-Z0-9][A-Z0-9._-]{0,31})?$"
)


class DownloadCancelled(Exception):
    """Raised after a cooperative cancellation check."""


class HistoryDownloadIncomplete(RuntimeError):
    """Raised when an exchange cannot cover the requested interval."""


def validate_market_request(exchange_id: str, symbol: str, timeframe: str) -> Timeframe:
    try:
        import ccxt
    except ImportError as error:
        raise RuntimeError("CCXT is required by QuantCanvas") from error
    if exchange_id not in ccxt.exchanges:
        raise ValueError("unsupported CCXT exchange")
    if not SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError("invalid CCXT symbol")
    return Timeframe.parse(timeframe)


class CcxtMarketData:
    """CCXT public-market adapter; vendor objects never leave this module."""

    def __init__(
        self,
        exchange_id: str,
        *,
        exchange_factory: Callable[[dict[str, Any]], Any] | None = None,
        **exchange_options: Any,
    ) -> None:
        try:
            import ccxt.async_support as ccxt
        except ImportError as error:
            raise RuntimeError("CCXT is required by QuantCanvas") from error
        if exchange_id not in ccxt.exchanges:
            raise ValueError("unsupported CCXT exchange")
        exchange_class = exchange_factory or getattr(ccxt, exchange_id)
        self.exchange = exchange_class({"enableRateLimit": True, **exchange_options})
        self._ccxt = ccxt

    async def close(self) -> None:
        await self.exchange.close()

    async def get_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Bar]:
        since = int(start.timestamp() * 1000) if start else None
        rows = await self.exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
        bars = [Bar.from_milliseconds(symbol, timeframe, row) for row in rows]
        return [bar for bar in bars if end is None or bar.timestamp <= end]

    async def download_pages(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        *,
        page_size: int = 500,
        max_pages: int = 10_000,
        max_bars: int = 2_000_000,
        retry_count: int = 3,
        cancelled: Callable[[], bool] = lambda: False,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> AsyncIterator[list[Bar]]:
        interval = Timeframe.parse(timeframe)
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("history timestamps must be timezone-aware")
        if start >= end:
            raise ValueError("history start must be before end")
        if not 1 <= page_size <= 1_000:
            raise ValueError("page size must be between 1 and 1000")
        if max_pages < 1 or max_bars < 1:
            raise ValueError("download limits must be positive")

        await self.exchange.load_markets()
        if self.exchange.has.get("fetchOHLCV") is not True:
            raise ValueError("exchange does not support OHLCV history")
        available = self.exchange.timeframes or {}
        if timeframe not in available:
            raise ValueError("exchange does not support requested timeframe")
        if symbol not in self.exchange.markets:
            raise ValueError("exchange does not support requested symbol")

        cursor = int(start.timestamp() * 1_000)
        completed_end = interval.floor(end)
        end_ms = int(completed_end.timestamp() * 1_000)
        if cursor >= end_ms:
            raise ValueError("history range contains no completed bars")
        interval_ms = interval.seconds * 1_000
        pages = 0
        total = 0
        while cursor < end_ms:
            if cursor + interval_ms > min(end_ms, int(now().timestamp() * 1_000)):
                break
            if cancelled():
                raise DownloadCancelled
            if pages >= max_pages or total >= max_bars:
                raise ValueError("history download safety limit reached")
            rows = await self._fetch_page(
                symbol, timeframe, cursor, min(page_size, max_bars - total), retry_count
            )
            if cancelled():
                raise DownloadCancelled
            pages += 1
            if not rows:
                raise HistoryDownloadIncomplete(
                    "exchange returned no OHLCV before the requested end"
                )

            cutoff_ms = min(end_ms, int(now().timestamp() * 1_000))
            page: list[Bar] = []
            page_timestamps: set[int] = set()
            for row in sorted(rows, key=lambda item: int(item[0])):
                if len(row) < 6:
                    raise ValueError("exchange returned an invalid OHLCV row")
                timestamp = int(row[0])
                if (
                    timestamp in page_timestamps
                    or timestamp < cursor
                    or timestamp + interval_ms > cutoff_ms
                ):
                    continue
                bar = Bar.from_milliseconds(symbol, timeframe, row)
                page_timestamps.add(timestamp)
                page.append(bar)
            if not page:
                raise HistoryDownloadIncomplete(
                    "exchange returned a non-progressing OHLCV page"
                )
            total += len(page)
            cursor = int(page[-1].timestamp.timestamp() * 1_000) + interval_ms
            yield page
            if cursor >= end_ms:
                break
        if cursor < min(end_ms, int(interval.floor(now()).timestamp() * 1_000)):
            raise HistoryDownloadIncomplete(
                "exchange did not reach the requested history end"
            )

    async def _fetch_page(
        self,
        symbol: str,
        timeframe: str,
        since: int,
        limit: int,
        retry_count: int,
    ) -> list[list[float]]:
        transient = (
            self._ccxt.NetworkError,
            self._ccxt.ExchangeNotAvailable,
            self._ccxt.RequestTimeout,
            self._ccxt.DDoSProtection,
            self._ccxt.RateLimitExceeded,
        )
        for attempt in range(retry_count + 1):
            try:
                return await self.exchange.fetch_ohlcv(
                    symbol, timeframe, since=since, limit=limit
                )
            except transient:
                if attempt >= retry_count:
                    raise
                await asyncio.sleep(min(2**attempt, 8))
        return []

    async def stream_bars(self, symbol: str, timeframe: str) -> AsyncIterator[Bar]:
        last_timestamp: datetime | None = None
        while True:
            bars = await self.get_bars(symbol, timeframe, limit=2)
            for bar in bars:
                if last_timestamp is None or bar.timestamp > last_timestamp:
                    last_timestamp = bar.timestamp
                    yield bar
            await asyncio.sleep(max(getattr(self.exchange, "rateLimit", 1000) / 1000, 1))
