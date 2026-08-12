from __future__ import annotations

from typing import Any

import ccxt
import pytest

from connectors import private_accounts


class FakeExchange:
    instances: list[FakeExchange] = []

    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        self.sandbox = False
        self.closed = False
        self.__class__.instances.append(self)

    def set_sandbox_mode(self, enabled: bool) -> None:
        self.sandbox = enabled

    def fetch_balance(self) -> dict[str, Any]:
        return {
            "free": {"BTC": 1, "ETH": 0, "USDT": 2},
            "used": {"BTC": 0.25, "ETH": 0, "USDT": 0},
            "total": {"BTC": 1.25, "ETH": 0},
        }

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def clear_fake_instances() -> None:
    FakeExchange.instances.clear()


@pytest.mark.parametrize(
    ("exchange", "environment", "exchange_id", "hostname", "sandbox", "default_type"),
    [
        ("binance", "global", "binance", None, False, "spot"),
        ("binance", "us", "binanceus", None, False, "spot"),
        ("binance", "testnet", "binance", None, True, "spot"),
        ("gate", "live", "gate", None, False, "spot"),
        ("gate", "testnet", "gate", None, True, "swap"),
        ("okx", "global", "okx", "www.okx.com", False, "spot"),
        ("okx", "us", "okx", "us.okx.com", False, "spot"),
        ("okx", "eea", "okx", "eea.okx.com", False, "spot"),
        ("okx", "demo", "okx", "www.okx.com", True, "spot"),
    ],
)
def test_ccxt_environment_mapping_and_balance_normalization(
    monkeypatch: pytest.MonkeyPatch,
    exchange: str,
    environment: str,
    exchange_id: str,
    hostname: str | None,
    sandbox: bool,
    default_type: str,
) -> None:
    monkeypatch.setattr(private_accounts.ccxt, exchange_id, FakeExchange)
    connector = private_accounts.account_connector(
        exchange,
        {
            "apiKey": "api-key",
            "secret": "api-secret",
            **({"password": "passphrase"} if exchange == "okx" else {}),
        },
        environment,
    )

    assert connector.balances() == [
        private_accounts.Balance("BTC", 1.0, 0.25, 1.25),
        private_accounts.Balance("USDT", 2.0, 0.0, 2.0),
    ]
    instance = FakeExchange.instances[-1]
    assert instance.options["apiKey"] == "api-key"
    assert instance.options["secret"] == "api-secret"
    assert instance.options["enableRateLimit"] is True
    assert instance.options["options"] == {
        "adjustForTimeDifference": True,
        "defaultType": default_type,
    }
    assert instance.options.get("hostname") == hostname
    assert instance.options.get("password") == ("passphrase" if exchange == "okx" else None)
    assert instance.sandbox is sandbox
    assert instance.closed is True


def test_verification_uses_ccxt_balance_interface(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(private_accounts.ccxt, "binanceus", FakeExchange)
    result = private_accounts.account_connector(
        "binance", {"apiKey": "api-key", "secret": "api-secret"}, "us"
    ).verify()
    assert result == private_accounts.AccountVerification("CCXT account read access verified", 2)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ccxt.AuthenticationError("response contains secret"), "rejected the API credentials"),
        (ccxt.PermissionDenied("private URL"), "check API permissions"),
        (ccxt.InvalidNonce("timestamp"), "check the system clock"),
        (ccxt.RateLimitExceeded("429"), "rate limit reached"),
        (ccxt.RequestTimeout("timed out"), "temporarily unavailable"),
        (ccxt.NotSupported("spot sandbox"), "does not support"),
    ],
)
def test_ccxt_errors_are_classified_without_leaking_raw_response(
    error: ccxt.BaseError,
    message: str,
) -> None:
    class FailingExchange(FakeExchange):
        def fetch_balance(self) -> dict[str, Any]:
            raise error

    connector = private_accounts.CcxtAccountConnector(
        "binance",
        {"apiKey": "api-key", "secret": "api-secret"},
        "global",
        exchange_factory=FailingExchange,
    )
    with pytest.raises(private_accounts.CredentialVerificationError, match=message) as raised:
        connector.balances()
    assert "secret" not in str(raised.value)
    assert "private URL" not in str(raised.value)
    assert FakeExchange.instances[-1].closed is True


def test_okx_connector_requires_passphrase() -> None:
    with pytest.raises(private_accounts.CredentialVerificationError, match="password"):
        private_accounts.account_connector(
            "okx", {"apiKey": "api-key", "secret": "api-secret"}, "global"
        )


def test_unsupported_environment_is_rejected_before_ccxt_is_created() -> None:
    with pytest.raises(private_accounts.CredentialVerificationError, match="unsupported"):
        private_accounts.account_connector(
            "binance", {"apiKey": "api-key", "secret": "api-secret"}, "unknown"
        )


def test_catalogue_contains_every_installed_ccxt_exchange() -> None:
    catalogue = private_accounts.exchange_catalogue()
    assert len(catalogue) == len(private_accounts.ccxt.exchanges)
    assert {item["id"] for item in catalogue} == set(private_accounts.ccxt.exchanges)
    assert next(item for item in catalogue if item["id"] == "kraken")["supports_balances"]
    assert next(item for item in catalogue if item["id"] == "kraken")["environments"] == [
        {"id": "live", "label": "Live"}
    ]
    bybit = next(item for item in catalogue if item["id"] == "bybit")
    assert {item["id"] for item in bybit["environments"]} == {"live", "sandbox"}
