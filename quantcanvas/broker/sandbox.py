from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import ccxt

from connectors.private_accounts import (
    CcxtAccountConnector,
    CredentialVerificationError,
    settings_for,
)
from quantcanvas.auth import get_auth_service
from quantcanvas.auth.database import connect, initialize
from quantcanvas.core import BrokerOrderRequest, BrokerOrderStatus


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SandboxBroker:
    """Durable, idempotent CCXT sandbox order submission seam."""

    def __init__(
        self,
        exchange_factory: Callable[[str, dict[str, str], str], Any] | None = None,
    ) -> None:
        initialize()
        self._exchange_factory = exchange_factory

    def submit(
        self,
        user_id: int,
        request: BrokerOrderRequest,
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if not idempotency_key or len(idempotency_key) > 100:
            raise ValueError("idempotency key must contain 1 to 100 characters")
        try:
            settings = settings_for(request.exchange, request.environment)
        except CredentialVerificationError as error:
            raise ValueError("unsupported sandbox exchange or environment") from error
        if not settings.sandbox:
            raise ValueError("sandbox execution only; live order submission is disabled")
        existing = self._find_order(user_id, idempotency_key)
        if existing is not None:
            self._ensure_same_request(existing, request)
            if existing["status"] == BrokerOrderStatus.PREPARED.value:
                self._mark_uncertain(user_id, idempotency_key)
            return self.get_order(user_id, idempotency_key)
        credential = get_auth_service().credential_secrets(user_id, request.exchange)
        if credential is None or credential["environment"] != request.environment:
            raise ValueError("matching sandbox credentials are not configured")
        try:
            exchange = self._create_exchange(
                request.exchange,
                credential["credentials"],
                request.environment,
            )
        except CredentialVerificationError as error:
            raise ValueError("sandbox exchange configuration is unavailable") from error
        try:
            try:
                exchange.set_sandbox_mode(True)
                markets = exchange.load_markets()
            except ccxt.BaseError as error:
                raise ValueError("sandbox market metadata is temporarily unavailable") from error
            normalized = self._normalize_request(exchange, markets, request)
            client_order_id = self._client_order_id(
                user_id, request.exchange, idempotency_key
            )
            try:
                self._prepare(
                    user_id,
                    idempotency_key,
                    normalized,
                    client_order_id,
                    self._request_fingerprint(request),
                )
            except sqlite3.IntegrityError:
                existing = self._find_order(user_id, idempotency_key)
                if existing is None:
                    raise
                self._ensure_same_request(existing, request)
                if existing["status"] == BrokerOrderStatus.PREPARED.value:
                    self._mark_uncertain(user_id, idempotency_key)
                return self.get_order(user_id, idempotency_key)
            params = self._order_params(request.exchange, normalized, client_order_id)
            try:
                response = exchange.create_order(
                    normalized.symbol,
                    normalized.order_type.value,
                    normalized.side.value,
                    normalized.quantity,
                    normalized.limit_price,
                    params,
                )
            except (
                ccxt.RequestTimeout,
                ccxt.NetworkError,
                ccxt.ExchangeNotAvailable,
            ):
                self._mark_uncertain(user_id, idempotency_key)
                return self.get_order(user_id, idempotency_key)
            except ccxt.BaseError as error:
                self._mark_rejected(user_id, idempotency_key, error)
                return self.get_order(user_id, idempotency_key)
            self._acknowledge(user_id, idempotency_key, response)
            return self.get_order(user_id, idempotency_key)
        finally:
            close = getattr(exchange, "close", None)
            if callable(close):
                close()

    def reconcile(self, user_id: int, order_id: str) -> dict[str, Any]:
        order = self.get_order(user_id, order_id)
        if order["status"] != BrokerOrderStatus.UNCERTAIN.value:
            return order
        credential = get_auth_service().credential_secrets(user_id, order["exchange"])
        if credential is None or credential["environment"] != order["environment"]:
            raise ValueError("matching sandbox credentials are not configured")
        try:
            settings = settings_for(order["exchange"], order["environment"])
        except CredentialVerificationError as error:
            raise ValueError("unsupported sandbox exchange or environment") from error
        if not settings.sandbox:
            raise ValueError("sandbox execution only; live order reconciliation is disabled")
        try:
            exchange = self._create_exchange(
                order["exchange"], credential["credentials"], order["environment"]
            )
        except CredentialVerificationError as error:
            raise ValueError("sandbox exchange configuration is unavailable") from error
        try:
            try:
                exchange.set_sandbox_mode(True)
                exchange.load_markets()
                payload = self._find_exchange_order(exchange, order)
            except (
                ccxt.RequestTimeout,
                ccxt.NetworkError,
                ccxt.ExchangeNotAvailable,
            ):
                self._reconciliation_unavailable(user_id, order_id)
                return self.get_order(user_id, order_id)
            except ccxt.BaseError:
                self._reconciliation_unavailable(user_id, order_id)
                return self.get_order(user_id, order_id)
            if payload is None:
                self._reconciliation_not_found(user_id, order_id)
            else:
                self._reconcile_found(user_id, order_id, payload)
            return self.get_order(user_id, order_id)
        finally:
            close = getattr(exchange, "close", None)
            if callable(close):
                close()

    def get_order(self, user_id: int, order_id: str) -> dict[str, Any]:
        with connect() as database:
            row = database.execute(
                "SELECT * FROM broker_orders WHERE id=? AND user_id=?", (order_id, user_id)
            ).fetchone()
            if row is None:
                raise KeyError(order_id)
            attempts = database.execute(
                "SELECT * FROM broker_order_attempts WHERE order_id=? ORDER BY attempt_no",
                (order_id,),
            ).fetchall()
        result = {
            key: row[key]
            for key in (
                "id",
                "exchange",
                "environment",
                "symbol",
                "side",
                "order_type",
                "quantity",
                "limit_price",
                "time_in_force",
                "client_order_id",
                "exchange_order_id",
                "status",
                "filled",
                "remaining",
                "average_price",
                "last_error",
                "created_at",
                "updated_at",
            )
        }
        result["reduce_only"] = bool(row["reduce_only"])
        result["attempts"] = [
            {
                key: item[key]
                for key in (
                    "attempt_no",
                    "status",
                    "exchange_order_id",
                    "error_class",
                    "error_message",
                    "created_at",
                    "updated_at",
                )
            }
            for item in attempts
        ]
        return result

    def list_orders(self, user_id: int) -> list[dict[str, Any]]:
        with connect() as database:
            ids = [
                row["id"]
                for row in database.execute(
                    "SELECT id FROM broker_orders WHERE user_id=? ORDER BY created_at DESC",
                    (user_id,),
                )
            ]
        return [self.get_order(user_id, order_id) for order_id in ids]

    def _create_exchange(
        self, exchange_id: str, credentials: dict[str, str], environment: str
    ) -> Any:
        if self._exchange_factory is not None:
            return self._exchange_factory(exchange_id, credentials, environment)
        return CcxtAccountConnector(exchange_id, credentials, environment)._create_exchange()

    @staticmethod
    def _normalize_request(
        exchange: Any, markets: dict[str, Any], request: BrokerOrderRequest
    ) -> BrokerOrderRequest:
        if not exchange.has.get("createOrder"):
            raise ValueError("selected sandbox does not support createOrder")
        market = markets.get(request.symbol)
        if not market:
            raise ValueError(f"symbol is not available in selected sandbox: {request.symbol}")
        if market.get("active") is False:
            raise ValueError(f"symbol is inactive in selected sandbox: {request.symbol}")
        amount = float(exchange.amount_to_precision(request.symbol, request.quantity))
        if amount <= 0:
            raise ValueError("order quantity rounds to zero")
        price = (
            float(exchange.price_to_precision(request.symbol, request.limit_price))
            if request.limit_price is not None
            else None
        )
        SandboxBroker._check_limits(market, amount, price)
        if request.reduce_only and not market.get("contract"):
            raise ValueError("reduce-only is only supported for contract markets")
        feature_value = getattr(exchange, "feature_value", None)
        if request.time_in_force and not callable(feature_value):
            raise ValueError("selected sandbox does not declare timeInForce support")
        if request.time_in_force:
            supported = feature_value(request.symbol, "createOrder", "timeInForce")
            if not isinstance(supported, dict) or not supported.get(request.time_in_force):
                raise ValueError(
                    f"selected sandbox does not support timeInForce {request.time_in_force}"
                )
        if request.reduce_only:
            if not callable(feature_value) or feature_value(
                request.symbol, "createOrder", "reduceOnly"
            ) is not True:
                raise ValueError("selected sandbox does not declare reduceOnly support")
        return BrokerOrderRequest(
            request.exchange,
            request.environment,
            request.symbol,
            request.side,
            amount,
            request.order_type,
            price,
            request.time_in_force,
            request.reduce_only,
        )

    @staticmethod
    def _check_limits(market: dict[str, Any], amount: float, price: float | None) -> None:
        limits = market.get("limits") or {}
        for label, value, bucket in (
            ("amount", amount, limits.get("amount") or {}),
            ("price", price, limits.get("price") or {}),
        ):
            if value is None:
                continue
            if bucket.get("min") is not None and value < bucket["min"]:
                raise ValueError(f"order {label} is below exchange minimum")
            if bucket.get("max") is not None and value > bucket["max"]:
                raise ValueError(f"order {label} is above exchange maximum")
        cost = amount * price if price is not None else None
        cost_limits = limits.get("cost") or {}
        if cost is not None and cost_limits.get("min") is not None and cost < cost_limits["min"]:
            raise ValueError("order cost is below exchange minimum")
        if cost is not None and cost_limits.get("max") is not None and cost > cost_limits["max"]:
            raise ValueError("order cost is above exchange maximum")

    @staticmethod
    def _client_order_id(user_id: int, exchange: str, idempotency_key: str) -> str:
        digest = uuid5(
            NAMESPACE_URL, f"quantcanvas:{user_id}:{exchange}:{idempotency_key}"
        ).hex
        return f"t-qc-{digest[:23]}" if exchange == "gate" else f"qc-{digest[:24]}"

    @staticmethod
    def _order_params(
        exchange: str, request: BrokerOrderRequest, client_order_id: str
    ) -> dict[str, Any]:
        key = {"binance": "newClientOrderId", "okx": "clOrdId", "gate": "text"}.get(
            exchange, "clientOrderId"
        )
        params: dict[str, Any] = {key: client_order_id}
        if request.time_in_force:
            params["timeInForce"] = request.time_in_force
        if request.reduce_only:
            params["reduceOnly"] = True
        return params

    @staticmethod
    def _prepare(
        user_id: int,
        order_id: str,
        request: BrokerOrderRequest,
        client_order_id: str,
        request_fingerprint: str,
    ) -> None:
        timestamp = _now()
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            database.execute(
                """INSERT INTO broker_orders
                (id,user_id,exchange,environment,symbol,side,order_type,quantity,limit_price,
                 time_in_force,reduce_only,client_order_id,request_fingerprint,status,remaining,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    order_id,
                    user_id,
                    request.exchange,
                    request.environment,
                    request.symbol,
                    request.side.value,
                    request.order_type.value,
                    request.quantity,
                    request.limit_price,
                    request.time_in_force,
                    int(request.reduce_only),
                    client_order_id,
                    request_fingerprint,
                    BrokerOrderStatus.PREPARED.value,
                    request.quantity,
                    timestamp,
                    timestamp,
                ),
            )
            database.execute(
                """INSERT INTO broker_order_attempts
                (order_id,attempt_no,status,created_at,updated_at) VALUES(?,1,'prepared',?,?)""",
                (order_id, timestamp, timestamp),
            )

    @staticmethod
    def _acknowledge(user_id: int, order_id: str, payload: dict[str, Any]) -> None:
        exchange_order_id = str(payload.get("id") or "")
        if not exchange_order_id:
            raise ValueError("exchange acknowledgement did not include an order id")
        status = SandboxBroker._normalize_status(payload)
        timestamp = _now()
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            row = database.execute(
                "SELECT quantity FROM broker_orders WHERE id=? AND user_id=?",
                (order_id, user_id),
            ).fetchone()
            if row is None:
                raise RuntimeError("broker order disappeared before acknowledgement")
            filled, remaining = SandboxBroker._execution_values(payload, row["quantity"])
            cursor = database.execute(
                """UPDATE broker_orders SET exchange_order_id=?,status=?,filled=?,remaining=?,
                average_price=?,last_error=NULL,updated_at=? WHERE id=? AND user_id=?
                AND status IN ('prepared','uncertain')""",
                (
                    exchange_order_id,
                    status,
                    filled,
                    remaining,
                    payload.get("average"),
                    timestamp,
                    order_id,
                    user_id,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("broker order state changed before acknowledgement")
            database.execute(
                """UPDATE broker_order_attempts SET status='acknowledged',exchange_order_id=?,
                updated_at=? WHERE order_id=? AND attempt_no=1""",
                (exchange_order_id, timestamp, order_id),
            )

    @staticmethod
    def _mark_uncertain(user_id: int, order_id: str) -> None:
        message = "submission result is uncertain; reconciliation required"
        timestamp = _now()
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            database.execute(
                """UPDATE broker_orders SET status='uncertain',last_error=?,updated_at=?
                WHERE id=? AND user_id=? AND status='prepared'""",
                (message, timestamp, order_id, user_id),
            )
            database.execute(
                """UPDATE broker_order_attempts SET status='uncertain',error_class='transport',
                error_message=?,updated_at=? WHERE order_id=? AND attempt_no=1""",
                (message, timestamp, order_id),
            )

    @staticmethod
    def _mark_rejected(user_id: int, order_id: str, error: ccxt.BaseError) -> None:
        message = SandboxBroker._safe_submit_error(error)
        timestamp = _now()
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            database.execute(
                """UPDATE broker_orders SET status='rejected',last_error=?,updated_at=?
                WHERE id=? AND user_id=? AND status='prepared'""",
                (message, timestamp, order_id, user_id),
            )
            database.execute(
                """UPDATE broker_order_attempts SET status='rejected',error_class=?,
                error_message=?,updated_at=? WHERE order_id=? AND attempt_no=1""",
                (type(error).__name__, message, timestamp, order_id),
            )

    @staticmethod
    def _find_exchange_order(exchange: Any, order: dict[str, Any]) -> dict[str, Any] | None:
        client_key = {
            "binance": "newClientOrderId",
            "okx": "clOrdId",
            "gate": "text",
        }.get(order["exchange"], "clientOrderId")
        if exchange.has.get("fetchOrder"):
            try:
                payload = exchange.fetch_order(
                    order["exchange_order_id"] or order["client_order_id"],
                    order["symbol"],
                    {
                        client_key: order["client_order_id"],
                        "clientOrderId": order["client_order_id"],
                    },
                )
                if payload:
                    return payload
            except (
                ccxt.ArgumentsRequired,
                ccxt.InvalidOrder,
                ccxt.OrderNotFound,
                ccxt.NotSupported,
            ):
                pass
        loaders = []
        if exchange.has.get("fetchOrders"):
            loaders.append(exchange.fetch_orders)
        else:
            if exchange.has.get("fetchOpenOrders"):
                loaders.append(exchange.fetch_open_orders)
            if exchange.has.get("fetchClosedOrders"):
                loaders.append(exchange.fetch_closed_orders)
        if not loaders:
            raise ValueError("selected sandbox cannot reconcile orders by client order id")
        for loader in loaders:
            for payload in loader(order["symbol"]):
                client_id = SandboxBroker._payload_client_order_id(payload)
                if client_id == order["client_order_id"]:
                    return payload
        return None

    @staticmethod
    def _reconcile_found(user_id: int, order_id: str, payload: dict[str, Any]) -> None:
        exchange_order_id = str(payload.get("id") or "")
        if not exchange_order_id:
            raise ValueError("reconciled order did not include an exchange order id")
        timestamp = _now()
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            row = database.execute(
                "SELECT quantity FROM broker_orders WHERE id=? AND user_id=?",
                (order_id, user_id),
            ).fetchone()
            if row is None:
                raise RuntimeError("broker order disappeared during reconciliation")
            filled, remaining = SandboxBroker._execution_values(payload, row["quantity"])
            cursor = database.execute(
                """UPDATE broker_orders SET exchange_order_id=?,status=?,filled=?,remaining=?,
                average_price=?,last_error=NULL,updated_at=?
                WHERE id=? AND user_id=? AND status='uncertain'""",
                (
                    exchange_order_id,
                    SandboxBroker._normalize_status(payload),
                    filled,
                    remaining,
                    payload.get("average"),
                    timestamp,
                    order_id,
                    user_id,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("broker order state changed during reconciliation")
            database.execute(
                """UPDATE broker_order_attempts SET status='acknowledged',exchange_order_id=?,
                error_class=NULL,error_message=NULL,updated_at=?
                WHERE order_id=? AND attempt_no=1""",
                (exchange_order_id, timestamp, order_id),
            )

    @staticmethod
    def _reconciliation_not_found(user_id: int, order_id: str) -> None:
        message = "order not found during reconciliation; do not resubmit"
        with connect() as database:
            database.execute(
                """UPDATE broker_orders SET last_error=?,updated_at=?
                WHERE id=? AND user_id=? AND status='uncertain'""",
                (message, _now(), order_id, user_id),
            )

    @staticmethod
    def _reconciliation_unavailable(user_id: int, order_id: str) -> None:
        message = "reconciliation is temporarily unavailable; order remains uncertain"
        with connect() as database:
            database.execute(
                """UPDATE broker_orders SET last_error=?,updated_at=?
                WHERE id=? AND user_id=? AND status='uncertain'""",
                (message, _now(), order_id, user_id),
            )

    @staticmethod
    def _payload_client_order_id(payload: dict[str, Any]) -> str | None:
        info = payload.get("info") or {}
        for key in ("clientOrderId", "newClientOrderId", "clOrdId", "text"):
            value = payload.get(key) or info.get(key)
            if value:
                return str(value)
        return None

    @staticmethod
    def _execution_values(
        payload: dict[str, Any], requested_quantity: float
    ) -> tuple[float, float]:
        status = SandboxBroker._normalize_status(payload)
        filled_value = payload.get("filled")
        remaining_value = payload.get("remaining")
        filled = (
            requested_quantity
            if status == BrokerOrderStatus.FILLED.value and filled_value is None
            else float(filled_value or 0)
        )
        remaining = (
            max(requested_quantity - filled, 0)
            if remaining_value is None
            else float(remaining_value)
        )
        if status == BrokerOrderStatus.FILLED.value:
            remaining = 0.0
        if filled < 0 or remaining < 0 or filled > requested_quantity:
            raise ValueError("exchange returned inconsistent execution quantities")
        return filled, remaining

    @staticmethod
    def _safe_submit_error(error: ccxt.BaseError) -> str:
        if isinstance(error, (ccxt.AuthenticationError, ccxt.PermissionDenied)):
            return "sandbox rejected credentials or trading permission"
        if isinstance(error, ccxt.InsufficientFunds):
            return "sandbox account has insufficient funds"
        if isinstance(error, ccxt.InvalidOrder):
            return "sandbox rejected the normalized order"
        if isinstance(error, (ccxt.RateLimitExceeded, ccxt.DDoSProtection)):
            return "sandbox rate limit reached"
        if isinstance(error, ccxt.NotSupported):
            return "sandbox does not support this order request"
        return f"sandbox order rejected ({type(error).__name__})"

    @staticmethod
    def _normalize_status(payload: dict[str, Any]) -> str:
        status = str(payload.get("status") or "open").lower()
        if status in {"closed", "filled"}:
            return BrokerOrderStatus.FILLED.value
        if status in {"canceled", "cancelled", "expired"}:
            return BrokerOrderStatus.CANCELLED.value
        filled = float(payload.get("filled") or 0)
        return (
            BrokerOrderStatus.PARTIALLY_FILLED.value
            if filled > 0
            else BrokerOrderStatus.OPEN.value
        )

    @staticmethod
    def _find_order(user_id: int, order_id: str) -> Any:
        with connect() as database:
            return database.execute(
                "SELECT * FROM broker_orders WHERE id=? AND user_id=?", (order_id, user_id)
            ).fetchone()

    @staticmethod
    def _ensure_same_request(row: Any, request: BrokerOrderRequest) -> None:
        if SandboxBroker._request_fingerprint(request) != row["request_fingerprint"]:
            raise ValueError("idempotency key was already used for a different order")

    @staticmethod
    def _request_fingerprint(request: BrokerOrderRequest) -> str:
        payload = {
            "exchange": request.exchange,
            "environment": request.environment,
            "symbol": request.symbol,
            "side": request.side.value,
            "order_type": request.order_type.value,
            "quantity": request.quantity,
            "limit_price": request.limit_price,
            "time_in_force": request.time_in_force,
            "reduce_only": request.reduce_only,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return sha256(encoded.encode()).hexdigest()
