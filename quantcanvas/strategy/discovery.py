from __future__ import annotations

import importlib.metadata as metadata
import importlib.util
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from .base import StrategyDescriptor
from .registry import StrategyFactory, StrategyRegistry

logger = logging.getLogger(__name__)
ENTRY_POINT_GROUP = "quantcanvas.strategies"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PLUGIN_DIR = PROJECT_ROOT / "plugin" / "strategies"
PluginEntries = Iterable[tuple[StrategyDescriptor, StrategyFactory]]
PluginLoader = Callable[[], PluginEntries]


@dataclass(frozen=True, slots=True)
class PluginDiagnostic:
    source: str
    error_type: str


def discover_plugins(
    registry: StrategyRegistry,
    *,
    plugin_dir: Path | None = None,
    entry_points: bool = True,
) -> tuple[PluginDiagnostic, ...]:
    diagnostics: list[PluginDiagnostic] = []
    if entry_points:
        discovered = metadata.entry_points()
        selected = (
            discovered.select(group=ENTRY_POINT_GROUP)
            if hasattr(discovered, "select")
            else discovered.get(ENTRY_POINT_GROUP, ())
        )
        for entry_point in sorted(selected, key=lambda item: item.name):
            try:
                loaded = entry_point.load()
                _register_entries(registry, loaded())
            except Exception as error:
                logger.warning(
                    "strategy entry point %s failed (%s)",
                    entry_point.name,
                    type(error).__name__,
                )
                diagnostics.append(
                    PluginDiagnostic(f"entry-point:{entry_point.name}", type(error).__name__)
                )
    directory = plugin_dir or _configured_plugin_dir()
    if directory.is_dir():
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                module = _load_module(path)
                loader = module.strategies
                _register_entries(registry, loader())
            except Exception as error:
                logger.warning(
                    "local strategy plugin %s failed (%s)", path.name, type(error).__name__
                )
                diagnostics.append(
                    PluginDiagnostic(f"local:{path.name}", type(error).__name__)
                )
    return tuple(diagnostics)


def _configured_plugin_dir() -> Path:
    configured = os.getenv("QUANTCANVAS_STRATEGY_PLUGIN_DIR")
    return Path(configured).expanduser().resolve() if configured else DEFAULT_PLUGIN_DIR


def _load_module(path: Path) -> ModuleType:
    module_name = f"quantcanvas_local_strategy_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError("could not create plugin module spec")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _register_entries(registry: StrategyRegistry, entries: PluginEntries) -> None:
    pending = list(entries)
    ids = [descriptor.id for descriptor, _ in pending]
    if len(ids) != len(set(ids)):
        raise ValueError("plugin contains duplicate strategy ids")
    existing = {item["id"] for item in registry.catalogue()}
    collisions = existing.intersection(ids)
    if collisions:
        raise ValueError(f"strategy already registered: {sorted(collisions)[0]}")
    for descriptor, factory in pending:
        registry._validate_descriptor(descriptor)
        if not callable(factory):
            raise TypeError("strategy factory must be callable")
    for descriptor, factory in pending:
        registry.register(descriptor, factory)
