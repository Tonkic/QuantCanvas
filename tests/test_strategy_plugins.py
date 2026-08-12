from __future__ import annotations

from types import SimpleNamespace

import pytest

from quantcanvas.strategy import (
    StrategyDescriptor,
    StrategyRegistry,
    discover_plugins,
)
from quantcanvas.strategy.sma_cross import SmaCrossStrategy


def descriptor(strategy_id: str) -> StrategyDescriptor:
    return StrategyDescriptor(
        strategy_id,
        strategy_id,
        "test plugin",
        "1.0.0",
        (),
        "pytest plugin",
    )


class FakeEntryPoints(list):
    def select(self, *, group: str) -> FakeEntryPoints:
        assert group == "quantcanvas.strategies"
        return self


def test_entry_point_strategy_is_discovered(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    factory = lambda _config: SmaCrossStrategy()  # noqa: E731
    entry = SimpleNamespace(
        name="momentum-pack",
        load=lambda: lambda: [(descriptor("plugin-momentum"), factory)],
    )
    monkeypatch.setattr(
        "quantcanvas.strategy.discovery.metadata.entry_points",
        lambda: FakeEntryPoints([entry]),
    )
    registry = StrategyRegistry()
    diagnostics = discover_plugins(registry, plugin_dir=tmp_path)
    assert diagnostics == ()
    assert registry.descriptor("plugin-momentum").source == "pytest plugin"


def test_bad_plugin_is_isolated_and_does_not_register_partial_pack(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    factory = lambda _config: SmaCrossStrategy()  # noqa: E731
    good = SimpleNamespace(
        name="a-good",
        load=lambda: lambda: [(descriptor("good-plugin"), factory)],
    )
    bad = SimpleNamespace(
        name="b-bad",
        load=lambda: lambda: [
            (descriptor("partial-plugin"), factory),
            (descriptor("INVALID_ID"), factory),
        ],
    )
    monkeypatch.setattr(
        "quantcanvas.strategy.discovery.metadata.entry_points",
        lambda: FakeEntryPoints([bad, good]),
    )
    registry = StrategyRegistry()
    diagnostics = discover_plugins(registry, plugin_dir=tmp_path)
    assert registry.descriptor("good-plugin")
    with pytest.raises(KeyError):
        registry.descriptor("partial-plugin")
    assert diagnostics[0].source == "entry-point:b-bad"
    assert diagnostics[0].error_type == "ValueError"


def test_local_strategy_plugin_directory(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(
        "quantcanvas.strategy.discovery.metadata.entry_points",
        lambda: FakeEntryPoints(),
    )
    plugin_file = tmp_path / "local_demo.py"
    plugin_file.write_text(
        """from quantcanvas.strategy import StrategyDescriptor
from quantcanvas.strategy.sma_cross import SmaCrossStrategy

def strategies():
    descriptor = StrategyDescriptor(
        'local-demo', 'Local demo', 'test', '1.0.0', (), 'local file'
    )
    return [(descriptor, lambda config: SmaCrossStrategy())]
""",
        encoding="utf-8",
    )
    registry = StrategyRegistry()
    assert discover_plugins(registry, plugin_dir=tmp_path) == ()
    assert registry.descriptor("local-demo").name == "Local demo"


def test_registry_catalogue_is_sorted_and_descriptor_is_validated() -> None:
    registry = StrategyRegistry()
    factory = lambda _config: SmaCrossStrategy()  # noqa: E731
    registry.register(descriptor("z-strategy"), factory)
    registry.register(descriptor("a-strategy"), factory)
    assert [item["id"] for item in registry.catalogue()] == ["a-strategy", "z-strategy"]
    with pytest.raises(ValueError, match="lowercase"):
        registry.register(descriptor("Bad"), factory)
