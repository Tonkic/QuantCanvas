from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isnan

import numpy as np
import talib

from .base import IndicatorMetadata, IndicatorResult


@dataclass(frozen=True, slots=True)
class TalibIndicator:
    function: str
    parameters: dict[str, int | float]

    @property
    def metadata(self) -> IndicatorMetadata:
        name = self.function.upper()
        return IndicatorMetadata(f"talib.{name.lower()}", f"TA-Lib {name}", ("close",), ("value",))

    def compute(self, values: Sequence[float]) -> IndicatorResult:
        function = getattr(talib, self.function.upper(), None)
        if function is None:
            raise ValueError(f"unknown TA-Lib indicator: {self.function}")
        result = function(np.asarray(values, dtype=np.float64), **self.parameters)
        if isinstance(result, tuple):
            raise ValueError("multi-output TA-Lib indicators require a dedicated adapter")
        return IndicatorResult(
            tuple(None if isnan(float(value)) else float(value) for value in result)
        )


def talib_catalogue() -> list[str]:
    return sorted(talib.get_functions())
