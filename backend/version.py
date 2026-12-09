"""Simple version tracking utility for TAIC smart assistant.

Reads version from pyproject.toml and provides compatibility checking.
"""

import os
import re
from pathlib import Path

VALID_ENVIRONMENTS = frozenset(
    {
        "local",
        "test",
        "testing",
        "ci",
        "dev",
        "beta",
        "staging",
        "production",
    },
)

# Only local/test runs may disable production safeguards. Every deployed
# environment (dev, beta, staging, production) uses secure cookies, requires a
# session secret, and refuses DEV/NO_LOGIN/NO_LOGS.
NON_PRODUCTION_ENVIRONMENTS = frozenset({"local", "test", "testing", "ci"})

_AZURE_HOSTED_ENV_VARS = (
    "WEBSITE_SITE_NAME",
    "WEBSITE_INSTANCE_ID",
    "WEBSITE_HOSTNAME",
    "CONTAINER_APP_NAME",
    "CONTAINER_APP_REVISION",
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

    Missing or unknown values fall back to production for callers that run
    before startup validation. ``validate_environment`` refuses to start unless
    APP_ENV is explicitly recognised.

    Returns:
        str: Environment name.
    """
    return get_declared_environment() or _DEFAULT_ENVIRONMENT


def is_production() -> bool:
    """Return whether this deployment must enforce production safeguards.

    Only ``local``, ``test``, ``testing``, and ``ci`` are non-production.
    ``dev``, ``beta``, ``staging``, ``production``, and unknown values all
    enforce production safeguards.

    Returns:
        bool: True for production-like deployments.
    """
    return get_environment() not in NON_PRODUCTION_ENVIRONMENTS


def is_azure_hosted() -> bool:
    """Return whether the process appears to be running on Azure hosting.

    App Service and Container Apps inject well-known environment variables.
    This is intentionally conservative: any matching variable is treated as a
    hosted deployment so a local/test environment cannot silently run there.

    Returns:
        bool: True when an Azure hosting environment variable is present.
    """
    return any(os.getenv(name) for name in _AZURE_HOSTED_ENV_VARS)


def validate_environment() -> str:
    """Validate APP_ENV and refuse unsafe deployments.

    Returns:
        str: The normalised, recognised environment name.

    Raises:
        RuntimeError: If APP_ENV is missing or unrecognised, or if a local/test
            environment is running on Azure hosting.
    """
    declared = get_declared_environment()
    allowed = ", ".join(sorted(VALID_ENVIRONMENTS))
    if declared is None:
        msg = (
            "APP_ENV must be set to one of: "
            f"{allowed}. Refusing to start with an implicit environment."
        )
        raise RuntimeError(msg)
    if declared not in VALID_ENVIRONMENTS:
        msg = (
            f"Unrecognised APP_ENV={declared!r}. Must be one of: {allowed}. "
            "Refusing to start rather than guessing the environment."
        )
        raise RuntimeError(msg)
    if is_azure_hosted() and declared in NON_PRODUCTION_ENVIRONMENTS:
        msg = (
            f"APP_ENV={declared!r} is a local/test environment and is not "
            "allowed on Azure. Deployed environments must use dev, beta, "
            "staging, or production."
        )
        raise RuntimeError(msg)
    return declared


def logs_disabled() -> bool:
    """Return whether NO_LOGS has disabled conversation/search persistence.

    Returns:
        bool: True when NO_LOGS is set to a truthy value.
    """
    return os.getenv("NO_LOGS", "false").strip().lower() == "true"


def is_dev_mode() -> bool:
    """Return whether the DEV=true development switch is enabled.

    Returns:
        bool: True only when DEV is set to a truthy value.
    """
    return os.getenv("DEV", "false").strip().lower() in {"1", "true", "yes", "on"}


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
    slot = get_environment()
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
