from __future__ import annotations

import asyncio
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from connectors.ccxt.market_data import (
    CcxtMarketData,
    DownloadCancelled,
    HistoryDownloadIncomplete,
    validate_market_request,
)
from quantcanvas.auth.database import connect, initialize
from quantcanvas.core import Timeframe
from quantcanvas.data import ParquetHistoryStore

MarketFactory = Callable[[str], CcxtMarketData]


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).astimezone(UTC).isoformat()


def _job(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "exchange": row["exchange"],
        "symbol": row["symbol"],
        "timeframe": row["timeframe"],
        "start_at": row["start_at"],
        "end_at": row["end_at"],
        "cursor_at": row["cursor_at"],
        "status": row["status"],
        "page_size": row["page_size"],
        "rows_downloaded": row["rows_downloaded"],
        "pages_downloaded": row["pages_downloaded"],
        "error_code": row["error_code"],
        "error_message": row["error_message"],
        "cancel_requested": bool(row["cancel_requested"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


class HistoryDownloadManager:
    """One-process durable worker for public CCXT candle downloads."""

    def __init__(
        self,
        market_factory: MarketFactory = CcxtMarketData,
        store_factory: Callable[[], ParquetHistoryStore] = ParquetHistoryStore,
    ) -> None:
        self.market_factory = market_factory
        self.store_factory = store_factory
        self._worker: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._stopping = False
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        initialize()
        self._loop = asyncio.get_running_loop()
        with connect() as connection:
            now = _iso()
            connection.execute(
                """UPDATE history_download_jobs
                SET status='cancelled',updated_at=?,finished_at=?
                WHERE status IN ('running','cancelling') AND cancel_requested=1""",
                (now, now),
            )
            connection.execute(
                """UPDATE history_download_jobs
                SET status='queued',updated_at=?,started_at=NULL
                WHERE status IN ('running','cancelling') AND cancel_requested=0""",
                (now,),
            )
        self._stopping = False
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="history-download-worker")
        self._notify()

    async def stop(self) -> None:
        self._stopping = True
        self._notify()
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self._loop = None

    def create(
        self,
        user_id: int,
        *,
        exchange: str,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        page_size: int,
    ) -> dict[str, Any]:
        interval = validate_market_request(exchange, symbol, timeframe)
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("history timestamps must be timezone-aware")
        start = start.astimezone(UTC)
        end = end.astimezone(UTC)
        if start >= end:
            raise ValueError("history start must be before end")
        if end > _now():
            raise ValueError("history end cannot be in the future")
        if exchange == "gate" and start < _now() - interval.duration * 10_000:
            raise ValueError(
                "Gate public history is limited to the latest 10,000 candles; "
                "choose a later start or use Binance.US for longer history"
            )
        if not 1 <= page_size <= 1_000:
            raise ValueError("page size must be between 1 and 1000")
        job_id = uuid.uuid4().hex
        now = _iso()
        initialize()
        with connect() as connection:
            connection.execute(
                """INSERT INTO history_download_jobs
                (id,user_id,exchange,symbol,timeframe,start_at,end_at,status,page_size,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,'queued',?,?,?)""",
                (
                    job_id,
                    user_id,
                    exchange,
                    symbol,
                    timeframe,
                    _iso(start),
                    _iso(end),
                    page_size,
                    now,
                    now,
                ),
            )
        self._notify()
        return self.get(user_id, job_id)

    def list(self, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        initialize()
        with connect() as connection:
            rows = connection.execute(
                """SELECT * FROM history_download_jobs WHERE user_id=?
                ORDER BY created_at DESC LIMIT ?""",
                (user_id, limit),
            ).fetchall()
        return [_job(row) for row in rows]

    def get(self, user_id: int, job_id: str) -> dict[str, Any]:
        initialize()
        with connect() as connection:
            row = connection.execute(
                "SELECT * FROM history_download_jobs WHERE id=? AND user_id=?",
                (job_id, user_id),
            ).fetchone()
        if row is None:
            raise KeyError(job_id)
        return _job(row)

    def cancel(self, user_id: int, job_id: str) -> dict[str, Any]:
        initialize()
        with connect() as connection:
            row = connection.execute(
                "SELECT status FROM history_download_jobs WHERE id=? AND user_id=?",
                (job_id, user_id),
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            now = _iso()
            if row["status"] == "queued":
                connection.execute(
                    """UPDATE history_download_jobs SET status='cancelled',
                    cancel_requested=1,updated_at=?,finished_at=? WHERE id=?""",
                    (now, now, job_id),
                )
            elif row["status"] == "running":
                connection.execute(
                    """UPDATE history_download_jobs SET status='cancelling',
                    cancel_requested=1,updated_at=? WHERE id=?""",
                    (now, job_id),
                )
        self._notify()
        return self.get(user_id, job_id)

    def delete(self, user_id: int, job_id: str) -> None:
        initialize()
        with connect() as connection:
            row = connection.execute(
                "SELECT status FROM history_download_jobs WHERE id=? AND user_id=?",
                (job_id, user_id),
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] not in {"cancelled", "completed", "failed"}:
                raise ValueError("history download cannot be deleted while active")
            connection.execute(
                """DELETE FROM history_download_jobs
                WHERE id=? AND user_id=? AND status IN ('cancelled','completed','failed')""",
                (job_id, user_id),
            )

    def _notify(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        while not self._stopping:
            queued = self._next_queued()
            if queued is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            await self._execute(queued)

    def _next_queued(self) -> sqlite3.Row | None:
        with connect() as connection:
            return connection.execute(
                """SELECT * FROM history_download_jobs WHERE status='queued'
                ORDER BY created_at LIMIT 1"""
            ).fetchone()

    def _cancelled(self, job_id: str) -> bool:
        with connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM history_download_jobs WHERE id=?", (job_id,)
            ).fetchone()
        return row is None or bool(row["cancel_requested"])

    async def _execute(self, queued: sqlite3.Row) -> None:
        job_id = queued["id"]
        now = _iso()
        with connect() as connection:
            changed = connection.execute(
                """UPDATE history_download_jobs SET status='running',started_at=?,
                updated_at=?,error_code=NULL,error_message=NULL
                WHERE id=? AND status='queued' AND cancel_requested=0""",
                (now, now, job_id),
            ).rowcount
        if not changed:
            return
        market: CcxtMarketData | None = None
        try:
            market = self.market_factory(queued["exchange"])
            start = datetime.fromisoformat(queued["cursor_at"] or queued["start_at"])
            end = datetime.fromisoformat(queued["end_at"])
            interval = Timeframe.parse(queued["timeframe"])
            async for page in market.download_pages(
                queued["symbol"],
                queued["timeframe"],
                start,
                end,
                page_size=queued["page_size"],
                cancelled=lambda: self._cancelled(job_id),
            ):
                if self._cancelled(job_id):
                    raise DownloadCancelled
                await asyncio.to_thread(
                    self.store_factory().append, page, source=queued["exchange"]
                )
                cursor = page[-1].timestamp + interval.duration
                with connect() as connection:
                    connection.execute(
                        """UPDATE history_download_jobs SET cursor_at=?,
                        rows_downloaded=rows_downloaded+?,
                        pages_downloaded=pages_downloaded+1,updated_at=?
                        WHERE id=? AND status IN ('running','cancelling')""",
                        (_iso(cursor), len(page), _iso(), job_id),
                    )
            self._finish(job_id, "cancelled" if self._cancelled(job_id) else "completed")
        except DownloadCancelled:
            self._finish(job_id, "cancelled")
        except HistoryDownloadIncomplete as error:
            self._fail(job_id, "incomplete_history", str(error))
        except ValueError as error:
            self._fail(job_id, "validation_error", str(error))
        except OSError:
            self._fail(job_id, "storage_error", "unable to store downloaded history")
        except Exception as error:  # CCXT messages can contain request details; never persist them.
            code = (
                "network_error"
                if error.__class__.__name__
                in {
                    "NetworkError",
                    "RequestTimeout",
                    "ExchangeNotAvailable",
                    "DDoSProtection",
                    "RateLimitExceeded",
                }
                else "exchange_error"
            )
            self._fail(job_id, code, "CCXT public market request failed")
        finally:
            if market is not None:
                try:
                    await market.close()
                except Exception:
                    pass

    def _finish(self, job_id: str, status: str) -> None:
        now = _iso()
        with connect() as connection:
            connection.execute(
                """UPDATE history_download_jobs SET status=?,updated_at=?,finished_at=?
                WHERE id=? AND status IN ('running','cancelling')""",
                (status, now, now, job_id),
            )

    def _fail(self, job_id: str, code: str, message: str) -> None:
        now = _iso()
        with connect() as connection:
            connection.execute(
                """UPDATE history_download_jobs SET status='failed',error_code=?,error_message=?,
                updated_at=?,finished_at=? WHERE id=? AND status IN ('running','cancelling')""",
                (code, message[:200], now, now, job_id),
            )


_manager = HistoryDownloadManager()


def get_history_download_manager() -> HistoryDownloadManager:
    return _manager
