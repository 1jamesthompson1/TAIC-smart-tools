"""Tests for the local development server."""

import logging
import socket
from unittest.mock import Mock, patch

import pytest

from working_files import dev

PREFERRED_PORT = 7860
FALLBACK_PORT = 7862


def test_choose_port_skips_busy_ports(monkeypatch):
    """The first free port after the preferred port is selected."""
    monkeypatch.setattr(
        dev,
        "is_port_available",
        lambda port: port == FALLBACK_PORT,
    )

    assert dev.choose_port(PREFERRED_PORT) == FALLBACK_PORT


def test_choose_port_raises_when_range_is_full(monkeypatch):
    """A clear error is raised when every candidate port is busy."""
    monkeypatch.setattr(dev, "is_port_available", lambda *_: False)

    with pytest.raises(RuntimeError, match="No free port"):
        dev.choose_port(PREFERRED_PORT, attempts=3)


def test_is_port_available_detects_bound_port():
    """An already-bound loopback port is reported as unavailable."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

        assert not dev.is_port_available(port)


def test_build_frontend_skips_without_package(monkeypatch, tmp_path):
    """A project without a frontend does not attempt an npm build."""
    monkeypatch.setattr(dev, "FRONTEND_DIR", tmp_path / "frontend")

    with patch.object(dev.subprocess, "run") as run:
        dev.build_frontend()

    run.assert_not_called()


def test_build_frontend_runs_npm_build(monkeypatch, tmp_path):
    """An existing frontend is built with npm."""
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text("{}")
    (frontend / "node_modules").mkdir()
    monkeypatch.setattr(dev, "FRONTEND_DIR", frontend)
    monkeypatch.setattr(dev, "resolve_executable", lambda name: f"/usr/bin/{name}")
    result = Mock(returncode=0, stdout="", stderr="")

    with patch.object(dev.subprocess, "run", return_value=result) as run:
        dev.build_frontend()

    assert run.call_args.args[0] == ["/usr/bin/npm", "run", "build"]


def test_main_handles_process_exit_without_captured_stderr(caplog):
    """An uncaptured stderr stream must not mask the app process failure."""
    app_process = Mock()
    app_process.poll.return_value = 1
    app_process.communicate.return_value = (None, None)
    observer = Mock()
    event_handler = Mock(pending_rebuild=False)
    popen_patch = patch.object(dev.subprocess, "Popen", return_value=app_process)

    with (
        patch.object(
            dev,
            "start_docs_watcher",
            return_value=(observer, event_handler),
        ),
        popen_patch as mock_popen,
        patch.object(dev, "choose_port", return_value=7861),
        patch.object(dev, "build_frontend"),
        patch.object(dev, "_git_metadata"),
        patch.object(dev.time, "sleep"),
        caplog.at_level(logging.ERROR),
    ):
        dev.main(port=7861)

    assert "Application process ended unexpectedly" in caplog.text
    command = mock_popen.call_args.args[0]
    assert command[command.index("--port") + 1] == "7861"
    observer.stop.assert_called_once()
    observer.join.assert_called_once()
