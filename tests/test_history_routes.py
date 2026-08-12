from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantcanvas.auth import service
from quantcanvas.auth.database import connect
from quantcanvas.core import Bar
from quantcanvas.data import ParquetHistoryStore


@pytest.fixture
def history_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("QUANTCANVAS_HISTORY_DIR", str(tmp_path / "history"))
    service.get_auth_service.cache_clear()
    from quantcanvas.api.app import app

    with TestClient(app) as client:
        yield client
    service.get_auth_service.cache_clear()


def login(client: TestClient, username: str = "history-admin") -> str:
    password = "correct-horse-battery-staple"
    if client.get("/api/auth/status").json()["setup_required"]:
        assert client.post(
            "/api/auth/bootstrap", json={"username": username, "password": password}
        ).status_code == 201
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_download_routes_require_auth_csrf_and_owner(
    history_client: TestClient,
) -> None:
    payload = {
        "exchange": "binance",
        "symbol": "BTC/USDT",
        "timeframe": "1m",
        "start": (datetime.now(UTC) - timedelta(days=2)).isoformat(),
        "end": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        "page_size": 100,
    }
    assert history_client.get("/api/history/downloads").status_code == 401
    csrf = login(history_client)
    assert history_client.post("/api/history/downloads", json=payload).status_code == 403
    created = history_client.post(
        "/api/history/downloads",
        json=payload,
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 202
    job_id = created.json()["id"]
    assert history_client.get(f"/api/history/downloads/{job_id}").status_code == 200
    assert history_client.get(f"/api/history/downloads/{job_id}/bars").status_code == 409
    cancelled = history_client.post(
        f"/api/history/downloads/{job_id}/cancel",
        headers={"X-CSRF-Token": csrf},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] in {"cancelled", "cancelling"}
    if cancelled.json()["status"] == "cancelled":
        deleted = history_client.delete(
            f"/api/history/downloads/{job_id}",
            headers={"X-CSRF-Token": csrf},
        )
        assert deleted.status_code == 204
        assert history_client.get(f"/api/history/downloads/{job_id}").status_code == 404


def test_completed_download_bars_are_source_isolated_and_backtest_ready(
    history_client: TestClient,
) -> None:
    csrf = login(history_client)
    user_id = service.get_auth_service().list_users()[0]["id"]
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [
        Bar(
            "BTC/USDT",
            "1m",
            start + timedelta(minutes=index),
            100 + index,
            102 + index,
            99 + index,
            101 + index,
            10,
        )
        for index in range(10)
    ]
    ParquetHistoryStore().append(bars, source="binance")
    ParquetHistoryStore().append(
        [
            Bar(
                bar.symbol,
                bar.timeframe,
                bar.timestamp,
                bar.open + 100,
                bar.high + 100,
                bar.low + 100,
                bar.close + 100,
                bar.volume,
            )
            for bar in bars
        ],
        source="okx",
    )
    now = datetime.now(UTC).isoformat()
    with connect() as database:
        database.execute(
            """INSERT INTO history_download_jobs
            (id,user_id,exchange,symbol,timeframe,start_at,end_at,status,page_size,
             rows_downloaded,pages_downloaded,created_at,updated_at,finished_at)
            VALUES('ready',?,'binance','BTC/USDT','1m',?,?,'completed',100,10,1,?,?,?)""",
            (
                user_id,
                start.isoformat(),
                (start + timedelta(minutes=10)).isoformat(),
                now,
                now,
                now,
            ),
        )
    response = history_client.get("/api/history/downloads/ready/bars")
    assert response.status_code == 200
    payload = response.json()
    assert payload["source"] == "binance"
    assert [item["open"] for item in payload["bars"]] == [bar.open for bar in bars]
    backtest = history_client.post(
        "/api/backtests/sma-cross",
        headers={"X-CSRF-Token": csrf},
        json={
            "bars": payload["bars"],
            "strategy_config": {"fast_period": 2, "slow_period": 3},
        },
    )
    assert backtest.status_code == 200
    assert backtest.json()["strategy_id"] == "sma-cross"
