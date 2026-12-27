from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = PROJECT_ROOT / "apps" / "web"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quantcanvas-dev",
        description="Start the QuantCanvas API and web workspace together.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="listen address for both services")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=5173)
    parser.add_argument("--remote", action="store_true", help="start Rust and open /remote")
    parser.add_argument("--native-port", type=int, default=8010)
    parser.add_argument("--no-browser", action="store_true", help="do not open a local browser")
    parser.add_argument("--no-reload", action="store_true", help="disable backend auto-reload")
    parser.add_argument(
        "--skip-install",
        action="store_true",
        help="fail instead of running npm install when node_modules is absent",
    )
    return parser


def ensure_frontend_dependencies(skip_install: bool) -> None:
    if not WEB_ROOT.is_dir():
        raise RuntimeError(f"web workspace not found: {WEB_ROOT}")
    vite_entry = WEB_ROOT / "node_modules" / "vite" / "bin" / "vite.js"
    if vite_entry.exists():
        return
    if skip_install:
        raise RuntimeError("frontend dependencies are missing; run npm install in apps/web")
    npm = shutil.which("npm")
    if npm is None:
        raise RuntimeError("npm was not found; install Node.js ^20.19.0 or >=22.12.0")
    print("[QuantCanvas] Installing frontend dependencies…", flush=True)
    subprocess.run([npm, "install"], cwd=WEB_ROOT, check=True)


def process_options() -> dict[str, object]:
    if os.name == "nt":
        # Keep children in the launcher's console group. One user Ctrl+C then
        # reaches Vite, Uvicorn and this supervisor as CTRL_C_EVENT exactly once.
        # Giving every child a new group would require a second CTRL_BREAK_EVENT
        # during cleanup, which can race Uvicorn's Python 3.12 signal finalizer.
        return {}
    return {"start_new_session": True}


def start_services(args: argparse.Namespace) -> list[subprocess.Popen[bytes]]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node was not found; install Node.js ^20.19.0 or >=22.12.0")

    backend = [
        sys.executable,
        "-m",
        "uvicorn",
        "quantcanvas.api.app:app",
        "--host",
        args.host,
        "--port",
        str(args.api_port),
    ]
    if not args.no_reload:
        backend.append("--reload")

    frontend = [
        node,
        str(WEB_ROOT / "node_modules" / "vite" / "bin" / "vite.js"),
        "--host",
        args.host,
        "--port",
        str(args.web_port),
        "--strictPort",
    ]
    environment = os.environ.copy()
    environment["QUANTCANVAS_API_TARGET"] = f"http://127.0.0.1:{args.api_port}"
    options = process_options()
    public = environment.copy()
    public.pop("QUANTCANVAS_MASTER_KEY", None)
    native = None
    if args.remote:
        if not 1 <= args.native_port <= 65535 or args.native_port in (args.api_port, args.web_port):
            raise RuntimeError("choose a separate --native-port between 1 and 65535")
        binary = "quantcanvas-server.exe" if os.name == "nt" else "quantcanvas-server"
        native = Path(os.environ.get("QUANTCANVAS_SERVER_BIN") or PROJECT_ROOT / "runtime" / binary)
        if not native.is_file():
            raise RuntimeError("download the GitHub native build or set QUANTCANVAS_SERVER_BIN")
        public["QUANTCANVAS_NATIVE_PORT"] = str(args.native_port)
        public["QUANTCANVAS_NATIVE_TARGET"] = f"http://127.0.0.1:{args.native_port}"
    processes = []
    try:
        processes.append(subprocess.Popen(backend, cwd=PROJECT_ROOT, env=environment, **options))
        if native:
            processes.append(
                subprocess.Popen([str(native)], cwd=PROJECT_ROOT, env=public, **options)
            )
        processes.append(subprocess.Popen(frontend, cwd=WEB_ROOT, env=public, **options))
    except BaseException:
        for process in reversed(processes):
            stop_process(process)
        raise
    return processes


def wait_for_port(host: str, port: int, processes: list[subprocess.Popen[bytes]]) -> None:
    connect_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        for process in processes:
            if process.poll() is not None:
                raise RuntimeError(f"a service stopped during startup (exit {process.returncode})")
        try:
            with socket.create_connection((connect_host, port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.15)
    raise RuntimeError(f"service did not become ready on {connect_host}:{port}")


def stop_process(process: subprocess.Popen[bytes], interrupted: bool = False) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt" and interrupted:
            # The console has already delivered CTRL_C_EVENT to every child.
            # Do not send a second event while Uvicorn is finalizing.
            process.wait(timeout=5)
            return
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=2)


def main(arguments: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(arguments)
    processes: list[subprocess.Popen[bytes]] = []
    interrupted = False
    try:
        ensure_frontend_dependencies(args.skip_install)
        processes = start_services(args)
        wait_for_port(args.host, args.api_port, processes)
        wait_for_port(args.host, args.web_port, processes)
        if args.remote:
            wait_for_port("127.0.0.1", args.native_port, processes)
        browser_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
        url = f"http://{browser_host}:{args.web_port}"
        if args.remote:
            url += "/remote"
        print(f"\n[QuantCanvas] Ready: {url}", flush=True)
        print("[QuantCanvas] Press Ctrl+C to stop all services.\n", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        failed = next(process for process in processes if process.poll() is not None)
        raise RuntimeError(f"a service stopped unexpectedly (exit {failed.returncode})")
    except KeyboardInterrupt:
        interrupted = True
        print("\n[QuantCanvas] Stopping…", flush=True)
    except (RuntimeError, subprocess.CalledProcessError) as error:
        print(f"[QuantCanvas] {error}", file=sys.stderr, flush=True)
        raise SystemExit(1) from error
    finally:
        for process in reversed(processes):
            stop_process(process, interrupted=interrupted)


if __name__ == "__main__":
    main()
