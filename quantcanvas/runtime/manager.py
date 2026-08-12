from __future__ import annotations

import importlib.util
import os
import shlex
import shutil
import signal
import subprocess
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RuntimeDefinition:
    id: str
    name: str
    purpose: str
    command_environment: str
    healthcheck_environment: str
    modules: tuple[str, ...]
    executables: tuple[str, ...]


@dataclass(slots=True)
class RuntimeState:
    process: subprocess.Popen[str] | None = None
    command: list[str] | None = None
    started_at: str | None = None
    last_error: str | None = None
    stop_requested: bool = False
    health: str = "unknown"
    last_probe_at: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=500))


DEFINITIONS = (
    RuntimeDefinition(
        "hummingbot",
        "Hummingbot",
        "Long-running crypto bot execution and connector lifecycle",
        "QUANTCANVAS_HUMMINGBOT_COMMAND",
        "QUANTCANVAS_HUMMINGBOT_HEALTHCHECK_COMMAND",
        ("hummingbot",),
        ("hummingbot",),
    ),
    RuntimeDefinition(
        "vnpy",
        "vn.py",
        "Stocks and futures gateway/event-engine runtime",
        "QUANTCANVAS_VNPY_COMMAND",
        "QUANTCANVAS_VNPY_HEALTHCHECK_COMMAND",
        ("vnpy",),
        ("vnpy",),
    ),
)


class RuntimeManager:
    def __init__(self, definitions: tuple[RuntimeDefinition, ...] = DEFINITIONS) -> None:
        self._definitions = {definition.id: definition for definition in definitions}
        self._states = {runtime_id: RuntimeState() for runtime_id in self._definitions}
        self._lock = threading.RLock()

    def list(self) -> list[dict[str, object]]:
        return [self.describe(runtime_id) for runtime_id in self._definitions]

    def describe(self, runtime_id: str) -> dict[str, object]:
        definition = self._definition(runtime_id)
        with self._lock:
            state = self._states[runtime_id]
            command = self._discover_command(definition)
            process = state.process
            return_code = process.poll() if process else None
            if process and return_code is None:
                status = "running"
            elif process and return_code is not None:
                status = "stopped" if state.stop_requested or not return_code else "failed"
                if return_code and not state.last_error and not state.stop_requested:
                    state.last_error = f"process exited with code {return_code}"
            elif command:
                status = "stopped"
            else:
                status = "unavailable"
            return {
                "id": definition.id,
                "name": definition.name,
                "purpose": definition.purpose,
                "status": status,
                "available": command is not None,
                "configured": bool(os.getenv(definition.command_environment)),
                "command_source": (
                    definition.command_environment
                    if os.getenv(definition.command_environment)
                    else "auto-discovery"
                    if command
                    else None
                ),
                "pid": process.pid if process and return_code is None else None,
                "started_at": state.started_at,
                "last_error": state.last_error,
                "health": state.health,
                "healthcheck_configured": bool(
                    os.getenv(definition.healthcheck_environment)
                ),
                "last_probe_at": state.last_probe_at,
            }

    def start(self, runtime_id: str) -> dict[str, object]:
        definition = self._definition(runtime_id)
        with self._lock:
            state = self._states[runtime_id]
            if state.process and state.process.poll() is None:
                return self.describe(runtime_id)
            command = self._discover_command(definition)
            if not command:
                raise RuntimeError(
                    f"{definition.name} is unavailable; set {definition.command_environment}"
                )
            options: dict[str, object] = {
                "cwd": Path.cwd(),
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
            }
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            try:
                state.process = subprocess.Popen(command, **options)  # type: ignore[arg-type]
            except OSError as error:
                state.last_error = str(error)
                raise RuntimeError(f"could not start {definition.name}: {error}") from error
            state.command = command
            state.started_at = datetime.now(UTC).isoformat()
            state.last_error = None
            state.stop_requested = False
            state.health = "unknown"
            state.last_probe_at = None
            state.logs.clear()
            state.logs.append(f"[{state.started_at}] {definition.name} started")
            threading.Thread(
                target=self._capture_output,
                args=(runtime_id, state.process),
                daemon=True,
                name=f"quantcanvas-{runtime_id}-logs",
            ).start()
            return self.describe(runtime_id)

    def probe(self, runtime_id: str, timeout: float = 5.0) -> dict[str, object]:
        definition = self._definition(runtime_id)
        configured = os.getenv(definition.healthcheck_environment)
        if not configured:
            raise RuntimeError(
                f"{definition.name} health check is not configured; "
                f"set {definition.healthcheck_environment}"
            )
        command = split_command(configured)
        if not command:
            raise RuntimeError(f"{definition.name} health check command is empty")
        try:
            result = subprocess.run(
                command,
                cwd=Path.cwd(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
            health = "healthy" if result.returncode == 0 else "unhealthy"
        except subprocess.TimeoutExpired:
            health = "unhealthy"
        except OSError:
            health = "unhealthy"
        with self._lock:
            state = self._states[runtime_id]
            state.health = health
            state.last_probe_at = datetime.now(UTC).isoformat()
            state.logs.append(f"[{state.last_probe_at}] health check: {health}")
        return self.describe(runtime_id)

    def stop(self, runtime_id: str) -> dict[str, object]:
        self._definition(runtime_id)
        with self._lock:
            process = self._states[runtime_id].process
            if not process or process.poll() is not None:
                return self.describe(runtime_id)
            self._states[runtime_id].stop_requested = True
            try:
                if os.name == "nt":
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait(timeout=3)
            self._states[runtime_id].logs.append(
                f"[{datetime.now(UTC).isoformat()}] stopped by QuantCanvas"
            )
            self._states[runtime_id].health = "unknown"
            return self.describe(runtime_id)

    def stop_all(self) -> None:
        for runtime_id in self._definitions:
            self.stop(runtime_id)

    def logs(self, runtime_id: str, limit: int = 200) -> list[str]:
        self._definition(runtime_id)
        with self._lock:
            return list(self._states[runtime_id].logs)[-limit:]

    def _definition(self, runtime_id: str) -> RuntimeDefinition:
        try:
            return self._definitions[runtime_id]
        except KeyError as error:
            raise KeyError(f"unknown runtime: {runtime_id}") from error

    @staticmethod
    def _discover_command(definition: RuntimeDefinition) -> list[str] | None:
        configured = os.getenv(definition.command_environment)
        if configured:
            return split_command(configured)
        for executable in definition.executables:
            path = shutil.which(executable)
            if path:
                return [path]
        # An import proves installation, but not the presence of a safe launch entrypoint.
        if any(importlib.util.find_spec(module) for module in definition.modules):
            return None
        return None

    def _capture_output(self, runtime_id: str, process: subprocess.Popen[str]) -> None:
        if process.stdout:
            for line in process.stdout:
                with self._lock:
                    self._states[runtime_id].logs.append(line.rstrip())
        return_code = process.wait()
        with self._lock:
            state = self._states[runtime_id]
            state.logs.append(
                f"[{datetime.now(UTC).isoformat()}] process exited with code {return_code}"
            )
            if return_code and not state.stop_requested:
                state.last_error = f"process exited with code {return_code}"


def split_command(command: str) -> list[str]:
    if os.name != "nt":
        return shlex.split(command)
    # shlex's non-POSIX mode retains surrounding quotes; posix mode correctly
    # handles the quoted paths used by our environment-variable interface.
    return shlex.split(command, posix=True)


@lru_cache
def get_runtime_manager() -> RuntimeManager:
    return RuntimeManager()
