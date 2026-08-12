from __future__ import annotations

import os
import re
import sqlite3
from typing import Annotated, Literal

import ccxt
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from connectors.private_accounts import (
    CredentialVerificationError,
    account_connector,
    exchange_catalogue,
    required_credentials,
    settings_for,
)
from quantcanvas.auth import get_auth_service

router = APIRouter(prefix="/api")
SESSION_COOKIE = "qc_session"
CSRF_COOKIE = "qc_csrf"


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[\w.@+-]+$")
    password: str = Field(min_length=10, max_length=256)


class CreateUser(Credentials):
    role: Literal["admin", "user"] = "user"


class UpdateUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "user"] | None = None
    active: bool | None = None


class SaveCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment: str = Field(min_length=2, max_length=32)
    credentials: dict[str, str]


EXCHANGE_ID = re.compile(r"^[a-z0-9_-]{1,64}$")


def validate_exchange(exchange: str) -> str:
    if not EXCHANGE_ID.fullmatch(exchange) or exchange not in ccxt.exchanges:
        raise HTTPException(status_code=404, detail="unsupported CCXT exchange")
    return exchange


def secure_cookie() -> bool:
    return os.getenv("QUANTCANVAS_SECURE_COOKIES", "0") == "1"


def set_session_cookies(response: Response, token: str, csrf: str) -> None:
    common = {"secure": secure_cookie(), "samesite": "lax", "path": "/", "max_age": 604800}
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **common)
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, **common)


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def require_user(
    qc_session: Annotated[str | None, Cookie()] = None,
) -> dict:
    user = get_auth_service().session_user(qc_session)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required"
        )
    return user


def require_admin(user: Annotated[dict, Depends(require_user)]) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="administrator required")
    return user


def require_csrf(
    qc_session: Annotated[str | None, Cookie()] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> None:
    if not get_auth_service().validate_csrf(qc_session, x_csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid CSRF token")


@router.get("/auth/status")
def auth_status() -> dict[str, bool]:
    return {"setup_required": get_auth_service().setup_required()}


@router.post("/auth/bootstrap", status_code=201)
def bootstrap(payload: Credentials) -> dict:
    try:
        return get_auth_service().bootstrap(payload.username, payload.password)
    except (ValueError, sqlite3.IntegrityError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/auth/login")
def login(payload: Credentials, response: Response) -> dict:
    session = get_auth_service().authenticate(payload.username, payload.password)
    if not session:
        raise HTTPException(status_code=401, detail="invalid username or password")
    set_session_cookies(response, session.token, session.csrf_token)
    return {"user": session.user, "csrf_token": session.csrf_token}


@router.get("/auth/me")
def me(user: Annotated[dict, Depends(require_user)]) -> dict:
    return user


@router.post("/auth/logout", dependencies=[Depends(require_csrf)])
def logout(response: Response, qc_session: Annotated[str | None, Cookie()] = None) -> dict:
    get_auth_service().logout(qc_session)
    clear_session_cookies(response)
    return {"ok": True}


@router.get("/admin/users")
def list_users(_: Annotated[dict, Depends(require_admin)]) -> list[dict]:
    return get_auth_service().list_users()


@router.post("/admin/users", status_code=201, dependencies=[Depends(require_csrf)])
def create_user(payload: CreateUser, _: Annotated[dict, Depends(require_admin)]) -> dict:
    try:
        return get_auth_service().create_user(payload.username, payload.password, payload.role)
    except sqlite3.IntegrityError as error:
        raise HTTPException(status_code=409, detail="username already exists") from error


@router.patch("/admin/users/{user_id}", dependencies=[Depends(require_csrf)])
def update_user(
    user_id: int,
    payload: UpdateUser,
    admin: Annotated[dict, Depends(require_admin)],
) -> dict:
    if user_id == admin["id"] and payload.active is False:
        raise HTTPException(status_code=400, detail="cannot disable your own account")
    try:
        return get_auth_service().update_user(user_id, payload.role, payload.active)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="user not found") from error


@router.get("/settings/exchanges")
def credential_metadata(user: Annotated[dict, Depends(require_user)]) -> list[dict]:
    return get_auth_service().credential_metadata(user["id"])


@router.get("/settings/exchange-catalogue")
def ccxt_exchange_catalogue(_: Annotated[dict, Depends(require_user)]) -> list[dict]:
    return exchange_catalogue()


@router.put(
    "/settings/exchanges/{exchange}",
    dependencies=[Depends(require_csrf)],
)
def save_credential(
    exchange: str,
    payload: SaveCredential,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    validate_exchange(exchange)
    try:
        settings_for(exchange, payload.environment)
        required = required_credentials(exchange)
    except CredentialVerificationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    allowed_fields = required | {"apiKey", "secret", "password"}
    unknown = set(payload.credentials) - allowed_fields
    if unknown:
        raise HTTPException(status_code=422, detail="unsupported credential fields")
    missing = sorted(field for field in required if not payload.credentials.get(field, "").strip())
    if missing:
        raise HTTPException(
            status_code=422, detail=f"missing required credentials: {', '.join(missing)}"
        )
    get_auth_service().save_credential(
        user["id"], exchange, payload.environment, payload.credentials
    )
    return {"ok": True}


@router.post(
    "/settings/exchanges/{exchange}/verify",
    dependencies=[Depends(require_csrf)],
)
def verify_credential(
    exchange: str,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    validate_exchange(exchange)
    credential = get_auth_service().credential_secrets(user["id"], exchange)
    if not credential:
        raise HTTPException(status_code=404, detail="credentials not configured")
    try:
        connector = account_connector(
            exchange, credential["credentials"], credential["environment"]
        )
        result = connector.verify()
    except CredentialVerificationError as error:
        get_auth_service().set_verification(user["id"], exchange, False, str(error))
        raise HTTPException(status_code=422, detail=str(error)) from error
    message = f"{result.message}; non-zero assets: {result.non_zero_assets}"
    get_auth_service().set_verification(user["id"], exchange, True, message)
    return {"verified": True, "message": message}


@router.get("/settings/exchanges/{exchange}/balances")
def exchange_balances(
    exchange: str,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    validate_exchange(exchange)
    credential = get_auth_service().credential_secrets(user["id"], exchange)
    if not credential:
        raise HTTPException(status_code=404, detail="credentials not configured")
    try:
        connector = account_connector(
            exchange, credential["credentials"], credential["environment"]
        )
        balances = connector.balances()
    except CredentialVerificationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "exchange": exchange,
        "environment": credential["environment"],
        "balances": [
            {"asset": item.asset, "free": item.free, "locked": item.locked, "total": item.total}
            for item in balances
        ],
    }


@router.delete(
    "/settings/exchanges/{exchange}",
    dependencies=[Depends(require_csrf)],
)
def delete_credential(
    exchange: str,
    user: Annotated[dict, Depends(require_user)],
) -> dict:
    validate_exchange(exchange)
    get_auth_service().delete_credential(user["id"], exchange)
    return {"ok": True}
