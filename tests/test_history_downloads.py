from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from connectors.ccxt.market_data import (
    CcxtMarketData,
    DownloadCancelled,
    HistoryDownloadIncomplete,
)
from quantcanvas.core import Bar
from quantcanvas.data import ParquetHistoryStore
from quantcanvas.history.jobs import HistoryDownloadManager


class FakeCcxt:
    class NetworkError(Exception):
        pass

    ExchangeNotAvailable = NetworkError
    RequestTimeout = NetworkError
    DDoSProtection = NetworkError
    RateLimitExceeded = NetworkError


class FakeExchange:
    has = {"fetchOHLCV": True}
    timeframes = {"1m": "1m", "1h": "1h"}
    markets = {"BTC/USDT": {}}

    def __init__(self, pages: list[list[list[float]]]) -> None:
        self.pages = pages
        self.calls: list[int] = []
        self.closed = False

    async def load_markets(self) -> None:
        return None

    async def fetch_ohlcv(
        self, symbol: str, timeframe: str, *, since: int, limit: int
    ) -> list[list[float]]:
        self.calls.append(since)
        return self.pages.pop(0) if self.pages else []

    async def close(self) -> None:
        self.closed = True


def adapter(exchange: FakeExchange) -> CcxtMarketData:
    instance = object.__new__(CcxtMarketData)
    instance.exchange = exchange
    instance._ccxt = FakeCcxt
    return instance


@pytest.mark.asyncio
async def test_download_pages_deduplicates_sorts_and_excludes_forming_bar() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)

    def ms(offset: int) -> int:
        return int((start + timedelta(minutes=offset)).timestamp() * 1000)
    exchange = FakeExchange(
        [
            [[ms(1), 2, 3, 1, 2, 1], [ms(0), 1, 2, 0.5, 1, 1]],
            [[ms(2), 3, 4, 2, 3, 1], [ms(1), 2, 3, 1, 2, 1]],
        ]
    )
    pages = [
        page
        async for page in adapter(exchange).download_pages(
            "BTC/USDT",
            "1m",
            start,
            start + timedelta(minutes=4),
            page_size=2,
            now=lambda: start + timedelta(minutes=3),
        )
    ]
    assert [[bar.timestamp for bar in page] for page in pages] == [
        [start, start + timedelta(minutes=1)],
        [start + timedelta(minutes=2)],
    ]
    assert exchange.calls == [ms(0), ms(2)]


@pytest.mark.asyncio
async def test_download_cancellation_after_network_discards_page() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    cancelled = False

    class CancellingExchange(FakeExchange):
        async def fetch_ohlcv(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            nonlocal cancelled
            cancelled = True
            return self.pages.pop(0)

    exchange = CancellingExchange([[[int(start.timestamp() * 1000), 1, 2, 0.5, 1, 1]]])
    with pytest.raises(DownloadCancelled):
        async for _ in adapter(exchange).download_pages(
            "BTC/USDT",
            "1m",
            start,
            start + timedelta(minutes=2),
            cancelled=lambda: cancelled,
        ):
            raise AssertionError("cancelled page must not be yielded")


@pytest.mark.asyncio
async def test_empty_page_before_end_is_incomplete_not_success() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(HistoryDownloadIncomplete):
        async for _ in adapter(FakeExchange([[]])).download_pages(
            "BTC/USDT", "1m", start, start + timedelta(minutes=2)
        ):
            pass


@pytest.mark.asyncio
async def test_download_end_is_floored_to_completed_timeframe_boundary() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    exchange = FakeExchange(
        [
            [
                [int(start.timestamp() * 1000), 1, 2, 0.5, 1, 1],
                [int((start + timedelta(hours=1)).timestamp() * 1000), 2, 3, 1, 2, 1],
            ]
        ]
    )
    pages = [
        page
        async for page in adapter(exchange).download_pages(
            "BTC/USDT",
            "1h",
            start,
            start + timedelta(hours=2, minutes=37),
            now=lambda: start + timedelta(hours=3),
        )
    ]
    assert [bar.timestamp for bar in pages[0]] == [start, start + timedelta(hours=1)]


def test_history_store_rejects_path_traversal(tmp_path) -> None:
    store = ParquetHistoryStore(tmp_path)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    for symbol, timeframe in [("../BTC/USDT", "1m"), ("BTC/USDT", "../1m"), ("A\\B/C", "1m")]:
        with pytest.raises(ValueError):
            store.append([Bar(symbol, timeframe, now, 1, 2, 0.5, 1, 1)])


def test_history_jobs_are_user_isolated_and_cancel_queued(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path / "data"))
    from quantcanvas.auth import get_auth_service, service

    service.get_auth_service.cache_clear()
    auth = get_auth_service()
    admin = auth.bootstrap("history-admin", "very-secure-password")
    other = auth.create_user("history-other", "very-secure-password", "user")
    manager = HistoryDownloadManager()
    start = datetime.now(UTC) - timedelta(days=2)
    job = manager.create(
        admin["id"],
        exchange="binance",
        symbol="BTC/USDT",
        timeframe="1m",
        start=start,
        end=start + timedelta(hours=1),
        page_size=100,
    )
    assert manager.list(other["id"]) == []
    with pytest.raises(KeyError):
        manager.get(other["id"], job["id"])
    assert manager.cancel(admin["id"], job["id"])["status"] == "cancelled"
    manager.delete(admin["id"], job["id"])
    with pytest.raises(KeyError):
        manager.get(admin["id"], job["id"])
    service.get_auth_service.cache_clear()


def test_gate_history_rejects_start_older_than_public_api_window(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path / "data"))
    from quantcanvas.auth import get_auth_service, service

    service.get_auth_service.cache_clear()
    user = get_auth_service().bootstrap("gate-window-admin", "very-secure-password")
    manager = HistoryDownloadManager()
    end = datetime.now(UTC) - timedelta(minutes=15)
    with pytest.raises(ValueError, match="Gate public history is limited"):
        manager.create(
            user["id"],
            exchange="gate",
            symbol="BTC/USDT",
            timeframe="15m",
            start=end - timedelta(seconds=15 * 60 * 10_001),
            end=end,
            page_size=500,
        )
    service.get_auth_service.cache_clear()
