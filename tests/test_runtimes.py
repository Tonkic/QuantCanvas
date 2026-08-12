from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from quantcanvas.runtime.manager import RuntimeManager


def test_unconfigured_runtimes_report_truthfully(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUANTCANVAS_HUMMINGBOT_COMMAND", raising=False)
    monkeypatch.delenv("QUANTCANVAS_VNPY_COMMAND", raising=False)
    manager = RuntimeManager()
    states = {item["id"]: item for item in manager.list()}
    assert states["hummingbot"]["status"] in {"unavailable", "stopped"}
    assert states["vnpy"]["status"] in {"unavailable", "stopped"}
    assert all(item["status"] != "running" for item in states.values())


def test_configured_runtime_captures_logs_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "runtime_fixture.py"
    script.write_text(
        "import time\nprint('runtime ready', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("QUANTCANVAS_HUMMINGBOT_COMMAND", f'"{sys.executable}" "{script}"')
    manager = RuntimeManager()
    try:
        state = manager.start("hummingbot")
        assert state["status"] == "running"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any(
            "runtime ready" in line for line in manager.logs("hummingbot")
        ):
            time.sleep(0.02)
        assert any("runtime ready" in line for line in manager.logs("hummingbot"))
    finally:
        assert manager.stop("hummingbot")["status"] == "stopped"


def test_unknown_runtime_is_rejected() -> None:
    with pytest.raises(KeyError):
        RuntimeManager().start("missing")


def test_runtime_healthcheck_is_explicit_cached_and_output_is_not_exposed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("print('private probe payload')\n", encoding="utf-8")
    monkeypatch.setenv(
        "QUANTCANVAS_HUMMINGBOT_HEALTHCHECK_COMMAND",
        f'"{sys.executable}" "{probe}"',
    )
    manager = RuntimeManager()
    state = manager.probe("hummingbot")
    assert state["health"] == "healthy"
    assert state["last_probe_at"]
    assert "private probe payload" not in str(state)
    assert "private probe payload" not in str(manager.logs("hummingbot"))


def test_runtime_healthcheck_failure_and_missing_configuration_are_truthful(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("raise SystemExit(2)\n", encoding="utf-8")
    monkeypatch.setenv(
        "QUANTCANVAS_VNPY_HEALTHCHECK_COMMAND", f'"{sys.executable}" "{probe}"'
    )
    manager = RuntimeManager()
    assert manager.probe("vnpy")["health"] == "unhealthy"
    with pytest.raises(RuntimeError, match="not configured"):
        manager.probe("hummingbot")
