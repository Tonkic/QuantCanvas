from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from quantcanvas.backtest import BacktestConfig
from quantcanvas.core import Bar
from quantcanvas.paper import PaperLedger, get_paper_ledger

from .auth_routes import require_csrf, require_user

router = APIRouter(prefix="/api/paper", tags=["paper"])


class CreatePaperRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    market_exchange: str = Field(min_length=1, max_length=64)
    symbol: str = Field(min_length=1, max_length=64)
    timeframe: str = Field(min_length=2, max_length=8)
    strategy_id: str = Field(min_length=1, max_length=100)
    strategy_config: dict[str, int | float | bool | str] = Field(default_factory=dict)
    initial_cash: float = Field(100_000, gt=0, allow_inf_nan=False)
    fee_rate: float = Field(0.001, ge=0, le=0.1, allow_inf_nan=False)
    slippage_rate: float = Field(0.0005, ge=0, le=0.1, allow_inf_nan=False)
    risk_fraction: float = Field(0.01, gt=0, le=1, allow_inf_nan=False)
    max_position_fraction: float = Field(1.0, gt=0, le=10, allow_inf_nan=False)


class PaperBarInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str
    timeframe: str
    timestamp: int = Field(gt=0)
    open: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    close: float = Field(gt=0, allow_inf_nan=False)
    volume: float = Field(ge=0, allow_inf_nan=False)

    def to_domain(self) -> Bar:
        return Bar(
            self.symbol,
            self.timeframe,
            datetime.fromtimestamp(self.timestamp / 1000, tz=UTC),
            self.open,
            self.high,
            self.low,
            self.close,
            self.volume,
        )


class AdvancePaperRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bars: list[PaperBarInput] = Field(min_length=1, max_length=2000)


def ledger() -> PaperLedger:
    return get_paper_ledger()


@router.get("/runs")
def list_paper_runs(user: Annotated[dict, Depends(require_user)]) -> list[dict]:
    return ledger().list_runs(user["id"])


@router.get("/runs/{run_id}")
def get_paper_run(run_id: int, user: Annotated[dict, Depends(require_user)]) -> dict:
    try:
        return ledger().get_run(user["id"], run_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="paper run not found") from error


@router.post("/runs", status_code=201, dependencies=[Depends(require_csrf)])
def create_paper_run(
    payload: CreatePaperRun, user: Annotated[dict, Depends(require_user)]
) -> dict:
    try:
        return ledger().create_run(
            user["id"],
            name=payload.name,
            market_exchange=payload.market_exchange,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            strategy_id=payload.strategy_id,
            strategy_config=payload.strategy_config,
            config=BacktestConfig(
                payload.initial_cash,
                payload.fee_rate,
                payload.slippage_rate,
                payload.risk_fraction,
                payload.max_position_fraction,
            ),
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _status(user_id: int, run_id: int, status: str) -> dict:
    try:
        return ledger().set_status(user_id, run_id, status)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="paper run not found") from error


@router.post("/runs/{run_id}/start", dependencies=[Depends(require_csrf)])
def start_paper_run(run_id: int, user: Annotated[dict, Depends(require_user)]) -> dict:
    return _status(user["id"], run_id, "running")


@router.post("/runs/{run_id}/stop", dependencies=[Depends(require_csrf)])
def stop_paper_run(run_id: int, user: Annotated[dict, Depends(require_user)]) -> dict:
    return _status(user["id"], run_id, "stopped")


@router.post("/runs/{run_id}/advance", dependencies=[Depends(require_csrf)])
def advance_paper_run(
    run_id: int,
    payload: AdvancePaperRun,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    try:
        accepted, run = ledger().advance(
            user["id"], run_id, [item.to_domain() for item in payload.bars]
        )
        return {"accepted_bars": accepted, "run": run}
    except KeyError as error:
        raise HTTPException(status_code=404, detail="paper run not found") from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
