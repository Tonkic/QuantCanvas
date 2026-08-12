from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from quantcanvas.broker import SandboxBroker
from quantcanvas.core import BrokerOrderRequest, OrderSide, OrderType

from .auth_routes import require_csrf, require_user

router = APIRouter(prefix="/api/broker", tags=["sandbox-broker"])


class SubmitSandboxOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")
    exchange: str = Field(min_length=1, max_length=64)
    environment: str = Field(min_length=1, max_length=32)
    symbol: str = Field(min_length=3, max_length=64)
    side: Literal["buy", "sell"]
    quantity: float = Field(gt=0, allow_inf_nan=False)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(None, gt=0, allow_inf_nan=False)
    time_in_force: Literal["GTC", "IOC", "FOK"] | None = None
    reduce_only: bool = False
    confirmation: Literal["SANDBOX"]

    def to_domain(self) -> BrokerOrderRequest:
        return BrokerOrderRequest(
            self.exchange,
            self.environment,
            self.symbol,
            OrderSide(self.side),
            self.quantity,
            OrderType(self.order_type),
            self.limit_price,
            self.time_in_force,
            self.reduce_only,
        )


@lru_cache
def broker() -> SandboxBroker:
    return SandboxBroker()


@router.get("/orders")
def list_broker_orders(user: Annotated[dict, Depends(require_user)]) -> list[dict]:
    return broker().list_orders(user["id"])


@router.get("/orders/{order_id}")
def get_broker_order(
    order_id: str, user: Annotated[dict, Depends(require_user)]
) -> dict:
    try:
        return broker().get_order(user["id"], order_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="sandbox order not found") from error


@router.post("/orders", status_code=201, dependencies=[Depends(require_csrf)])
def submit_broker_order(
    payload: SubmitSandboxOrder, user: Annotated[dict, Depends(require_user)]
) -> dict:
    try:
        return broker().submit(
            user["id"], payload.to_domain(), idempotency_key=payload.idempotency_key
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail="sandbox credentials not found") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/orders/{order_id}/reconcile", dependencies=[Depends(require_csrf)])
def reconcile_broker_order(
    order_id: str, user: Annotated[dict, Depends(require_user)]
) -> dict:
    try:
        return broker().reconcile(user["id"], order_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="sandbox order not found") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
