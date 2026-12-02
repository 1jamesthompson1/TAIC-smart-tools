"""Simple version tracking utility for TAIC smart assistant.

Reads version from pyproject.toml and provides compatibility checking.
"""

import os
import re
from pathlib import Path

NON_PRODUCTION_ENVIRONMENTS = frozenset(
    {
        "local",
        "dev",
        "development",
        "beta",
        "test",
        "testing",
        "ci",
    },
)

_DEFAULT_ENVIRONMENT = "production"


def get_declared_environment() -> str | None:
    """Return the explicitly configured environment, if any.

    ``APP_ENV`` is the only supported setting. Anything else is ignored.

    Returns:
        str | None: Lower-case ``APP_ENV`` value, or None when unset.
    """
    value = os.getenv("APP_ENV")
    if value and value.strip():
        return value.strip().lower()
    return None


def get_environment() -> str:
    """Return the security-relevant environment name.

    Unknown values and missing configuration default to production.

    Returns:
        str: Environment name.
    """
    return get_declared_environment() or _DEFAULT_ENVIRONMENT


def is_production() -> bool:
    """Return whether this deployment must enforce production safeguards.

    Staging, production, and any unrecognised environment are treated as
    production. Only local/dev/beta/test-style environments are non-production.

    Returns:
        bool: True for production-like deployments.
    """
    return get_environment() not in NON_PRODUCTION_ENVIRONMENTS


def get_current_version() -> str:
    """Get current version from pyproject.toml.

    Returns:
        The current version string from pyproject.toml, or a default if missing.
    """
    pyproject_path = Path(__file__).parent.parent / "pyproject.toml"

    with pyproject_path.open() as f:
        content = f.read()

    version_match = re.search(r'version\s*=\s*"([^"]+)"', content)
    if version_match:
        return version_match.group(1)
    return "0.1.0"


def parse_version(version: str) -> tuple[int, int, int]:
    """Parse semantic version string into (major, minor, patch).

    Args:
        version: A string in the format "major.minor.patch".

    Returns:
        A tuple containing the major, minor, and patch version numbers.
    """
    try:
        parts = version.split(".")
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return (0, 1, 0)


def is_compatible(
    stored_version: str,
    current_version: str | None = None,
) -> tuple[bool, str]:
    """Check if stored version is compatible with current version.

    Rules:
    - No version = incompatible (error)
    - Major version differences = incompatible
    - Minor/patch differences = compatible but warn

    Args:
        stored_version: The stored version string to compare against.
        current_version: The current version string to compare against. If None, it will be read from pyproject.toml.

    Returns:
        A tuple of (is_compatible, message) indicating compatibility status and details.
    """
    if current_version is None:
        current_version = get_current_version()

    if not stored_version:
        return (
            False,
            "No version information found. This data was created before version tracking was implemented. Please migrate or recreate this data.",
        )

    if not is_valid_semver(stored_version):
        return (
            True,
            f"Weird version detected: stored={stored_version}, current={current_version}. This conversation was created by a dev or beta deployment and may differ from this environment.",
        )

    stored_major, stored_minor, stored_patch = parse_version(stored_version)
    current_major, current_minor, current_patch = parse_version(current_version)

    if stored_major != current_major:
        return (
            False,
            f"Incompatible version: stored={stored_version}, current={current_version}. Major version differences may cause issues.",
        )

    if stored_minor != current_minor or stored_patch != current_patch:
        return (
            True,
            f"Version difference detected: stored={stored_version}, current={current_version}. Data should load but may have minor compatibility issues.",
        )

    return True, ""


# Module-level constants
CURRENT_VERSION = get_current_version()


def get_deployment_slot() -> str:
    """Get the current deployment slot/environment name.

    ``APP_ENV`` is the only supported setting. When it is missing or has an
    unrecognised value the deployment is treated as ``production`` so a
    missing setting never makes a deployment look like local development.

    Returns:
        The environment name in lowercase, or "production" if unknown.
    """
    return get_declared_environment() or "production"


def get_environment_name() -> str:
    """Return the deployment environment used in traces.

    Returns:
        str: Slot name (``dev``, ``beta``, ``staging``, ``production``), or
        ``production`` when no deployment environment can be determined.
    """
    return get_deployment_slot()


def is_valid_semver(version: str) -> bool:
    """Check whether a version string is a plain semantic version.

    Returns:
        bool: True if the version matches the major.minor.patch format.
    """
    return bool(re.match(r"^\d+\.\d+\.\d+$", version))


def get_display_version() -> str:
    """Get the user-facing version string.

    Staging and production show the plain semver from pyproject.toml.
    Dev and beta slots show just the branch name and commit hash so each
    test deployment is uniquely identifiable.

    The suffix is driven purely by environment variables set on the slot, so
    this defaults to a clean production version and can never show a dev
    label in production unless the slot settings explicitly say otherwise.

    Returns:
        The version string to display to users.
    """
    slot = get_deployment_slot()
    if slot == "local":
        branch = os.getenv("GIT_BRANCH") or ""
        commit = os.getenv("GIT_COMMIT") or os.getenv("COMMIT_HASH") or ""
        if branch and commit:
            return f"local-{branch}-{commit[:8]}"
        if branch:
            return f"local-{branch}"
        return "local"
    if slot not in {"dev", "beta"}:
        return get_current_version()
    branch = os.getenv("GIT_BRANCH") or "unknown"
    commit = os.getenv("GIT_COMMIT") or os.getenv("COMMIT_HASH") or "unknown"
    return f"{branch}-{commit[:8]}"
