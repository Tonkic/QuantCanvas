from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from connectors.private_accounts import AccountVerification, Balance


@pytest.fixture
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path))
    from quantcanvas.auth import service

    service.get_auth_service.cache_clear()
    from quantcanvas.api.app import app

    with TestClient(app) as client:
        yield client
    service.get_auth_service.cache_clear()


def bootstrap_and_login(client: TestClient, username: str = "administrator") -> str:
    password = "correct-horse-battery-staple"
    assert (
        client.post(
            "/api/auth/bootstrap", json={"username": username, "password": password}
        ).status_code
        == 201
    )
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_market_catalogue_and_snapshot_require_login(auth_client: TestClient) -> None:
    assert auth_client.get("/api/market/exchanges").status_code == 401
    assert auth_client.get(
        "/api/market/snapshot",
        params={"exchange": "binance", "symbol": "BTC/USDT", "timeframe": "1m"},
    ).status_code == 401


def test_bootstrap_login_csrf_and_encrypted_credentials(
    auth_client: TestClient, tmp_path: Path
) -> None:
    csrf = bootstrap_and_login(auth_client)
    assert (
        auth_client.post(
            "/api/auth/bootstrap",
            json={"username": "second", "password": "another-secure-password"},
        ).status_code
        == 409
    )
    assert (
        auth_client.put(
            "/api/settings/exchanges/binance",
            json={
                "environment": "us",
                "credentials": {
                    "apiKey": "public-api-key-123",
                    "secret": "secret-value-456",
                },
            },
        ).status_code
        == 403
    )
    response = auth_client.put(
        "/api/settings/exchanges/binance",
        headers={"X-CSRF-Token": csrf},
        json={
            "environment": "us",
            "credentials": {
                "apiKey": "public-api-key-123",
                "secret": "secret-value-456",
            },
        },
    )
    assert response.status_code == 200
    metadata = auth_client.get("/api/settings/exchanges").json()[0]
    assert "api_secret" not in metadata
    assert "public-api-key-123" not in str(metadata)

    database_bytes = (tmp_path / "quantcanvas.db").read_bytes()
    assert b"secret-value-456" not in database_bytes
    assert b"public-api-key-123" not in database_bytes
    with sqlite3.connect(tmp_path / "quantcanvas.db") as database:
        encoded = database.execute("SELECT password_hash FROM users").fetchone()[0]
    assert encoded.startswith("$argon2")


def test_regular_user_cannot_manage_users(auth_client: TestClient) -> None:
    csrf = bootstrap_and_login(auth_client)
    assert (
        auth_client.post(
            "/api/admin/users",
            headers={"X-CSRF-Token": csrf},
            json={"username": "regular", "password": "regular-user-password", "role": "user"},
        ).status_code
        == 201
    )
    auth_client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    response = auth_client.post(
        "/api/auth/login", json={"username": "regular", "password": "regular-user-password"}
    )
    assert response.status_code == 200
    assert auth_client.get("/api/admin/users").status_code == 403


def test_catalogue_and_non_builtin_ccxt_exchange_can_be_configured(
    auth_client: TestClient,
) -> None:
    csrf = bootstrap_and_login(auth_client)
    catalogue = auth_client.get("/api/settings/exchange-catalogue")
    assert catalogue.status_code == 200
    assert len(catalogue.json()) == 105
    kraken = next(item for item in catalogue.json() if item["id"] == "kraken")
    assert {field["name"] for field in kraken["credentials"]} == {"apiKey", "secret"}
    assert kraken["environments"] == [{"id": "live", "label": "Live"}]
    response = auth_client.put(
        "/api/settings/exchanges/kraken",
        headers={"X-CSRF-Token": csrf},
        json={
            "environment": "live",
            "credentials": {"apiKey": "kraken-api-key", "secret": "kraken-secret-value"},
        },
    )
    assert response.status_code == 200
    assert auth_client.get("/api/settings/exchanges").json()[0]["exchange"] == "kraken"


def test_okx_credentials_require_and_encrypt_passphrase(
    auth_client: TestClient, tmp_path: Path
) -> None:
    csrf = bootstrap_and_login(auth_client)
    endpoint = "/api/settings/exchanges/okx"
    payload = {
        "environment": "demo",
        "credentials": {"apiKey": "okx-public-key", "secret": "okx-secret-value"},
    }
    assert (
        auth_client.put(endpoint, headers={"X-CSRF-Token": csrf}, json=payload).status_code == 422
    )
    payload["credentials"]["password"] = "private-passphrase"
    assert (
        auth_client.put(endpoint, headers={"X-CSRF-Token": csrf}, json=payload).status_code == 200
    )
    metadata = auth_client.get("/api/settings/exchanges").json()[0]
    assert metadata["exchange"] == "okx"
    assert metadata["environment"] == "demo"
    assert "passphrase" not in str(metadata).lower()
    database_bytes = (tmp_path / "quantcanvas.db").read_bytes()
    assert b"okx-secret-value" not in database_bytes
    assert b"private-passphrase" not in database_bytes


def test_exchange_balance_route_uses_current_users_credentials(
    auth_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    csrf = bootstrap_and_login(auth_client)
    payload = {
        "environment": "global",
        "credentials": {
            "apiKey": "okx-public-key",
            "secret": "okx-secret-value",
            "password": "private-passphrase",
        },
    }
    assert (
        auth_client.put(
            "/api/settings/exchanges/okx",
            headers={"X-CSRF-Token": csrf},
            json=payload,
        ).status_code
        == 200
    )

    class FakeConnector:
        def balances(self) -> list[Balance]:
            return [Balance("BTC", 0.75, 0.25, 1.0)]

        def verify(self) -> AccountVerification:
            return AccountVerification("verified", 1)

    from quantcanvas.api import auth_routes

    def fake_connector(
        exchange: str,
        credentials: dict[str, str],
        environment: str,
    ) -> FakeConnector:
        assert (exchange, environment) == ("okx", "global")
        assert credentials == {
            "apiKey": "okx-public-key",
            "secret": "okx-secret-value",
            "password": "private-passphrase",
        }
        return FakeConnector()

    monkeypatch.setattr(auth_routes, "account_connector", fake_connector)
    response = auth_client.get("/api/settings/exchanges/okx/balances")
    assert response.status_code == 200
    assert response.json()["balances"] == [
        {"asset": "BTC", "free": 0.75, "locked": 0.25, "total": 1.0}
    ]

    assert (
        auth_client.post(
            "/api/admin/users",
            headers={"X-CSRF-Token": csrf},
            json={"username": "regular", "password": "regular-user-password", "role": "user"},
        ).status_code
        == 201
    )
    auth_client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert (
        auth_client.post(
            "/api/auth/login",
            json={"username": "regular", "password": "regular-user-password"},
        ).status_code
        == 200
    )
    assert auth_client.get("/api/settings/exchanges/okx/balances").status_code == 404


def test_legacy_credential_schema_is_migrated_without_losing_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path))
    from quantcanvas.auth import database, security

    database_path = tmp_path / "quantcanvas.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_login_at TEXT
            );
            CREATE TABLE exchange_credentials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                exchange TEXT NOT NULL CHECK (exchange IN ('binance', 'gate')),
                environment TEXT NOT NULL,
                api_key_encrypted BLOB NOT NULL,
                api_secret_encrypted BLOB NOT NULL,
                api_key_hint TEXT NOT NULL,
                verified_at TEXT,
                verification_status TEXT NOT NULL DEFAULT 'unverified',
                verification_message TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(user_id, exchange)
            );
            """
        )
        connection.execute(
            "INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
            ("legacy", "unused", "user", "2026-01-01T00:00:00+00:00"),
        )
        connection.execute(
            """INSERT INTO exchange_credentials
            (user_id,exchange,environment,api_key_encrypted,api_secret_encrypted,
             api_key_hint,updated_at) VALUES(?,?,?,?,?,?,?)""",
            (
                1,
                "binance",
                "us",
                security.encrypt_secret("legacy-public-key"),
                security.encrypt_secret("legacy-secret-value"),
                "lega••••••••-key",
                "2026-01-01T00:00:00+00:00",
            ),
        )

    database.initialize()
    with database.connect() as connection:
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(exchange_credentials)")
        }
        row = connection.execute("SELECT * FROM exchange_credentials").fetchone()
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert "credentials_encrypted" in columns
    assert row["exchange"] == "binance"
    assert revision == "0006_paper_market_exchange"
    with database.connect() as connection:
        ledger_tables = {
            row["name"]
            for row in connection.execute(
                """SELECT name FROM sqlite_master WHERE type='table'
                AND (name LIKE 'paper_%' OR name LIKE 'broker_%')"""
            )
        }
    assert ledger_tables == {
        "paper_runs",
        "paper_bars",
        "paper_orders",
        "broker_orders",
        "broker_order_attempts",
        "paper_fills",
        "paper_account_snapshots",
    }
    with database.connect() as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='history_download_jobs'"
        ).fetchone()
        paper_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(paper_runs)")
        }
    assert "market_exchange" in paper_columns
    decrypted = security.decrypt_secret(row["credentials_encrypted"])
    assert '"apiKey":"legacy-public-key"' in decrypted
    assert '"secret":"legacy-secret-value"' in decrypted
