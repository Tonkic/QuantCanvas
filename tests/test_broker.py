from __future__ import annotations

from pathlib import Path
from typing import Any

import ccxt
import pytest
from fastapi.testclient import TestClient

from quantcanvas.auth import service
from quantcanvas.core import BrokerOrderRequest, OrderSide, OrderType


class FakeSandboxExchange:
    create_calls = 0

    def __init__(self, on_create: Any | None = None) -> None:
        self.on_create = on_create
        self.sandbox = False
        self.has = {"createOrder": True, "fetchOrder": False, "fetchOpenOrders": True}
        self.markets = {
            "BTC/USDT": {
                "symbol": "BTC/USDT",
                "active": True,
                "spot": True,
                "contract": False,
                "precision": {"amount": 3, "price": 2},
                "limits": {
                    "amount": {"min": 0.001, "max": 100},
                    "price": {"min": 1, "max": None},
                    "cost": {"min": 5, "max": None},
                },
            }
        }

    def set_sandbox_mode(self, enabled: bool) -> None:
        self.sandbox = enabled

    def load_markets(self) -> dict:
        return self.markets

    def amount_to_precision(self, _symbol: str, amount: float) -> str:
        return f"{amount:.3f}"

    def price_to_precision(self, _symbol: str, price: float) -> str:
        return f"{price:.2f}"

    def feature_value(self, _symbol: str, _method: str, feature: str) -> Any:
        if feature == "timeInForce":
            return {"GTC": True, "IOC": True, "FOK": True}
        if feature == "reduceOnly":
            return bool(self.markets["BTC/USDT"].get("contract"))
        return None

    def create_order(
        self,
        symbol: str,
        order_type: str,
        side: str,
        amount: float,
        price: float | None,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        self.__class__.create_calls += 1
        if self.on_create:
            self.on_create()
        return {
            "id": "exchange-order-1",
            "clientOrderId": next(iter(params.values())),
            "symbol": symbol,
            "type": order_type,
            "side": side,
            "amount": amount,
            "price": price,
            "status": "open",
            "filled": 0,
            "remaining": amount,
            "average": None,
        }

    def close(self) -> None:
        pass

    def fetch_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        return []


@pytest.fixture
def broker_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[int, Path]:
    monkeypatch.setenv("QUANTCANVAS_DATA_DIR", str(tmp_path))
    service.get_auth_service.cache_clear()
    auth = service.get_auth_service()
    user = auth.bootstrap("broker-admin", "broker-admin-password")
    auth.save_credential(
        user["id"],
        "binance",
        "testnet",
        {"apiKey": "test-key", "secret": "test-secret"},
    )
    FakeSandboxExchange.create_calls = 0
    yield user["id"], tmp_path
    service.get_auth_service.cache_clear()


def request() -> BrokerOrderRequest:
    return BrokerOrderRequest(
        exchange="binance",
        environment="testnet",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        quantity=0.123456,
        order_type=OrderType.LIMIT,
        limit_price=50_000.129,
        time_in_force="GTC",
    )


def test_sandbox_order_is_persisted_before_submit_and_idempotent(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    broker: SandboxBroker

    def assert_prepared() -> None:
        prepared = broker.get_order(user_id, "intent-alpha")
        assert prepared["status"] == "prepared"
        assert prepared["attempts"][0]["status"] == "prepared"

    exchange = FakeSandboxExchange(assert_prepared)
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    created = broker.submit(user_id, request(), idempotency_key="intent-alpha")

    assert created["id"] == "intent-alpha"
    assert created["status"] == "open"
    assert created["exchange_order_id"] == "exchange-order-1"
    assert created["quantity"] == 0.123
    assert created["limit_price"] == 50_000.13
    assert created["client_order_id"].startswith("qc-")
    assert exchange.sandbox is True
    assert FakeSandboxExchange.create_calls == 1

    repeated = broker.submit(user_id, request(), idempotency_key="intent-alpha")
    assert repeated == created
    assert FakeSandboxExchange.create_calls == 1


def test_live_credential_is_rejected_without_persisting_or_submitting(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    auth = service.get_auth_service()
    auth.save_credential(
        user_id,
        "binance",
        "global",
        {"apiKey": "live-key", "secret": "live-secret"},
    )
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    live = BrokerOrderRequest(
        exchange="binance",
        environment="global",
        symbol="BTC/USDT",
        side=OrderSide.BUY,
        quantity=0.1,
    )
    with pytest.raises(ValueError, match="sandbox execution only"):
        broker.submit(user_id, live, idempotency_key="live-attempt")
    with pytest.raises(KeyError):
        broker.get_order(user_id, "live-attempt")
    assert FakeSandboxExchange.create_calls == 0


def test_recovered_prepared_order_becomes_uncertain_without_resubmission(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    normalized = broker._normalize_request(exchange, exchange.load_markets(), request())
    broker._prepare(
        user_id,
        "crashed-order",
        normalized,
        "qc-crashed",
        broker._request_fingerprint(request()),
    )
    recovered = broker.submit(user_id, request(), idempotency_key="crashed-order")
    assert recovered["status"] == "uncertain"
    assert FakeSandboxExchange.create_calls == 0


def test_client_order_ids_fit_gate_and_common_exchange_limits() -> None:
    from quantcanvas.broker import SandboxBroker

    common = SandboxBroker._client_order_id(1, "binance", "same-input")
    gate = SandboxBroker._client_order_id(1, "gate", "same-input")
    assert common == SandboxBroker._client_order_id(1, "binance", "same-input")
    assert len(common) <= 27
    assert gate.startswith("t-")
    assert len(gate) <= 28


def test_timeout_becomes_uncertain_and_requires_explicit_reconciliation(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class TimeoutThenFound(FakeSandboxExchange):
        def create_order(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.__class__.create_calls += 1
            raise ccxt.RequestTimeout("private response with possible secrets")

        def fetch_open_orders(self, symbol: str) -> list[dict[str, Any]]:
            order = broker.get_order(user_id, "timeout-order")
            return [
                {
                    "id": "found-after-timeout",
                    "clientOrderId": order["client_order_id"],
                    "symbol": symbol,
                    "status": "open",
                    "filled": 0,
                    "remaining": order["quantity"],
                    "average": None,
                }
            ]

    exchange = TimeoutThenFound()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    uncertain = broker.submit(user_id, request(), idempotency_key="timeout-order")
    assert uncertain["status"] == "uncertain"
    assert uncertain["last_error"] == "submission result is uncertain; reconciliation required"
    assert uncertain["attempts"][0]["status"] == "uncertain"
    assert "secrets" not in str(uncertain)
    assert TimeoutThenFound.create_calls == 1

    repeated = broker.submit(user_id, request(), idempotency_key="timeout-order")
    assert repeated["status"] == "uncertain"
    assert TimeoutThenFound.create_calls == 1

    reconciled = broker.reconcile(user_id, "timeout-order")
    assert reconciled["status"] == "open"
    assert reconciled["exchange_order_id"] == "found-after-timeout"
    assert reconciled["last_error"] is None
    assert TimeoutThenFound.create_calls == 1


def test_reconciliation_not_found_keeps_uncertain_and_never_resubmits(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class AlwaysTimeout(FakeSandboxExchange):
        def create_order(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.__class__.create_calls += 1
            raise ccxt.NetworkError("connection lost")

    exchange = AlwaysTimeout()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    broker.submit(user_id, request(), idempotency_key="still-uncertain")
    reconciled = broker.reconcile(user_id, "still-uncertain")
    assert reconciled["status"] == "uncertain"
    assert reconciled["last_error"] == "order not found during reconciliation; do not resubmit"
    assert AlwaysTimeout.create_calls == 1


def test_idempotency_key_cannot_be_reused_for_different_order_details(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    broker.submit(user_id, request(), idempotency_key="same-key")
    original = request()
    changed = BrokerOrderRequest(
        original.exchange,
        original.environment,
        original.symbol,
        original.side,
        0.5,
        original.order_type,
        original.limit_price,
        original.time_in_force,
        original.reduce_only,
    )
    with pytest.raises(ValueError, match="different order"):
        broker.submit(user_id, changed, idempotency_key="same-key")
    assert FakeSandboxExchange.create_calls == 1


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda exchange: exchange.markets.pop("BTC/USDT"), "symbol is not available"),
        (
            lambda exchange: exchange.markets["BTC/USDT"].update(active=False),
            "symbol is inactive",
        ),
        (
            lambda exchange: exchange.markets["BTC/USDT"]["limits"]["amount"].update(min=1),
            "amount is below exchange minimum",
        ),
        (
            lambda exchange: exchange.markets["BTC/USDT"]["limits"]["cost"].update(min=100_000),
            "cost is below exchange minimum",
        ),
    ],
)
def test_market_capability_and_limit_failures_happen_before_submit(
    broker_environment: tuple[int, Path], mutate: Any, message: str
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    mutate(exchange)
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    with pytest.raises(ValueError, match=message):
        broker.submit(user_id, request(), idempotency_key=f"limit-{message}")
    assert FakeSandboxExchange.create_calls == 0


def test_rounding_to_zero_and_spot_reduce_only_are_rejected_before_submit(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    too_small = BrokerOrderRequest(
        "binance", "testnet", "BTC/USDT", OrderSide.BUY, 0.0001
    )
    with pytest.raises(ValueError, match="rounds to zero"):
        broker.submit(user_id, too_small, idempotency_key="round-zero")
    reduce_only = BrokerOrderRequest(
        "binance",
        "testnet",
        "BTC/USDT",
        OrderSide.SELL,
        0.1,
        reduce_only=True,
    )
    with pytest.raises(ValueError, match="contract markets"):
        broker.submit(user_id, reduce_only, idempotency_key="spot-reduce")
    assert FakeSandboxExchange.create_calls == 0


def test_exchange_rejection_is_safe_and_terminal(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class Rejected(FakeSandboxExchange):
        def create_order(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.__class__.create_calls += 1
            raise ccxt.InsufficientFunds("private URL and secret signature")

    exchange = Rejected()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    rejected = broker.submit(user_id, request(), idempotency_key="rejected-order")
    assert rejected["status"] == "rejected"
    assert rejected["last_error"] == "sandbox account has insufficient funds"
    assert "secret" not in str(rejected)
    repeated = broker.submit(user_id, request(), idempotency_key="rejected-order")
    assert repeated == rejected
    assert Rejected.create_calls == 1


def test_closed_acknowledgement_without_fill_fields_uses_requested_quantity(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class ImmediatelyFilled(FakeSandboxExchange):
        def create_order(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            payload = super().create_order(*args, **kwargs)
            payload.update(status="closed", filled=None, remaining=None)
            return payload

    broker = SandboxBroker(exchange_factory=lambda *_args: ImmediatelyFilled())
    filled = broker.submit(user_id, request(), idempotency_key="fast-fill")
    assert filled["status"] == "filled"
    assert filled["filled"] == filled["quantity"]
    assert filled["remaining"] == 0


@pytest.mark.parametrize("field", ["text", "clOrdId", "newClientOrderId"])
def test_reconciliation_matches_exchange_specific_client_id_fields(
    broker_environment: tuple[int, Path], field: str
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class TimeoutThenExchangeSpecific(FakeSandboxExchange):
        def create_order(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise ccxt.RequestTimeout("private response")

        def fetch_open_orders(self, symbol: str) -> list[dict[str, Any]]:
            order = broker.get_order(user_id, f"specific-{field}")
            return [
                {
                    "id": f"found-{field}",
                    "symbol": symbol,
                    "status": "open",
                    "remaining": order["quantity"],
                    "info": {field: order["client_order_id"]},
                }
            ]

    exchange = TimeoutThenExchangeSpecific()
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    broker.submit(user_id, request(), idempotency_key=f"specific-{field}")
    reconciled = broker.reconcile(user_id, f"specific-{field}")
    assert reconciled["exchange_order_id"] == f"found-{field}"


def test_time_in_force_requires_declared_exchange_capability(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    exchange.feature_value = None  # type: ignore[method-assign]
    broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    with pytest.raises(ValueError, match="does not declare timeInForce support"):
        broker.submit(user_id, request(), idempotency_key="unknown-tif")


def test_reconciliation_transport_failure_stays_uncertain_and_safe(
    broker_environment: tuple[int, Path],
) -> None:
    user_id, _ = broker_environment
    from quantcanvas.broker import SandboxBroker

    class ReconcileTimeout(FakeSandboxExchange):
        def create_order(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise ccxt.RequestTimeout("private submit data")

        def fetch_open_orders(self, _symbol: str) -> list[dict[str, Any]]:
            raise ccxt.NetworkError("private reconcile data")

    broker = SandboxBroker(exchange_factory=lambda *_args: ReconcileTimeout())
    broker.submit(user_id, request(), idempotency_key="reconcile-network")
    order = broker.reconcile(user_id, "reconcile-network")
    assert order["status"] == "uncertain"
    assert order["last_error"] == (
        "reconciliation is temporarily unavailable; order remains uncertain"
    )
    assert "private" not in str(order)


def test_broker_api_requires_auth_csrf_confirmation_and_isolates_users(
    broker_environment: tuple[int, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from quantcanvas.api import broker_routes
    from quantcanvas.api.app import app
    from quantcanvas.broker import SandboxBroker

    exchange = FakeSandboxExchange()
    fake_broker = SandboxBroker(exchange_factory=lambda *_args: exchange)
    monkeypatch.setattr(broker_routes, "broker", lambda: fake_broker)
    payload = {
        "idempotency_key": "api-order-1",
        "exchange": "binance",
        "environment": "testnet",
        "symbol": "BTC/USDT",
        "side": "buy",
        "quantity": 0.1,
        "order_type": "limit",
        "limit_price": 50_000,
        "time_in_force": "GTC",
        "confirmation": "SANDBOX",
    }
    with TestClient(app) as client:
        assert client.get("/api/broker/orders").status_code == 401
        login = client.post(
            "/api/auth/login",
            json={"username": "broker-admin", "password": "broker-admin-password"},
        )
        csrf = login.json()["csrf_token"]
        assert client.post("/api/broker/orders", json=payload).status_code == 403
        invalid = {**payload, "confirmation": "LIVE"}
        assert (
            client.post(
                "/api/broker/orders",
                headers={"X-CSRF-Token": csrf},
                json=invalid,
            ).status_code
            == 422
        )
        created = client.post(
            "/api/broker/orders",
            headers={"X-CSRF-Token": csrf},
            json=payload,
        )
        assert created.status_code == 201
        assert client.get("/api/broker/orders").json()[0]["id"] == "api-order-1"
        assert client.get("/api/broker/orders/api-order-1").status_code == 200
        assert (
            client.post(
                "/api/admin/users",
                headers={"X-CSRF-Token": csrf},
                json={
                    "username": "broker-user",
                    "password": "broker-user-password",
                    "role": "user",
                },
            ).status_code
            == 201
        )
        assert (
            client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )
        second_login = client.post(
            "/api/auth/login",
            json={"username": "broker-user", "password": "broker-user-password"},
        )
        assert second_login.status_code == 200
        assert client.get("/api/broker/orders").json() == []
        assert client.get("/api/broker/orders/api-order-1").status_code == 404
