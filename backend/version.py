"""Simple version tracking utility for TAIC smart assistant.

Reads version from pyproject.toml and provides compatibility checking.
"""

import os
import re
from functools import cache
from pathlib import Path
from urllib.parse import quote

REPOSITORY_URL = "https://github.com/1jamesthompson1/TAIC-smart-tools"
PRODUCTION_APP_URL = "https://ask.taic.org.nz"
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_COMMIT_SUFFIX_RE = re.compile(r"(?:^|-)([0-9a-f]{7,40})$", re.IGNORECASE)

# Only local/test runs may use NO_LOGIN/NO_LOGS or disable secure cookies.
# Every deployed environment (dev, beta, staging, production) uses production
# safeguards, and Azure hosting always does regardless of APP_ENV.
NON_PRODUCTION_ENVIRONMENTS = frozenset({"local", "test", "testing", "ci"})
DEPLOYED_ENVIRONMENTS = frozenset({"dev", "beta", "staging", "production"})
VALID_ENVIRONMENTS = NON_PRODUCTION_ENVIRONMENTS | DEPLOYED_ENVIRONMENTS

_AZURE_HOSTED_ENV_VARS = (
    "WEBSITE_SITE_NAME",
    "WEBSITE_INSTANCE_ID",
    "WEBSITE_HOSTNAME",
    "CONTAINER_APP_NAME",
    "CONTAINER_APP_REVISION",
)


def get_declared_environment() -> str | None:
    """Return the explicitly configured environment, if any.

    ``APP_ENV`` is the only supported setting. Anything else is ignored.

    Returns:
        str | None: Lower-case ``APP_ENV`` value, or None when unset.
    """
    value = os.getenv("APP_ENV", "").strip().lower()
    return value or None


def get_environment() -> str:
    """Return the security-relevant environment name.

    Missing or unknown values fall back to production for callers that run
    before startup validation. ``validate_environment`` refuses to start unless
    APP_ENV is explicitly recognised.

    Returns:
        str: Environment name.
    """
    return get_declared_environment() or "production"


def is_production() -> bool:
    """Return whether this deployment must enforce production safeguards.

    Only ``local``, ``test``, ``testing``, and ``ci`` are non-production.
    ``dev``, ``beta``, ``staging``, ``production``, and unknown values all
    enforce production safeguards. Azure hosting always enforces them even if
    APP_ENV is accidentally set to a non-production value.

    Returns:
        bool: True for production-like deployments or Azure-hosted runs.
    """
    return get_environment() not in NON_PRODUCTION_ENVIRONMENTS or is_azure_hosted()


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

    ``NO_LOGS`` is ignored in production-like or Azure-hosted runs as a
    defense-in-depth measure alongside startup validation.

    Returns:
        bool: True when NO_LOGS is true outside production.
    """
    return (
        os.getenv("NO_LOGS", "false").strip().lower() == "true" and not is_production()
    )


def is_local_environment() -> bool:
    """Return whether the app is running locally with ``APP_ENV=local``.

    Returns:
        bool: True only for local development, never on Azure hosting.
    """
    return get_environment() == "local" and not is_azure_hosted()


@cache
def get_current_version() -> str:
    """Get current version from pyproject.toml.

    Returns:
        The current version string from pyproject.toml, or a default if missing.
    """
    pyproject_path = Path(__file__).parent.parent / "pyproject.toml"
    version_match = re.search(
        r'version\s*=\s*"([^"]+)"',
        pyproject_path.read_text(encoding="utf-8"),
    )
    return version_match.group(1) if version_match else "0.1.0"


def _git_identity() -> tuple[str, str]:
    """Return the configured git branch and commit, if available."""
    branch = (os.getenv("GIT_BRANCH") or "").strip()
    commit = (os.getenv("GIT_COMMIT") or os.getenv("COMMIT_HASH") or "").strip()
    return branch, commit


def get_display_version() -> str:
    """Get the user-facing version string.

    Staging and production show the plain semver from pyproject.toml.
    Dev and beta slots show the branch name and commit hash so each test
    deployment is uniquely identifiable. Local runs use ``local`` plus any
    available git metadata.

    Returns:
        The version string to display to users.
    """
    environment = get_environment()
    branch, commit = _git_identity()
    if environment == "local":
        if branch and commit:
            return f"local-{branch}-{commit[:8]}"
        if branch:
            return f"local-{branch}"
        return "local"
    if environment in {"dev", "beta"}:
        return f"{branch or 'unknown'}-{commit[:8] if commit else 'unknown'}"
    return get_current_version()


def get_display_version_url() -> str:
    """Return the GitHub link explaining the currently displayed version.

    Dev, beta, and local branch/commit labels link to the deployed commit (or
    branch when no commit is available). Staging and production semver labels
    link to the matching GitHub release tag.

    Returns:
        The GitHub URL for the displayed version.
    """
    environment = get_environment()
    branch, commit = _git_identity()
    if environment in {"local", "dev", "beta"}:
        if commit:
            return f"{REPOSITORY_URL}/commit/{quote(commit, safe='')}"
        if branch:
            return f"{REPOSITORY_URL}/tree/{quote(branch, safe='/')}"
        return REPOSITORY_URL
    return f"{REPOSITORY_URL}/releases/tag/v{get_current_version()}"


def url_for_version(display_version: str | None) -> str:
    """Return the GitHub URL for a stored/displayed version label.

    Args:
        display_version: Version label stored on a conversation or search row.

    Returns:
        str: GitHub release, commit, or repository URL.
    """
    value = str(display_version or "").strip()
    if value and _SEMVER_RE.fullmatch(value):
        return f"{REPOSITORY_URL}/releases/tag/v{value}"
    match = _COMMIT_SUFFIX_RE.search(value)
    if match:
        return f"{REPOSITORY_URL}/commit/{match.group(1)}"
    return REPOSITORY_URL


def get_production_app_url() -> str | None:
    """Return the production app link for non-production environments.

    Returns:
        str | None: Production URL outside production, otherwise None.
    """
    if get_environment() == "production":
        return None
    return PRODUCTION_APP_URL
