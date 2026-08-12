from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantcanvas.core import Bar


@pytest.fixture
def paper_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path))
    from quantcanvas.auth import service
    from quantcanvas.paper import get_paper_ledger

    service.get_auth_service.cache_clear()
    get_paper_ledger.cache_clear()
    from quantcanvas.api.app import app

    with TestClient(app) as client:
        yield client
    service.get_auth_service.cache_clear()
    get_paper_ledger.cache_clear()


def login(client: TestClient) -> str:
    credentials = {"username": "paper-admin", "password": "paper-trading-password"}
    assert client.post("/api/auth/bootstrap", json=credentials).status_code == 201
    response = client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200
    return response.json()["csrf_token"]


def relogin(client: TestClient, username: str, password: str) -> str:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["csrf_token"]


def new_run() -> dict:
    return {
        "name": "BTC SMA paper",
        "market_exchange": "binance",
        "symbol": "BTC/USDT",
        "timeframe": "1m",
        "strategy_id": "sma-cross",
        "strategy_config": {"fast_period": 2, "slow_period": 3, "order_quantity": 1},
        "initial_cash": 10_000,
        "fee_rate": 0,
        "slippage_rate": 0,
        "risk_fraction": 0.01,
        "max_position_fraction": 1,
    }


def bars(prices: list[float], opens: list[float] | None = None) -> list[dict]:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    opens = opens or prices
    return [
        {
            "symbol": "BTC/USDT",
            "timeframe": "1m",
            "timestamp": int((start + timedelta(minutes=index)).timestamp() * 1000),
            "open": opens[index],
            "high": max(opens[index], price),
            "low": min(opens[index], price),
            "close": price,
            "volume": 1,
        }
        for index, price in enumerate(prices)
    ]


def test_user_can_create_and_list_own_paper_run(paper_client: TestClient) -> None:
    csrf = login(paper_client)
    assert paper_client.post("/api/paper/runs", json=new_run()).status_code == 403

    created = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": csrf}, json=new_run()
    )
    assert created.status_code == 201
    run = created.json()
    assert run["id"] > 0
    assert run["status"] == "stopped"
    assert run["market_exchange"] == "binance"
    assert run["strategy_id"] == "sma-cross"
    assert run["strategy_version"] == "1.0.0"
    assert run["strategy_config"] == {
        "fast_period": 2,
        "slow_period": 3,
        "order_quantity": 1.0,
    }
    assert run["cash"] == 10_000
    assert run["equity"] == 10_000
    assert run["position"] == {"symbol": "BTC/USDT", "quantity": 0, "average_price": 0}

    listed = paper_client.get("/api/paper/runs")
    assert listed.status_code == 200
    assert listed.json() == [run]


def test_running_paper_run_advances_once_and_fills_at_the_next_open(
    paper_client: TestClient,
) -> None:
    csrf = login(paper_client)
    created = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": csrf}, json=new_run()
    ).json()
    run_id = created["id"]
    started = paper_client.post(
        f"/api/paper/runs/{run_id}/start", headers={"X-CSRF-Token": csrf}
    )
    assert started.status_code == 200
    assert started.json()["status"] == "running"

    first_batch = bars([10, 10, 9, 8, 9, 11])
    advanced = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": first_batch},
    )
    assert advanced.status_code == 200
    assert advanced.json()["accepted_bars"] == 6
    snapshot = advanced.json()["run"]
    assert snapshot["position"]["quantity"] == 0
    assert len(snapshot["orders"]) == 1
    assert snapshot["orders"][0]["status"] == "pending"
    assert snapshot["fills"] == []

    duplicate = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": first_batch},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["accepted_bars"] == 0
    assert len(duplicate.json()["run"]["orders"]) == 1

    conflicting = [{**first_batch[-1], "close": 10.5, "low": 10.5}]
    conflict = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": conflicting},
    )
    assert conflict.status_code == 422
    assert "conflicts with persisted OHLCV" in conflict.json()["detail"]

    late = [{**first_batch[0], "timestamp": first_batch[0]["timestamp"] - 60_000}]
    late_response = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": late},
    )
    assert late_response.status_code == 422
    assert "late bar cannot rewrite" in late_response.json()["detail"]

    next_bar = bars([12], [50])[0]
    next_bar["timestamp"] = first_batch[-1]["timestamp"] + 60_000
    filled = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": [next_bar]},
    )
    assert filled.status_code == 200
    snapshot = filled.json()["run"]
    assert snapshot["orders"][0]["status"] == "filled"
    assert snapshot["fills"][0]["price"] == 50
    assert snapshot["fills"][0]["timestamp"] == next_bar["timestamp"]
    assert snapshot["cash"] == 9_950
    assert snapshot["equity"] == 9_962
    assert snapshot["position"] == {
        "symbol": "BTC/USDT",
        "quantity": 1,
        "average_price": 50,
    }

    stopped = paper_client.post(
        f"/api/paper/runs/{run_id}/stop", headers={"X-CSRF-Token": csrf}
    )
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"
    rejected = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": [next_bar]},
    )
    assert rejected.status_code == 409


def test_paper_run_is_user_scoped_and_recovers_from_the_persisted_ledger(
    paper_client: TestClient,
) -> None:
    admin_csrf = login(paper_client)
    run = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": admin_csrf}, json=new_run()
    ).json()
    run_id = run["id"]
    paper_client.post(
        f"/api/paper/runs/{run_id}/start", headers={"X-CSRF-Token": admin_csrf}
    )
    first_batch = bars([10, 10, 9, 8, 9, 11])
    paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": admin_csrf},
        json={"bars": first_batch},
    )

    from quantcanvas.paper import PaperLedger

    recovered = PaperLedger().get_run(1, run_id)
    assert recovered["status"] == "running"
    assert recovered["orders"][0]["status"] == "pending"
    next_bar = bars([12], [50])[0]
    next_bar["timestamp"] = first_batch[-1]["timestamp"] + 60_000
    accepted, recovered = PaperLedger().advance(
        1,
        run_id,
        [
            Bar.from_milliseconds(
                next_bar["symbol"],
                next_bar["timeframe"],
                [
                    next_bar["timestamp"],
                    next_bar["open"],
                    next_bar["high"],
                    next_bar["low"],
                    next_bar["close"],
                    next_bar["volume"],
                ],
            )
        ],
    )
    assert accepted == 1
    assert recovered["fills"][0]["price"] == 50

    create_user = paper_client.post(
        "/api/admin/users",
        headers={"X-CSRF-Token": admin_csrf},
        json={
            "username": "paper-user",
            "password": "paper-user-password",
            "role": "user",
        },
    )
    assert create_user.status_code == 201
    paper_client.post("/api/auth/logout", headers={"X-CSRF-Token": admin_csrf})
    user_csrf = relogin(paper_client, "paper-user", "paper-user-password")
    assert paper_client.get("/api/paper/runs").json() == []
    assert (
        paper_client.post(
            f"/api/paper/runs/{run_id}/stop", headers={"X-CSRF-Token": user_csrf}
        ).status_code
        == 404
    )


def test_paper_smc_bracket_closes_once_when_stop_and_target_share_a_bar(
    paper_client: TestClient,
) -> None:
    csrf = login(paper_client)
    payload = {
        **new_run(),
        "name": "SMC bracket paper",
        "strategy_id": "smc-structure",
        "strategy_config": {
            "swing_length": 1,
            "setup_window": 4,
            "order_quantity": 1,
            "require_fvg": False,
            "risk_sizing": False,
            "risk_reward": 2,
            "enable_short": True,
            "higher_timeframe": "off",
        },
    }
    run_id = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": csrf}, json=payload
    ).json()["id"]
    paper_client.post(
        f"/api/paper/runs/{run_id}/start", headers={"X-CSRF-Token": csrf}
    )
    rows = [
        (9, 10, 8.5, 9.5),
        (9.5, 12, 8, 11),
        (11, 15, 11, 14),
        (14, 14.5, 10, 11),
        (11, 13, 7.5, 9),
        (10.5, 16, 10.2, 15.5),
        (15.5, 40, 7, 20),
    ]
    start = datetime(2025, 1, 1, tzinfo=UTC)
    payload_bars = [
        {
            "symbol": "BTC/USDT",
            "timeframe": "1m",
            "timestamp": int((start + timedelta(minutes=index)).timestamp() * 1000),
            "open": row[0],
            "high": row[1],
            "low": row[2],
            "close": row[3],
            "volume": 1,
        }
        for index, row in enumerate(rows)
    ]
    warmed = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": payload_bars[:6]},
    )
    assert warmed.status_code == 200
    response = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": payload_bars[6:]},
    )
    assert response.status_code == 200
    run = response.json()["run"]
    assert run["position"]["quantity"] == 0
    assert [item["side"] for item in run["fills"]] == ["buy", "sell"]
    assert run["fills"][1]["reason"] == "stop_loss_same_bar"
    assert len(run["fills"]) == 2


def test_first_sync_warms_strategy_without_trading_old_history(
    paper_client: TestClient,
) -> None:
    csrf = login(paper_client)
    run_id = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": csrf}, json=new_run()
    ).json()["id"]
    paper_client.post(
        f"/api/paper/runs/{run_id}/start", headers={"X-CSRF-Token": csrf}
    )
    history = bars([10, 10, 9, 8, 9, 11, 12, 10, 8, 7])
    response = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={"bars": history},
    )
    assert response.status_code == 200
    run = response.json()["run"]
    assert run["fills"] == []
    assert all(order["signal_timestamp"] == history[-1]["timestamp"] for order in run["orders"])


def test_paper_ledger_rejects_a_forming_bar_even_through_the_direct_api(
    paper_client: TestClient,
) -> None:
    csrf = login(paper_client)
    run_id = paper_client.post(
        "/api/paper/runs", headers={"X-CSRF-Token": csrf}, json=new_run()
    ).json()["id"]
    paper_client.post(
        f"/api/paper/runs/{run_id}/start", headers={"X-CSRF-Token": csrf}
    )
    forming = datetime.now(UTC).replace(second=0, microsecond=0)
    response = paper_client.post(
        f"/api/paper/runs/{run_id}/advance",
        headers={"X-CSRF-Token": csrf},
        json={
            "bars": [
                {
                    "symbol": "BTC/USDT",
                    "timeframe": "1m",
                    "timestamp": int(forming.timestamp() * 1000),
                    "open": 10,
                    "high": 11,
                    "low": 9,
                    "close": 10,
                    "volume": 1,
                }
            ]
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "paper ledger accepts completed bars only"
