from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantcanvas.api.app import app
from quantcanvas.api.auth_routes import require_csrf, require_user
from quantcanvas.core import Bar
from quantcanvas.market import MarketDataUnavailable, MarketSnapshot, Ticker

client = TestClient(app)


@pytest.fixture(autouse=True)
def authenticated_api() -> None:
    app.dependency_overrides[require_user] = lambda: {
        "id": 1,
        "username": "test-user",
        "role": "admin",
        "active": True,
    }
    app.dependency_overrides[require_csrf] = lambda: None
    yield
    app.dependency_overrides.clear()


def valid_bars(count: int = 10) -> list[dict]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        {
            "symbol": "BTC/USDT",
            "timeframe": "1m",
            "timestamp": int((start + timedelta(minutes=index)).timestamp() * 1000),
            "open": 100 + index,
            "high": 101 + index,
            "low": 99 + index,
            "close": 100 + index,
            "volume": 1,
        }
        for index in range(count)
    ]


def test_backtest_rejects_invalid_periods_with_422() -> None:
    response = client.post(
        "/api/backtests/sma-cross",
        json={
            "bars": valid_bars(),
            "strategy_config": {"fast_period": 5, "slow_period": 5},
        },
    )
    assert response.status_code == 422


def test_backtest_returns_risk_metrics() -> None:
    response = client.post(
        "/api/backtests/sma-cross",
        json={
            "bars": valid_bars(),
            "strategy_config": {"fast_period": 2, "slow_period": 3},
        },
    )
    assert response.status_code == 200
    assert "max_drawdown_pct" in response.json()
    assert "signal at close, fill at next bar open" in response.json()["execution_model"]


def test_strategy_catalogue_and_generic_smc_backtest() -> None:
    catalogue = client.get("/api/strategies")
    assert catalogue.status_code == 200
    assert {item["id"] for item in catalogue.json()["strategies"]} == {
        "adx-rsi",
        "abraham-atr-trend",
        "bb-keltner-squeeze",
        "channel-breakout",
        "dynamic-macd-trend",
        "donchian-atr-trend",
        "ichimoku-cloud",
            "keltner-profit-runner",
            "multi-trend-vol-target",
            "obv-rsi-breakout",
        "sma-cross",
        "sma-atr-trailing",
        "smc-structure",
    }
    response = client.post(
        "/api/backtests/smc-structure",
        json={
            "bars": valid_bars(30),
            "strategy_config": {"swing_length": 2, "setup_window": 8},
        },
    )
    assert response.status_code == 200
    assert response.json()["strategy_id"] == "smc-structure"
    assert "annotations" in response.json()


def test_smc_catalogue_exposes_higher_timeframe_choice() -> None:
    response = client.get("/api/strategies")
    smc = next(item for item in response.json()["strategies"] if item["id"] == "smc-structure")
    parameter = next(item for item in smc["parameters"] if item["name"] == "higher_timeframe")
    assert parameter["kind"] == "choice"
    assert parameter["choices"] == ["off", "5m", "15m", "1h", "4h", "1d"]


def test_backtest_rejects_mixed_timeframe_payload() -> None:
    bars = valid_bars()
    bars[3] = {**bars[3], "timeframe": "5m"}
    response = client.post(
        "/api/backtests/sma-cross",
        json={"bars": bars, "strategy_config": {"fast_period": 2, "slow_period": 3}},
    )
    assert response.status_code == 422
    assert "one symbol and one source timeframe" in response.json()["detail"]


def test_unknown_strategy_returns_404() -> None:
    response = client.post("/api/backtests/missing", json={"bars": valid_bars()})
    assert response.status_code == 404


def test_indicator_stack_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTCANVAS_HISTORY_DIR", str(tmp_path / "history"))
    indicators = client.get("/api/indicators")
    assert indicators.status_code == 200
    assert indicators.json()["count"] > 100


def test_market_snapshot_archives_selected_ccxt_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTCANVAS_HISTORY_DIR", str(tmp_path / "history"))
    fetched_at = datetime(2026, 1, 1, 0, 2, tzinfo=UTC)
    bars = tuple(
        Bar(
            "BTC/USDT",
            "1m",
            fetched_at - timedelta(minutes=2 - index),
            100 + index,
            102 + index,
            99 + index,
            101 + index,
            1,
        )
        for index in range(2)
    )

    async def snapshot(exchange: str, symbol: str, timeframe: str, limit: int):
        assert (exchange, symbol, timeframe, limit) == ("okx", "BTC/USDT", "1m", 30)
        return MarketSnapshot(
            "okx", "BTC/USDT", "1m", "okx", fetched_at, bars, Ticker(102, 1, 103, 98, 10)
        )

    monkeypatch.setattr("quantcanvas.api.app.market.snapshot", snapshot)
    response = client.get(
        "/api/market/snapshot",
        params={"exchange": "okx", "symbol": "BTC/USDT", "timeframe": "1m", "limit": 30},
    )
    assert response.status_code == 200
    assert response.json()["exchange"] == "okx"
    from quantcanvas.data import DuckDbHistoryQuery

    assert DuckDbHistoryQuery().bars("BTC/USDT", "1m", source="okx") == list(bars)


def test_market_snapshot_returns_safe_503(monkeypatch: pytest.MonkeyPatch) -> None:
    async def unavailable(*_args: object):
        raise MarketDataUnavailable("CCXT public market request failed")

    monkeypatch.setattr("quantcanvas.api.app.market.snapshot", unavailable)
    response = client.get(
        "/api/market/snapshot",
        params={"exchange": "binance", "symbol": "BTC/USDT", "timeframe": "1m"},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "real market data unavailable: CCXT public market request failed"
    )
