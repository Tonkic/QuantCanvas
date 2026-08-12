from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from math import isfinite
from typing import Any

from .base import Strategy, StrategyDescriptor

StrategyFactory = Callable[[Mapping[str, Any]], Strategy]
STRATEGY_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


class StrategyRegistry:
    """One deep seam for strategy discovery, validation, and construction."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[StrategyDescriptor, StrategyFactory]] = {}

    def register(self, descriptor: StrategyDescriptor, factory: StrategyFactory) -> None:
        self._validate_descriptor(descriptor)
        if not callable(factory):
            raise TypeError("strategy factory must be callable")
        if descriptor.id in self._entries:
            raise ValueError(f"strategy already registered: {descriptor.id}")
        self._entries[descriptor.id] = (descriptor, factory)

    def catalogue(self) -> list[dict[str, Any]]:
        return [self._entries[key][0].serialize() for key in sorted(self._entries)]

    @staticmethod
    def _validate_descriptor(descriptor: StrategyDescriptor) -> None:
        if not isinstance(descriptor, StrategyDescriptor):
            raise TypeError("strategy descriptor must be a StrategyDescriptor")
        if not STRATEGY_ID.fullmatch(descriptor.id):
            raise ValueError("strategy id must use lowercase letters, digits and hyphens")
        identity = (descriptor.name, descriptor.version, descriptor.source)
        if any(not value.strip() for value in identity):
            raise ValueError("strategy name, version and source are required")
        names = [parameter.name for parameter in descriptor.parameters]
        if len(names) != len(set(names)):
            raise ValueError("strategy parameter names must be unique")
        supported = {"integer", "number", "boolean", "choice"}
        if any(parameter.kind not in supported for parameter in descriptor.parameters):
            raise ValueError("strategy parameter kind is unsupported")

    def descriptor(self, strategy_id: str) -> StrategyDescriptor:
        try:
            return self._entries[strategy_id][0]
        except KeyError as error:
            raise KeyError(f"unknown strategy: {strategy_id}") from error

    def create(self, strategy_id: str, configuration: Mapping[str, Any]) -> Strategy:
        descriptor, factory = self._entries.get(strategy_id, (None, None))
        if descriptor is None or factory is None:
            raise KeyError(f"unknown strategy: {strategy_id}")
        return factory(self.normalize(strategy_id, configuration))

    def normalize(self, strategy_id: str, configuration: Mapping[str, Any]) -> dict[str, Any]:
        descriptor, _ = self._entries.get(strategy_id, (None, None))
        if descriptor is None:
            raise KeyError(f"unknown strategy: {strategy_id}")
        allowed = {parameter.name for parameter in descriptor.parameters}
        unknown = set(configuration) - allowed
        if unknown:
            raise ValueError(f"unknown strategy parameters: {', '.join(sorted(unknown))}")
        normalized: dict[str, Any] = {}
        for parameter in descriptor.parameters:
            value = configuration.get(parameter.name, parameter.default)
            if parameter.kind == "integer":
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not isfinite(value)
                    or int(value) != value
                ):
                    raise ValueError(f"{parameter.name} must be an integer")
                value = int(value)
            elif parameter.kind == "number":
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{parameter.name} must be a finite number")
                value = float(value)
                if not isfinite(value):
                    raise ValueError(f"{parameter.name} must be a finite number")
            elif parameter.kind == "boolean":
                if not isinstance(value, bool):
                    raise ValueError(f"{parameter.name} must be a boolean")
            elif parameter.kind == "choice":
                if not isinstance(value, str) or value not in parameter.choices:
                    choices = ", ".join(parameter.choices)
                    raise ValueError(f"{parameter.name} must be one of: {choices}")
            else:
                raise ValueError(f"unknown parameter kind: {parameter.kind}")
            below_minimum = (
                parameter.minimum is not None
                and not isinstance(value, str)
                and value < parameter.minimum
            )
            above_maximum = (
                parameter.maximum is not None
                and not isinstance(value, str)
                and value > parameter.maximum
            )
            if below_minimum:
                raise ValueError(f"{parameter.name} must be at least {parameter.minimum}")
            if above_maximum:
                raise ValueError(f"{parameter.name} must be at most {parameter.maximum}")
            normalized[parameter.name] = value
        return normalized
