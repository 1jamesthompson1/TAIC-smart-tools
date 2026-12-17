"""Development server for TAIC Smart Tools.

Builds the SPA frontend when its sources changed, then hands off to the
built-in FastAPI CLI development server (auto-reload) as one command.

Usage:
    uv run working_files/dev.py [--port PORT]
"""

import argparse
import errno
import logging
import os
import shutil
import socket
import subprocess  # noqa: S404
from pathlib import Path

logging.basicConfig(format="%(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

MAX_PORT = 65535
PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
_FRONTEND_BUILD_INPUTS = (
    "src",
    "public",
    "index.html",
    "package.json",
    "package-lock.json",
    "vite.config.ts",
    "tsconfig.json",
)


def resolve_executable(name: str) -> str:
    """Resolve full path to an executable or raise an error.

    Args:
        name: Executable name to resolve.

    Returns:
        The resolved full path to the executable.

    Raises:
        FileNotFoundError: If the executable cannot be found on PATH.
    """
    path = shutil.which(name)
    if not path:
        msg = f"Executable not found: {name}"
        raise FileNotFoundError(msg)
    return path


def _can_bind(port: int, family: int, address: str) -> bool:
    """Return whether a socket can bind to one address/port pair.

    Args:
        port: Port to test.
        family: Socket address family.
        address: Host address to bind.

    Returns:
        bool: True when the port is free on that address.
    """
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.bind((address, port))
    except OSError as exc:
        # Treat "address family unavailable" as free: uvicorn could not bind
        # that address either (for example when IPv6 is disabled).
        return exc.errno not in {errno.EADDRINUSE, errno.EACCES}
    finally:
        sock.close()
    return True


def is_port_available(port: int) -> bool:
    """Return whether ``port`` is free on localhost.

    Both IPv4 and IPv6 loopback addresses are checked so the result matches
    whichever address uvicorn selects for ``--host localhost``.

    Args:
        port: Port to test.

    Returns:
        bool: True when the port can be bound.
    """
    try:
        addresses = socket.getaddrinfo(
            "localhost",
            port,
            type=socket.SOCK_STREAM,
        )
    except OSError:
        return False

    checked: set[tuple[int, str]] = set()
    for family, _type, _proto, _canonname, sockaddr in addresses:
        address = str(sockaddr[0])
        key = (family, address)
        if key in checked:
            continue
        checked.add(key)
        if not _can_bind(port, family, address):
            return False
    return True


def choose_port(start_port: int, *, attempts: int = 20) -> int:
    """Return the first free port at or after ``start_port``.

    Args:
        start_port: Preferred port.
        attempts: Number of consecutive ports to try.

    Returns:
        int: First available port.

    Raises:
        ValueError: If the port range is invalid.
        RuntimeError: If no port in the range is available.
    """
    if not 1 <= start_port <= MAX_PORT:
        msg = f"Port must be between 1 and {MAX_PORT}, got {start_port}"
        raise ValueError(msg)

    last_port = min(start_port + attempts - 1, MAX_PORT)
    for port in range(start_port, last_port + 1):
        if is_port_available(port):
            return port

    msg = (
        f"No free port found between {start_port} and {last_port}. "
        "Stop another process or pass a different --port."
    )
    raise RuntimeError(msg)


def _git_metadata() -> None:
    """Set local version metadata for the child app when git is available."""
    git = shutil.which("git")
    if not git:
        return
    try:
        branch = subprocess.check_output(  # noqa: S603
            [git, "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        commit = subprocess.check_output(  # noqa: S603
            [git, "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return
    if branch:
        os.environ.setdefault("GIT_BRANCH", branch)
    if commit:
        os.environ.setdefault("GIT_COMMIT", commit)


def _latest_mtime(path: Path) -> float:
    """Return the newest modification time under ``path``.

    Args:
        path: File or directory to inspect.

    Returns:
        float: Newest mtime, or 0.0 when missing.
    """
    if not path.exists():
        return 0.0
    if path.is_file():
        return path.stat().st_mtime
    newest = 0.0
    for candidate in path.rglob("*"):
        if candidate.is_file():
            newest = max(newest, candidate.stat().st_mtime)
    return newest


def frontend_build_needed() -> bool:
    """Return whether the SPA build is missing or older than its inputs.

    Returns:
        bool: True when ``npm run build`` should run.
    """
    dist_index = FRONTEND_DIR / "dist" / "index.html"
    if not dist_index.is_file():
        return True
    built_at = dist_index.stat().st_mtime
    return any(
        _latest_mtime(FRONTEND_DIR / name) > built_at
        for name in _FRONTEND_BUILD_INPUTS
        if (FRONTEND_DIR / name).exists()
    )


def build_frontend(*, force: bool = False) -> None:
    """Build the SPA into ``frontend/dist`` when needed.

    Installs dependencies with ``npm ci`` when ``node_modules`` is missing,
    then runs the production Vite build.

    Args:
        force: Build even when ``frontend/dist`` is already up to date.

    Raises:
        RuntimeError: If dependency installation or the build fails.
    """
    if not (FRONTEND_DIR / "package.json").is_file():
        logger.info("No frontend/package.json; skipping SPA build.")
        return
    if not force and not frontend_build_needed():
        logger.info("✅ SPA frontend is up to date.")
        return

    npm = resolve_executable("npm")
    if not (FRONTEND_DIR / "node_modules").is_dir():
        logger.info("📦 Installing SPA frontend dependencies...")
        install = subprocess.run(  # noqa: S603
            [npm, "ci"],
            cwd=FRONTEND_DIR,
            check=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if install.returncode != 0:
            detail = (install.stderr or install.stdout or "").strip()
            msg = f"npm ci failed in {FRONTEND_DIR}: {detail}"
            raise RuntimeError(msg)

    logger.info("🧱 Building SPA frontend...")
    build = subprocess.run(  # noqa: S603
        [npm, "run", "build"],
        cwd=FRONTEND_DIR,
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if build.returncode != 0:
        detail = (build.stderr or build.stdout or "").strip()
        msg = f"npm run build failed in {FRONTEND_DIR}: {detail}"
        raise RuntimeError(msg)
    logger.info("✅ SPA frontend built.")


def main(port: int = 7860) -> None:
    """Build the SPA if needed and exec FastAPI's development server.

    Args:
        port: Preferred port. The next free port is used when this one is busy.

    Raises:
        SystemExit: If the port check, frontend build, or FastAPI startup fails.
    """
    _git_metadata()
    requested_port = port
    try:
        port = choose_port(port)
    except (ValueError, RuntimeError) as exc:
        logger.error("❌ %s", exc)  # noqa: TRY400 - expected config error
        raise SystemExit(1) from None

    if port != requested_port:
        logger.warning(
            "⚠️  Port %s is in use; using %s instead.",
            requested_port,
            port,
        )

    logger.info("🚀 TAIC Smart Tools - Development Server")
    logger.info("%s\n", "=" * 50)
    logger.info("Services:")
    logger.info("  📱 App:          http://localhost:%s", port)
    logger.info("  🛠️  Admin:       http://localhost:%s/admin", port)
    logger.info("  📚 Docs:        http://localhost:%s/documentation", port)
    logger.info("Auto-reload enabled for Python/API changes.")
    logger.info("Press Ctrl+C to stop the server")
    logger.info("%s\n", "=" * 50)

    try:
        build_frontend()
    except Exception:
        logger.exception("❌ Failed to build SPA frontend")
        raise SystemExit(1) from None

    os.chdir(PROJECT_ROOT)
    try:
        fastapi_cli = resolve_executable("fastapi")
        command = [
            fastapi_cli,
            "dev",
            "--host",
            "localhost",
            "--port",
            str(port),
            "app.py",
        ]
        logger.info("📱 Starting FastAPI dev server...")
        os.execvp(command[0], command)  # noqa: S606
    except (OSError, FileNotFoundError):
        logger.exception("❌ Failed to start FastAPI dev server")
        raise SystemExit(1) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7860)
    main(parser.parse_args().port)
