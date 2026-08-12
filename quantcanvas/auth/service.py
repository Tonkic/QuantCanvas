from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

from .database import connect, initialize
from .security import (
    decrypt_secret,
    encrypt_secret,
    hash_password,
    key_hint,
    random_token,
    token_digest,
    verify_password,
)


def now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    return value.isoformat()


@dataclass(frozen=True, slots=True)
class Session:
    token: str
    csrf_token: str
    user: dict[str, Any]


class AuthService:
    def __init__(self) -> None:
        initialize()

    def setup_required(self) -> bool:
        with connect() as database:
            return database.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    def bootstrap(self, username: str, password: str) -> dict[str, Any]:
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            if database.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
                raise ValueError("initial administrator already exists")
            cursor = database.execute(
                "INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
                (username.strip(), hash_password(password), "admin", iso(now())),
            )
            return self.get_user(cursor.lastrowid, database)

    def authenticate(self, username: str, password: str) -> Session | None:
        with connect() as database:
            row = database.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)
            ).fetchone()
            if (
                row is None
                or not row["active"]
                or not verify_password(password, row["password_hash"])
            ):
                return None
            database.execute("UPDATE users SET last_login_at=? WHERE id=?", (iso(now()), row["id"]))
            return self._create_session(row["id"], database)

    def _create_session(self, user_id: int, database: Any) -> Session:
        token = random_token()
        csrf = random_token()
        created = now()
        database.execute(
            """INSERT INTO sessions
            (token_hash,user_id,csrf_hash,expires_at,created_at) VALUES(?,?,?,?,?)""",
            (
                token_digest(token),
                user_id,
                token_digest(csrf),
                iso(created + timedelta(days=7)),
                iso(created),
            ),
        )
        return Session(token, csrf, self.get_user(user_id, database))

    def session_user(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with connect() as database:
            row = database.execute(
                """SELECT users.* FROM sessions JOIN users ON users.id=sessions.user_id
                WHERE sessions.token_hash=? AND sessions.expires_at>? AND users.active=1""",
                (token_digest(token), iso(now())),
            ).fetchone()
            return self._public_user(row) if row else None

    def validate_csrf(self, token: str | None, csrf: str | None) -> bool:
        if not token or not csrf:
            return False
        with connect() as database:
            row = database.execute(
                "SELECT csrf_hash FROM sessions WHERE token_hash=? AND expires_at>?",
                (token_digest(token), iso(now())),
            ).fetchone()
            return bool(row and hmac.compare_digest(row["csrf_hash"], token_digest(csrf)))

    def logout(self, token: str | None) -> None:
        if token:
            with connect() as database:
                database.execute("DELETE FROM sessions WHERE token_hash=?", (token_digest(token),))

    def list_users(self) -> list[dict[str, Any]]:
        with connect() as database:
            return [
                self._public_user(row)
                for row in database.execute("SELECT * FROM users ORDER BY id")
            ]

    def create_user(self, username: str, password: str, role: str) -> dict[str, Any]:
        with connect() as database:
            cursor = database.execute(
                "INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
                (username.strip(), hash_password(password), role, iso(now())),
            )
            return self.get_user(cursor.lastrowid, database)

    def update_user(self, user_id: int, role: str | None, active: bool | None) -> dict[str, Any]:
        with connect() as database:
            current = database.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not current:
                raise KeyError(user_id)
            database.execute(
                "UPDATE users SET role=?, active=? WHERE id=?",
                (
                    role or current["role"],
                    int(active if active is not None else current["active"]),
                    user_id,
                ),
            )
            if active is False:
                database.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return self.get_user(user_id, database)

    def credential_metadata(self, user_id: int) -> list[dict[str, Any]]:
        with connect() as database:
            rows = database.execute(
                """SELECT exchange,environment,api_key_hint,verified_at,verification_status,
                verification_message,updated_at FROM exchange_credentials
                WHERE user_id=? ORDER BY exchange""",
                (user_id,),
            )
            return [dict(row) for row in rows]

    def save_credential(
        self,
        user_id: int,
        exchange: str,
        environment: str,
        credentials: dict[str, str],
    ) -> None:
        timestamp = iso(now())
        normalized = {key: value.strip() for key, value in credentials.items() if value.strip()}
        hint_source = normalized.get("apiKey") or normalized.get("walletAddress") or exchange
        with connect() as database:
            database.execute(
                """INSERT INTO exchange_credentials
                (user_id,exchange,environment,credentials_encrypted,api_key_hint,updated_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,exchange) DO UPDATE SET
                environment=excluded.environment,credentials_encrypted=excluded.credentials_encrypted,
                api_key_hint=excluded.api_key_hint,
                verified_at=NULL,verification_status='unverified',verification_message=NULL,
                updated_at=excluded.updated_at""",
                (
                    user_id,
                    exchange,
                    environment,
                    encrypt_secret(json.dumps(normalized, separators=(",", ":"))),
                    key_hint(hint_source),
                    timestamp,
                ),
            )

    def credential_secrets(self, user_id: int, exchange: str) -> dict[str, Any] | None:
        with connect() as database:
            row = database.execute(
                "SELECT * FROM exchange_credentials WHERE user_id=? AND exchange=?",
                (user_id, exchange),
            ).fetchone()
            if not row:
                return None
            return {
                "exchange": row["exchange"],
                "environment": row["environment"],
                "credentials": json.loads(decrypt_secret(row["credentials_encrypted"])),
            }

    def set_verification(self, user_id: int, exchange: str, ok: bool, message: str) -> None:
        with connect() as database:
            database.execute(
                """UPDATE exchange_credentials SET verification_status=?,verification_message=?,
                verified_at=? WHERE user_id=? AND exchange=?""",
                (
                    "verified" if ok else "failed",
                    message,
                    iso(now()) if ok else None,
                    user_id,
                    exchange,
                ),
            )

    def delete_credential(self, user_id: int, exchange: str) -> None:
        with connect() as database:
            database.execute(
                "DELETE FROM exchange_credentials WHERE user_id=? AND exchange=?",
                (user_id, exchange),
            )

    def get_user(self, user_id: int, database: Any | None = None) -> dict[str, Any]:
        if database is not None:
            row = database.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise KeyError(user_id)
            return self._public_user(row)
        with connect() as connection:
            return self.get_user(user_id, connection)

    @staticmethod
    def _public_user(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
            "active": bool(row["active"]),
            "created_at": row["created_at"],
            "last_login_at": row["last_login_at"],
        }


@lru_cache
def get_auth_service() -> AuthService:
    return AuthService()
