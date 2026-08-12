from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import ccxt


class CredentialVerificationError(RuntimeError):
    """A safe, user-facing failure produced by a private exchange connector."""


@dataclass(frozen=True, slots=True)
class Balance:
    asset: str
    free: float
    locked: float
    total: float


@dataclass(frozen=True, slots=True)
class AccountVerification:
    message: str
    non_zero_assets: int


class ExchangeAccountConnector(Protocol):
    def balances(self) -> list[Balance]: ...

    def verify(self) -> AccountVerification: ...


@dataclass(frozen=True, slots=True)
class CcxtExchangeSettings:
    exchange_id: str
    sandbox: bool = False
    hostname: str | None = None
    default_type: str = "spot"


SPECIAL_ENVIRONMENTS: dict[tuple[str, str], CcxtExchangeSettings] = {
    ("binance", "global"): CcxtExchangeSettings("binance"),
    ("binance", "us"): CcxtExchangeSettings("binanceus"),
    ("binance", "testnet"): CcxtExchangeSettings("binance", sandbox=True),
    ("gate", "live"): CcxtExchangeSettings("gate"),
    # Gate does not offer a spot sandbox. Its CCXT sandbox is a futures environment.
    ("gate", "testnet"): CcxtExchangeSettings("gate", sandbox=True, default_type="swap"),
    ("okx", "global"): CcxtExchangeSettings("okx", hostname="www.okx.com"),
    ("okx", "us"): CcxtExchangeSettings("okx", hostname="us.okx.com"),
    ("okx", "eea"): CcxtExchangeSettings("okx", hostname="eea.okx.com"),
    ("okx", "demo"): CcxtExchangeSettings("okx", sandbox=True, hostname="www.okx.com"),
}

CREDENTIAL_LABELS = {
    "apiKey": "API Key",
    "secret": "API Secret",
    "uid": "UID",
    "accountId": "Account ID",
    "login": "Login",
    "password": "Password / Passphrase",
    "twofa": "Two-factor token",
    "privateKey": "Private Key",
    "walletAddress": "Wallet Address",
    "token": "Token",
}


@lru_cache
def exchange_catalogue() -> list[dict[str, Any]]:
    """Return the installed CCXT exchange catalogue without making network requests."""
    catalogue = []
    for exchange_id in ccxt.exchanges:
        exchange_class = getattr(ccxt, exchange_id)
        exchange = exchange_class()
        required = [
            {"name": name, "label": CREDENTIAL_LABELS.get(name, name), "secret": is_secret(name)}
            for name, enabled in exchange.requiredCredentials.items()
            if enabled
        ]
        environments = environment_options(exchange_id, bool(exchange.urls.get("test")))
        catalogue.append(
            {
                "id": exchange_id,
                "name": exchange.name,
                "countries": list(exchange.countries or []),
                "credentials": required,
                "environments": environments,
                "supports_balances": bool(exchange.has.get("fetchBalance")),
            }
        )
        close = getattr(exchange, "close", None)
        if callable(close):
            close()
    return sorted(catalogue, key=lambda item: (item["name"].lower(), item["id"]))


def environment_options(exchange_id: str, sandbox_supported: bool = False) -> list[dict[str, Any]]:
    special = {
        "binance": [
            ("global", "Global"),
            ("us", "Binance.US"),
            ("testnet", "Spot Testnet"),
        ],
        "binanceus": [("live", "Live")],
        "gate": [("live", "Live"), ("testnet", "Testnet (Futures)")],
        "okx": [
            ("global", "Global"),
            ("us", "US/AU"),
            ("eea", "EEA"),
            ("demo", "Demo Trading"),
        ],
    }
    values = special.get(exchange_id)
    if values is None:
        values = [("live", "Live")]
        if sandbox_supported:
            values.append(("sandbox", "Sandbox / Testnet"))
    return [{"id": value, "label": label} for value, label in values]


def is_secret(name: str) -> bool:
    return name not in {"uid", "accountId", "login", "walletAddress"}


def settings_for(exchange_id: str, environment: str) -> CcxtExchangeSettings:
    if exchange_id not in ccxt.exchanges:
        raise CredentialVerificationError(f"unsupported CCXT exchange: {exchange_id}")
    special = SPECIAL_ENVIRONMENTS.get((exchange_id, environment))
    if special:
        return special
    catalogue_item = next(item for item in exchange_catalogue() if item["id"] == exchange_id)
    allowed = {item["id"] for item in catalogue_item["environments"]}
    if environment not in allowed:
        raise CredentialVerificationError(f"unsupported {exchange_id} environment: {environment}")
    if environment == "live":
        return CcxtExchangeSettings(exchange_id)
    if environment == "sandbox":
        return CcxtExchangeSettings(exchange_id, sandbox=True)
    raise CredentialVerificationError(f"unsupported {exchange_id} environment: {environment}")


def required_credentials(exchange_id: str) -> set[str]:
    for item in exchange_catalogue():
        if item["id"] == exchange_id:
            return {field["name"] for field in item["credentials"]}
    raise CredentialVerificationError(f"unsupported CCXT exchange: {exchange_id}")


@dataclass(slots=True)
class CcxtAccountConnector:
    exchange_name: str
    credentials: dict[str, str]
    environment: str
    exchange_factory: Callable[[dict[str, Any]], Any] | None = None

    def balances(self) -> list[Balance]:
        exchange = None
        try:
            exchange = self._create_exchange()
            payload = exchange.fetch_balance()
            return normalize_balances(payload)
        except ccxt.BaseError as error:
            raise CredentialVerificationError(safe_ccxt_error(self.exchange_name, error)) from error
        finally:
            close = getattr(exchange, "close", None)
            if callable(close):
                close()

    def verify(self) -> AccountVerification:
        balances = self.balances()
        return AccountVerification("CCXT account read access verified", len(balances))

    def _create_exchange(self) -> Any:
        settings = settings_for(self.exchange_name, self.environment)
        exchange_class = self.exchange_factory or getattr(ccxt, settings.exchange_id, None)
        if exchange_class is None:
            raise CredentialVerificationError(
                f"CCXT does not provide exchange: {settings.exchange_id}"
            )
        options: dict[str, Any] = {
            **self.credentials,
            "enableRateLimit": True,
            "timeout": 10_000,
            "options": {
                "adjustForTimeDifference": True,
                "defaultType": settings.default_type,
            },
        }
        if settings.hostname:
            options["hostname"] = settings.hostname
        exchange = exchange_class(options)
        if settings.sandbox:
            exchange.set_sandbox_mode(True)
        return exchange


def account_connector(
    exchange: str,
    credentials: dict[str, str],
    environment: str,
) -> ExchangeAccountConnector:
    settings_for(exchange, environment)
    missing = sorted(name for name in required_credentials(exchange) if not credentials.get(name))
    if missing:
        raise CredentialVerificationError(
            f"missing required {exchange} credentials: {', '.join(missing)}"
        )
    return CcxtAccountConnector(exchange, credentials, environment)


def normalize_balances(payload: dict[str, Any]) -> list[Balance]:
    free = payload.get("free") or {}
    used = payload.get("used") or {}
    totals = payload.get("total") or {}
    assets = set(free) | set(used) | set(totals)
    balances = []
    for asset in sorted(assets):
        available = number(free.get(asset))
        locked = number(used.get(asset))
        reported_total = number(totals.get(asset))
        total = max(reported_total, available + locked)
        balances.append(Balance(asset, available, locked, total))
    return non_zero(balances)


def non_zero(balances: Iterable[Balance]) -> list[Balance]:
    return [balance for balance in balances if balance.total != 0]


def number(value: object) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def safe_ccxt_error(exchange: str, error: ccxt.BaseError) -> str:
    """Map CCXT exceptions without exposing keys, signatures, URLs or response bodies."""
    label = exchange.upper() if exchange == "okx" else exchange.title()
    if isinstance(error, ccxt.PermissionDenied):
        return f"{label} denied access; check API permissions, IP whitelist and region"
    if isinstance(error, ccxt.AuthenticationError):
        return f"{label} rejected the API credentials"
    if isinstance(error, ccxt.InvalidNonce):
        return f"{label} rejected the request timestamp; check the system clock"
    if isinstance(error, (ccxt.RateLimitExceeded, ccxt.DDoSProtection)):
        return f"{label} rate limit reached; retry later"
    if isinstance(
        error,
        (ccxt.RequestTimeout, ccxt.NetworkError, ccxt.ExchangeNotAvailable),
    ):
        return f"{label} is temporarily unavailable"
    if isinstance(error, ccxt.NotSupported):
        return f"{label} does not support this account request in the selected environment"
    return f"{label} account request failed ({type(error).__name__})"
