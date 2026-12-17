"""Tests for the local development server."""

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


def test_build_frontend_skips_when_up_to_date(monkeypatch):
    """An unchanged frontend build is reused."""
    monkeypatch.setattr(dev, "FRONTEND_DIR", dev.PROJECT_ROOT / "frontend")
    monkeypatch.setattr(dev, "frontend_build_needed", lambda: False)

    with patch.object(dev.subprocess, "run") as run:
        dev.build_frontend()

    run.assert_not_called()


def test_build_frontend_runs_npm_build(monkeypatch, tmp_path):
    """An existing stale frontend is built with npm."""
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


def test_main_builds_frontend_and_execs_fastapi_dev(monkeypatch):
    """The dev command hands off to `fastapi dev` in a single process."""
    monkeypatch.setattr(dev, "_git_metadata", lambda: None)
    monkeypatch.setattr(dev, "choose_port", lambda port: port)
    build_mock = Mock()
    monkeypatch.setattr(dev, "build_frontend", build_mock)
    monkeypatch.setattr(dev.os, "chdir", lambda *_: None)
    monkeypatch.setattr(dev, "resolve_executable", lambda name: f"/usr/bin/{name}")
    exec_mock = Mock()
    monkeypatch.setattr(dev.os, "execvp", exec_mock)

    dev.main(port=7861)

    build_mock.assert_called_once_with()
    exec_mock.assert_called_once_with(
        "/usr/bin/fastapi",
        [
            "/usr/bin/fastapi",
            "dev",
            "--host",
            "localhost",
            "--port",
            "7861",
            "app.py",
        ],
    )
