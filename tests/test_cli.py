from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock

import pytest

from quantcanvas import cli
from quantcanvas.cli import build_parser


def parse(*arguments: str) -> Namespace:
    return build_parser().parse_args(arguments)


def test_launcher_defaults_to_local_browser() -> None:
    arguments = parse()
    assert arguments.host == "127.0.0.1"
    assert arguments.api_port == 8000
    assert arguments.web_port == 5173
    assert arguments.no_browser is False


def test_launcher_accepts_remote_options() -> None:
    arguments = parse("--host", "0.0.0.0", "--no-browser", "--no-reload")
    assert arguments.host == "0.0.0.0"
    assert arguments.no_browser is True
    assert arguments.no_reload is True


def test_launcher_stops_started_processes_on_interrupt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    processes = [Mock(), Mock()]
    for process in processes:
        process.poll.return_value = None
    monkeypatch.setattr(cli, "ensure_frontend_dependencies", Mock())
    monkeypatch.setattr(cli, "start_services", Mock(return_value=processes))
    monkeypatch.setattr(cli, "wait_for_port", Mock())
    monkeypatch.setattr(cli.webbrowser, "open", Mock())
    monkeypatch.setattr(cli.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    stop = Mock()
    monkeypatch.setattr(cli, "stop_process", stop)

    cli.main([])

    stop.assert_any_call(processes[0], interrupted=True)
    stop.assert_any_call(processes[1], interrupted=True)


def test_stop_process_does_not_repeat_windows_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(cli.os, "name", "nt")

    cli.stop_process(process, interrupted=True)

    process.wait.assert_called_once_with(timeout=5)
    process.send_signal.assert_not_called()
    process.terminate.assert_not_called()
    process.kill.assert_not_called()


def test_windows_children_share_launcher_console_for_one_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli.os, "name", "nt")
    assert cli.process_options() == {}
