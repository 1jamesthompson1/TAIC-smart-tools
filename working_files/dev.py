"""Development server for TAIC Smart Tools.

Builds the admin frontend, runs the FastAPI/Gradio app, and auto-rebuilds
documentation when files change.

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
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

logging.basicConfig(format="%(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

MAX_PORT = 65535
PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"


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


def build_frontend() -> None:
    """Build the admin SPA into ``frontend/dist``.

    Installs frontend dependencies when ``node_modules`` is missing, then runs
    the production Vite build. FastAPI serves the resulting files from
    ``/admin``.

    Raises:
        RuntimeError: If dependency installation or the build fails.
    """
    if not (FRONTEND_DIR / "package.json").is_file():
        logger.info("No frontend/package.json; skipping admin build.")
        return

    npm = resolve_executable("npm")
    if not (FRONTEND_DIR / "node_modules").is_dir():
        logger.info("📦 Installing admin frontend dependencies...")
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

    logger.info("🧱 Building admin frontend...")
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
    logger.info("✅ Admin frontend built.")


class DocsRebuilder(FileSystemEventHandler):
    """Handles file system events and triggers documentation rebuilds."""

    def __init__(self):
        """Initialize the docs rebuilder with debouncing settings."""
        self.last_rebuild = 0
        self.debounce_seconds = 1.5
        self.pending_rebuild = False

    @staticmethod
    def should_rebuild(event):
        """Check if the event should trigger a rebuild.

        Args:
            event: The file system event to check.

        Returns:
            True if the event should trigger a rebuild, False otherwise.
        """
        if event.is_directory:
            return False

        path = Path(event.src_path)

        # Watch for markdown files in docs/
        if path.suffix == ".md" and "docs" in path.parts:
            return True

        # Watch for Python files in backend/
        if path.suffix == ".py" and "backend" in path.parts:
            return True

        # Watch for specific files in the root
        return path.name in {"mkdocs.yml", "app.py"}

    def on_modified(self, event):
        """Handle file modification events."""
        if self.should_rebuild(event):
            self.schedule_rebuild(event.src_path)

    def on_created(self, event):
        """Handle file creation events."""
        if self.should_rebuild(event):
            self.schedule_rebuild(event.src_path)

    def schedule_rebuild(self, path):
        """Schedule a rebuild with debouncing."""
        current_time = time.time()
        self.pending_rebuild = True

        if current_time - self.last_rebuild < self.debounce_seconds:
            return

        self.rebuild_docs(path)

    def rebuild_docs(self, changed_file):
        """Execute mkdocs build command."""
        self.last_rebuild = time.time()
        self.pending_rebuild = False

        logger.debug("\n🔄 Change detected: %s", Path(changed_file).name)
        # Use DEBUG to avoid spamming production/dev INFO logs during vector search
        logger.debug("📚 Rebuilding docs... (triggered by %s)", Path(changed_file).name)

        try:
            result = subprocess.run(  # noqa: S603
                [
                    resolve_executable("uv"),
                    "run",
                    resolve_executable("mkdocs"),
                    "build",
                    "--quiet",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )

            if result.returncode == 0:
                logger.debug("✅ Done!")
            else:
                logger.error("❌ Failed!")
                if result.stderr:
                    logger.error("   %s", result.stderr.strip())
        except Exception:
            logger.exception("❌ Error failed to rebuild docs")


def start_docs_watcher():
    """Start watching files and rebuilding docs.

    Returns:
        A tuple containing the observer and event handler instances.
    """

    def _abort_build():
        raise SystemExit(1) from None

    # Initial build
    logger.info("📚 Building documentation...")
    try:
        result = subprocess.run(  # noqa: S603
            [
                resolve_executable("uv"),
                "run",
                resolve_executable("mkdocs"),
                "build",
                "--quiet",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            logger.info("✅")
        else:
            logger.error("❌ Failed to build documentation!")
            if result.stderr:
                logger.error("Error details: %s", result.stderr.strip())
            logger.error("\nPlease fix documentation errors and try again.")
            _abort_build()
    except subprocess.TimeoutExpired:
        logger.exception("❌ Documentation build timed out!")
        _abort_build()
    except Exception:
        logger.exception("❌ Failed to build documentation")
        _abort_build()

    event_handler = DocsRebuilder()
    observer = Observer()

    # Watch docs and backend directories
    observer.schedule(event_handler, "docs", recursive=True)
    observer.schedule(event_handler, "backend", recursive=True)
    observer.schedule(event_handler, ".", recursive=False)

    observer.start()
    return observer, event_handler


def _report_app_process_exit(app_process, port: int) -> None:
    """Log why the application process stopped."""
    _, stderr = app_process.communicate()
    stderr = stderr or ""

    if "Address already in use" in stderr or "OSError" in stderr:
        logger.error(
            "\n❌ Cannot start application - Port %s is already in use!",
            port,
        )
        logger.error("   Choose a different port with --port.")
        if stderr:
            logger.error("\n   Error details:\n%s", stderr)
    else:
        logger.error("\n❌ Application process ended unexpectedly")


def main(port: int = 7860):  # noqa: C901, PLR0915
    """Start all development services.

    Args:
        port: Preferred port. The next free port is used when this one is busy.

    Raises:
        SystemExit: If the documentation build or app startup fails.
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
    logger.info("  📱 Gradio App:  http://localhost:%s", port)
    logger.info("  🛠️  Admin:       http://localhost:%s/admin", port)
    logger.info("  📚 Docs:        http://localhost:%s/documentation", port)
    logger.info("Auto-reload enabled for:")
    logger.info("  • Python files (app.py, backend/)")
    logger.info("  • Documentation (docs/, mkdocs.yml)\n")
    logger.info("Press Ctrl+C to stop all services")
    logger.info("%s\n", "=" * 50)

    # Build the admin before starting the app so FastAPI serves current assets.
    try:
        build_frontend()
    except Exception:
        logger.exception("❌ Failed to build admin frontend")
        raise SystemExit(1) from None

    # Start docs watcher - this will exit if build fails
    observer, event_handler = start_docs_watcher()

    # Give a moment for initial build
    time.sleep(1)

    # Start FastAPI/Gradio app
    logger.info("📱 Starting Gradio app...")

    try:
        app_process = subprocess.Popen(  # noqa: S603
            [
                resolve_executable("uv"),
                "run",
                resolve_executable("uvicorn"),
                "app:app",
                "--host",
                "localhost",
                "--port",
                str(port),
                "--reload",
                "--timeout-graceful-shutdown",
                "2",
            ],
            text=True,
        )
    except Exception:
        logger.exception("❌ Failed to start application")
        observer.stop()
        observer.join()
        raise SystemExit(1) from None

    try:
        # Watch for pending doc rebuilds
        while True:
            time.sleep(1)

            # Check if we have a pending rebuild after debounce
            if event_handler.pending_rebuild:
                current_time = time.time()
                if (
                    current_time - event_handler.last_rebuild
                    >= event_handler.debounce_seconds
                ):
                    event_handler.rebuild_docs("(batched changes)")

            # Check if app process died
            if app_process.poll() is not None:
                _report_app_process_exit(app_process, port)
                break

    except KeyboardInterrupt:
        logger.info("\n\n🛑 Shutting down...")
    finally:
        # Cleanup
        observer.stop()
        observer.join()

        if app_process.poll() is None:
            app_process.terminate()
            try:
                app_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app_process.kill()

        logger.info("✅ All services stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the app and docs locally.")
    parser.add_argument(
        "--port",
        type=int,
        default=7860,
        help=(
            "Preferred port for the app and documentation. The next free port "
            "is used automatically when this one is busy (default: 7860)."
        ),
    )
    main(port=parser.parse_args().port)
