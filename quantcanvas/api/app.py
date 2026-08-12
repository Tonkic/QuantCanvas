from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from quantcanvas.backtest import BacktestConfig, BacktestEngine
from quantcanvas.core import Bar
from quantcanvas.data import ParquetHistoryStore
from quantcanvas.history import get_history_download_manager
from quantcanvas.indicator import talib_catalogue
from quantcanvas.market import CcxtPublicMarket, MarketDataUnavailable
from quantcanvas.runtime import get_runtime_manager
from quantcanvas.strategy import builtin_strategy_registry

from .auth_routes import require_csrf, require_user
from .auth_routes import router as auth_router
from .broker_routes import router as broker_router
from .history_routes import router as history_router
from .paper_routes import router as paper_router
from .runtime_routes import router as runtime_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await get_history_download_manager().start()
    try:
        yield
    finally:
        await get_history_download_manager().stop()
        get_runtime_manager().stop_all()


app = FastAPI(title="QuantCanvas API", version="0.4.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)
app.include_router(auth_router)
app.include_router(broker_router)
app.include_router(history_router)
app.include_router(paper_router)
app.include_router(runtime_router)
market = CcxtPublicMarket()
strategy_registry = builtin_strategy_registry()


class BarInput(BaseModel):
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


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bars: list[BarInput] = Field(min_length=3, max_length=2000)
    strategy_config: dict[str, int | float | bool | str] = Field(default_factory=dict)
    initial_cash: float = Field(100_000, gt=0, allow_inf_nan=False)
    fee_rate: float = Field(0.001, ge=0, le=0.1, allow_inf_nan=False)
    slippage_rate: float = Field(0.0005, ge=0, le=0.1, allow_inf_nan=False)
    risk_fraction: float = Field(0.01, gt=0, le=1, allow_inf_nan=False)
    max_position_fraction: float = Field(1.0, gt=0, le=10, allow_inf_nan=False)


def serialize_bar(bar: Bar) -> dict:
    return {
        "symbol": bar.symbol,
        "timeframe": bar.timeframe,
        "timestamp": int(bar.timestamp.timestamp() * 1000),
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "version": "0.4.0",
        "market": {"provider": "CCXT", "exchange_count": len(market.exchanges())},
        "stack": {
            "ccxt": True,
            "talib": True,
            "polars": True,
            "parquet": True,
            "duckdb": True,
            "alembic": True,
            "paper_ledger": True,
            "sandbox_broker": True,
            "history_download_jobs": True,
        },
    }


@app.get("/api/indicators")
def indicators() -> dict:
    functions = talib_catalogue()
    return {"engine": "TA-Lib", "count": len(functions), "functions": functions}


@app.get("/api/market/exchanges")
def market_exchanges(_: Annotated[dict, Depends(require_user)]) -> dict:
    exchanges = market.exchanges()
    return {"count": len(exchanges), "exchanges": exchanges}


@app.get("/api/market/exchanges/{exchange}/catalogue")
async def market_catalogue(
    exchange: str, _: Annotated[dict, Depends(require_user)]
) -> dict:
    try:
        return await market.catalogue(exchange)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except MarketDataUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/market/snapshot")
async def market_snapshot(
    _: Annotated[dict, Depends(require_user)],
    exchange: str = Query("binanceus", min_length=1, max_length=64),
    symbol: str = Query("BTC/USDT", min_length=3, max_length=96),
    timeframe: str = Query("1m", min_length=2, max_length=8),
    limit: int = Query(240, ge=30, le=2_000),
) -> dict:
    try:
        snapshot = await market.snapshot(exchange, symbol, timeframe, limit)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except MarketDataUnavailable as error:
        raise HTTPException(
            status_code=503, detail=f"real market data unavailable: {error}"
        ) from error
    try:
        ParquetHistoryStore().append(snapshot.bars, source=snapshot.source)
    except (OSError, ValueError):
        logger.exception("could not archive the latest market snapshot")
    return {
        "exchange": snapshot.exchange,
        "symbol": snapshot.symbol,
        "timeframe": snapshot.timeframe,
        "source": snapshot.source,
        "fetched_at": snapshot.fetched_at.isoformat(),
        "ticker": {
            "last": snapshot.ticker.last,
            "change_pct_24h": snapshot.ticker.change_pct_24h,
            "high_24h": snapshot.ticker.high_24h,
            "low_24h": snapshot.ticker.low_24h,
            "volume_24h": snapshot.ticker.volume_24h,
        },
        "bars": [serialize_bar(bar) for bar in snapshot.bars],
    }


@app.get("/api/strategies")
def strategies(_: Annotated[dict, Depends(require_user)]) -> dict:
    items = strategy_registry.catalogue()
    return {"count": len(items), "strategies": items}


@app.post(
    "/api/backtests/{strategy_id}", dependencies=[Depends(require_csrf)]
)
def run_strategy_backtest(
    strategy_id: str,
    request: BacktestRequest,
    _: Annotated[dict, Depends(require_user)],
) -> dict:
    try:
        bars = [item.to_domain() for item in request.bars]
        strategy = strategy_registry.create(strategy_id, request.strategy_config)
        result = BacktestEngine(
            BacktestConfig(
                initial_cash=request.initial_cash,
                fee_rate=request.fee_rate,
                slippage_rate=request.slippage_rate,
                risk_fraction=request.risk_fraction,
                max_position_fraction=request.max_position_fraction,
            )
        ).run(bars, strategy)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (ValueError, OverflowError, OSError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "strategy_id": strategy.descriptor.id,
        "strategy_version": strategy.descriptor.version,
        "initial_cash": result.initial_cash,
        "final_equity": result.final_equity,
        "return_pct": result.return_pct,
        "max_drawdown_pct": result.max_drawdown_pct,
        "total_fees": result.total_fees,
        "fill_count": len(result.fills),
        "fills": [
            {
                "timestamp": int(fill.timestamp.timestamp() * 1000),
                "symbol": fill.symbol,
                "side": fill.side,
                "quantity": fill.quantity,
                "price": fill.price,
                "fee": fill.fee,
                "reason": fill.reason,
            }
            for fill in result.fills
        ],
        "equity_curve": [
            {"timestamp": int(point.timestamp.timestamp() * 1000), "equity": point.equity}
            for point in result.equity_curve
        ],
        "annotations": [
            {
                "timestamp": annotation.timestamp,
                "kind": annotation.kind,
                "direction": annotation.direction,
                "price": annotation.price,
                "price_end": annotation.price_end,
                "label": annotation.label,
            }
            for annotation in result.annotations
        ],
        "execution_model": (
            "completed bars only; signal at close, fill at next bar open; "
            "higher-timeframe state becomes visible only after its close"
        ),
    }


def run() -> None:
    import uvicorn

    uvicorn.run("quantcanvas.api.app:app", host="127.0.0.1", port=8000, reload=True)
