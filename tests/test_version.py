"""Tests for the version tracking utility."""

import os
from unittest.mock import patch

import pytest

from backend import version as version_module


class TestGetDisplayVersion:
    """Tests for the user-facing version string."""

    @staticmethod
    @pytest.mark.parametrize(
        ("slot", "expected"),
        [
            ("production", "0.8.1"),
            ("staging", "0.8.1"),
            ("", "0.8.1"),
            ("dev", "feature-branch-9f3ab12c"),
            ("beta", "feature-branch-9f3ab12c"),
            ("local", "local-feature-branch-9f3ab12c"),
        ],
    )
    def test_display_version_by_slot(slot, expected):
        """Test which slots show the semver vs the branch/commit label."""
        with (
            patch("backend.version.get_current_version", return_value="0.8.1"),
            patch.dict(
                os.environ,
                {
                    "APP_ENV": slot,
                    "GIT_BRANCH": "feature-branch",
                    "GIT_COMMIT": "9f3ab12cdeadbeef",
                },
                clear=False,
            ),
        ):
            assert version_module.get_display_version() == expected

    @staticmethod
    def test_display_version_falls_back_to_branch_envs():
        """Test that missing env vars default to 'unknown'."""
        with (
            patch.dict(
                os.environ,
                {"APP_ENV": "dev", "GIT_BRANCH": "", "GIT_COMMIT": ""},
                clear=True,
            ),
            patch("backend.version.get_current_version", return_value="0.8.1"),
        ):
            assert version_module.get_display_version() == "unknown-unknown"


class TestGetDisplayVersionUrl:
    """Tests for linking the displayed version to GitHub."""

    @staticmethod
    @pytest.mark.parametrize(
        ("slot", "expected"),
        [
            ("production", f"{version_module.REPOSITORY_URL}/releases/tag/v0.8.1"),
            ("staging", f"{version_module.REPOSITORY_URL}/releases/tag/v0.8.1"),
            ("", f"{version_module.REPOSITORY_URL}/releases/tag/v0.8.1"),
            (
                "dev",
                f"{version_module.REPOSITORY_URL}/commit/9f3ab12cdeadbeef",
            ),
            (
                "beta",
                f"{version_module.REPOSITORY_URL}/commit/9f3ab12cdeadbeef",
            ),
            (
                "local",
                f"{version_module.REPOSITORY_URL}/commit/9f3ab12cdeadbeef",
            ),
        ],
    )
    def test_display_version_url_by_slot(slot, expected):
        """Semver links to the release; branch/commit labels link to the commit."""
        with (
            patch("backend.version.get_current_version", return_value="0.8.1"),
            patch.dict(
                os.environ,
                {
                    "APP_ENV": slot,
                    "GIT_BRANCH": "feature-branch",
                    "GIT_COMMIT": "9f3ab12cdeadbeef",
                },
                clear=False,
            ),
        ):
            assert version_module.get_display_version_url() == expected

    @staticmethod
    def test_display_version_url_falls_back_to_branch_or_repo():
        """Without a commit, link the branch; without either, link the repo."""
        with (
            patch.dict(
                os.environ,
                {
                    "APP_ENV": "local",
                    "GIT_BRANCH": "feature/clean-up",
                    "GIT_COMMIT": "",
                },
                clear=True,
            ),
        ):
            assert (
                version_module.get_display_version_url()
                == f"{version_module.REPOSITORY_URL}/tree/feature/clean-up"
            )
        with (
            patch.dict(
                os.environ,
                {"APP_ENV": "dev", "GIT_BRANCH": "", "GIT_COMMIT": ""},
                clear=True,
            ),
        ):
            assert (
                version_module.get_display_version_url()
                == version_module.REPOSITORY_URL
            )


class TestUrlForVersion:
    """Tests for linking stored admin table version labels to GitHub."""

    @staticmethod
    def test_semver_links_to_release():
        """Semantic versions link to their release tag."""
        assert version_module.url_for_version("1.0.0") == (
            f"{version_module.REPOSITORY_URL}/releases/tag/v1.0.0"
        )

    @staticmethod
    def test_branch_commit_links_to_commit():
        """Display labels ending in a commit hash link to that commit."""
        assert version_module.url_for_version("main-705454b0") == (
            f"{version_module.REPOSITORY_URL}/commit/705454b0"
        )

    @staticmethod
    @pytest.mark.parametrize("value", ["", "local", "unknown"])
    def test_other_labels_link_to_repository(value):
        """Labels without a known commit/tag fall back to the repository."""
        assert version_module.url_for_version(value) == version_module.REPOSITORY_URL


class TestProductionAppUrl:
    """Tests for linking non-production environments to production."""

    @staticmethod
    @pytest.mark.parametrize(
        "slot",
        ["local", "test", "ci", "dev", "beta", "staging"],
    )
    def test_non_production_links_to_production(slot):
        """Every non-production environment exposes the production link."""
        with patch.dict(os.environ, {"APP_ENV": slot}, clear=True):
            assert (
                version_module.get_production_app_url()
                == version_module.PRODUCTION_APP_URL
            )

    @staticmethod
    def test_production_has_no_production_link():
        """Production does not link to itself."""
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=True):
            assert version_module.get_production_app_url() is None


class TestGetEnvironment:
    """Tests for the deployment environment name."""

    @staticmethod
    @pytest.mark.parametrize(
        ("environment", "expected"),
        [
            ({"APP_ENV": "dev"}, "dev"),
            ({"APP_ENV": "beta"}, "beta"),
            ({"APP_ENV": "staging"}, "staging"),
            ({}, "production"),
            ({"WEBSITE_SLOT_NAME": "dev"}, "production"),
        ],
    )
    def test_environment_name(environment, expected):
        """Test APP_ENV detection and fail-safe production fallback."""
        with patch.dict(os.environ, environment, clear=True):
            assert version_module.get_environment() == expected


class TestEnvironmentClassification:
    """Tests for fail-closed APP_ENV classification."""

    @staticmethod
    def test_missing_environment_defaults_to_production():
        """A deployment with no APP_ENV must behave like production."""
        with patch.dict(os.environ, {}, clear=True):
            assert version_module.get_declared_environment() is None
            assert version_module.get_environment() == "production"
            assert version_module.is_production() is True

    @staticmethod
    @pytest.mark.parametrize(
        "value",
        ["production", "staging", "prod", "unknown"],
    )
    def test_production_like_environments(value):
        """Staging, production, and unrecognised values are production."""
        with patch.dict(os.environ, {"APP_ENV": value}, clear=True):
            assert version_module.is_production() is True

    @staticmethod
    @pytest.mark.parametrize(
        "value",
        ["local", "test", "testing", "ci"],
    )
    def test_non_production_environments(value):
        """Only local and explicit test environments are non-production."""
        with patch.dict(os.environ, {"APP_ENV": value}, clear=True):
            assert version_module.is_production() is False

    @staticmethod
    @pytest.mark.parametrize(
        "value",
        ["dev", "beta", "staging", "production"],
    )
    def test_deployed_environments_use_production_safeguards(value):
        """Every deployed environment is production-like."""
        with patch.dict(os.environ, {"APP_ENV": value}, clear=True):
            assert version_module.is_production() is True

    @staticmethod
    def test_other_environment_variables_are_ignored():
        """WEBSITE_SLOT_NAME and hostnames do not classify the environment."""
        with patch.dict(
            os.environ,
            {
                "WEBSITE_SLOT_NAME": "dev",
                "WEBSITE_HOSTNAME": "app-dev.azurewebsites.net",
            },
            clear=True,
        ):
            assert version_module.get_declared_environment() is None
            assert version_module.get_environment() == "production"
            assert version_module.is_production() is True

    @staticmethod
    def test_environment_values_are_normalised():
        """Values are trimmed and lower-cased."""
        with patch.dict(os.environ, {"APP_ENV": "  BETA  "}, clear=True):
            assert version_module.get_environment() == "beta"

    @staticmethod
    def test_azure_hosting_forces_production_safeguards():
        """Azure hosting is production-like even with a local APP_ENV."""
        with patch.dict(
            os.environ,
            {"APP_ENV": "local", "WEBSITE_SITE_NAME": "taic-app"},
            clear=True,
        ):
            assert version_module.is_production() is True
            assert version_module.is_local_environment() is False

    @staticmethod
    def test_no_logs_is_ignored_in_production():
        """NO_LOGS cannot disable persistence in production-like runs."""
        with patch.dict(
            os.environ,
            {"APP_ENV": "production", "NO_LOGS": "true"},
            clear=True,
        ):
            assert version_module.logs_disabled() is False
        with patch.dict(
            os.environ,
            {"APP_ENV": "local", "NO_LOGS": "true"},
            clear=True,
        ):
            assert version_module.logs_disabled() is True


class TestValidateEnvironment:
    """Tests for strict startup environment validation."""

    @staticmethod
    def test_missing_app_env_is_rejected():
        """APP_ENV is required; there is no implicit fallback at startup."""
        with patch.dict(os.environ, {}, clear=True):
            assert version_module.get_declared_environment() is None
            with pytest.raises(RuntimeError, match="APP_ENV"):
                version_module.validate_environment()

    @staticmethod
    @pytest.mark.parametrize("value", ["unknown", "prod", "development"])
    def test_unrecognised_app_env_is_rejected(value):
        """Unrecognised APP_ENV values fail fast."""
        with (
            patch.dict(os.environ, {"APP_ENV": value}, clear=True),
            pytest.raises(RuntimeError, match="Unrecognised APP_ENV"),
        ):
            version_module.validate_environment()

    @staticmethod
    @pytest.mark.parametrize(
        "value",
        ["local", "test", "testing", "ci", "dev", "beta", "staging", "production"],
    )
    def test_recognised_environments_are_accepted_off_azure(value):
        """Every documented value is accepted when not hosted on Azure."""
        with patch.dict(os.environ, {"APP_ENV": value}, clear=True):
            assert version_module.validate_environment() == value

    @staticmethod
    @pytest.mark.parametrize("value", ["local", "test", "ci"])
    def test_local_environments_are_rejected_on_azure(value):
        """Local/test environments must not run on Azure hosting."""
        with (
            patch.dict(
                os.environ,
                {"APP_ENV": value, "WEBSITE_SITE_NAME": "taic-app"},
                clear=True,
            ),
            pytest.raises(RuntimeError, match="Azure"),
        ):
            version_module.validate_environment()

    @staticmethod
    def test_deployed_environment_is_allowed_on_azure():
        """A deployed environment is allowed on Azure."""
        with patch.dict(
            os.environ,
            {
                "APP_ENV": "beta",
                "WEBSITE_SITE_NAME": "taic-app",
            },
            clear=True,
        ):
            assert version_module.validate_environment() == "beta"
