from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from quantcanvas.data import DuckDbHistoryQuery
from quantcanvas.history import get_history_download_manager

from .auth_routes import require_csrf, require_user

router = APIRouter(prefix="/api/history/downloads", tags=["history"])


class CreateHistoryDownload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exchange: str = Field(min_length=1, max_length=64)
    symbol: str = Field(min_length=3, max_length=96)
    timeframe: str = Field(min_length=2, max_length=8)
    start: datetime
    end: datetime
    page_size: int = Field(default=500, ge=1, le=1000)


@router.post("", status_code=202, dependencies=[Depends(require_csrf)])
def create_download(
    payload: CreateHistoryDownload,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    try:
        return get_history_download_manager().create(
            user["id"],
            exchange=payload.exchange,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            start=payload.start,
            end=payload.end,
            page_size=payload.page_size,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("")
def list_downloads(
    user: Annotated[dict, Depends(require_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[dict]:
    return get_history_download_manager().list(user["id"], limit)


@router.get("/{job_id}")
def get_download(job_id: str, user: Annotated[dict, Depends(require_user)]) -> dict:
    try:
        return get_history_download_manager().get(user["id"], job_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="history download not found") from error


@router.delete("/{job_id}", status_code=204, dependencies=[Depends(require_csrf)])
def delete_download(
    job_id: str,
    user: Annotated[dict, Depends(require_user)],
) -> None:
    try:
        get_history_download_manager().delete(user["id"], job_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="history download not found") from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/{job_id}/bars")
def download_bars(
    job_id: str,
    user: Annotated[dict, Depends(require_user)],
    limit: Annotated[int, Query(ge=3, le=2000)] = 2000,
) -> dict:
    try:
        job = get_history_download_manager().get(user["id"], job_id)
        if job["status"] != "completed":
            raise HTTPException(status_code=409, detail="history download is not completed")
        bars = DuckDbHistoryQuery().bars(
            job["symbol"],
            job["timeframe"],
            datetime.fromisoformat(job["start_at"]),
            datetime.fromisoformat(job["end_at"]),
            limit,
            source=job["exchange"],
            latest=True,
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail="history download not found") from error
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if len(bars) < 3:
        raise HTTPException(status_code=409, detail="history download contains fewer than 3 bars")
    return {
        "job_id": job_id,
        "source": job["exchange"],
        "symbol": job["symbol"],
        "timeframe": job["timeframe"],
        "start_at": job["start_at"],
        "end_at": job["end_at"],
        "bars": [
            {
                "symbol": bar.symbol,
                "timeframe": bar.timeframe,
                "timestamp": int(bar.timestamp.timestamp() * 1000),
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
            }
            for bar in bars
        ],
    }


@router.post("/{job_id}/cancel", dependencies=[Depends(require_csrf)])
def cancel_download(job_id: str, user: Annotated[dict, Depends(require_user)]) -> dict:
    try:
        return get_history_download_manager().cancel(user["id"], job_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="history download not found") from error
