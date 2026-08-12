from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol

from quantcanvas.core import Bar, CompletedBarHistory, TradeIntent


@dataclass(frozen=True, slots=True)
class StrategyContext:
    cash: float
    position_quantity: float
    history: CompletedBarHistory = CompletedBarHistory()


@dataclass(frozen=True, slots=True)
class StrategyParameter:
    name: str
    label: str
    kind: str
    default: int | float | bool | str
    minimum: int | float | None = None
    maximum: int | float | None = None
    step: int | float | None = None
    description: str = ""
    choices: tuple[str, ...] = ()

    def serialize(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in asdict(self).items()
            if value is not None and value != ()
        }


@dataclass(frozen=True, slots=True)
class StrategyDescriptor:
    id: str
    name: str
    description: str
    version: str
    parameters: tuple[StrategyParameter, ...]
    source: str
    capabilities: tuple[str, ...] = ()

    def serialize(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "parameters": [parameter.serialize() for parameter in self.parameters],
            "source": self.source,
            "capabilities": self.capabilities,
        }


@dataclass(frozen=True, slots=True)
class StrategyAnnotation:
    timestamp: int
    kind: str
    direction: str
    price: float
    price_end: float | None = None
    label: str = ""


class Strategy(Protocol):
    name: str
    descriptor: StrategyDescriptor

    def on_start(self) -> None: ...

    def on_bar(self, bar: Bar, context: StrategyContext) -> list[TradeIntent]: ...

    def on_stop(self) -> None: ...

    def annotations(self) -> tuple[StrategyAnnotation, ...]: ...
