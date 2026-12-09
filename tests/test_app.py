"""Tests for the main application module."""

import os

import pytest
from azure.identity import DefaultAzureCredential

from app import validate_runtime_config
from backend import storage

UNAUTHORIZED = 401
AZURE_HOSTING_VARS = (
    "WEBSITE_SITE_NAME",
    "WEBSITE_INSTANCE_ID",
    "WEBSITE_HOSTNAME",
    "CONTAINER_APP_NAME",
    "CONTAINER_APP_REVISION",
)


def _clear_azure_hosting(monkeypatch) -> None:
    """Remove Azure hosting variables so validation treats the run as local."""
    for name in AZURE_HOSTING_VARS:
        monkeypatch.delenv(name, raising=False)


class TestAppSmoke:
    """Smoke tests for the SPA application."""

    @staticmethod
    def test_app_imports_without_error():
        """The app module imports without error."""
        import app  # noqa: PLC0415

        assert app.app is not None

    @staticmethod
    def test_spa_shell_is_served(client):
        """The SPA shell or build instruction page is returned at the root."""
        response = client.get("/", follow_redirects=False)
        assert response.status_code in {200, 503}

    @staticmethod
    def test_legacy_login_page_redirects(client):
        """The legacy login page URL redirects to /login."""
        response = client.get("/login-page", follow_redirects=False)
        assert response.status_code in {302, 307}
        assert response.headers["location"] == "/login"

    @staticmethod
    def test_api_session_requires_auth(client):
        """The session API rejects anonymous callers."""
        response = client.get("/api/session")
        assert response.status_code == UNAUTHORIZED

    @staticmethod
    def test_login_endpoint_redirects(client):
        """The login endpoint initiates OAuth or fails clearly."""
        response = client.get("/login", follow_redirects=False)
        assert response.status_code in {302, 307, 500}


class TestSecurityConfig:
    """Tests for the DEV switch, environment, and storage authentication."""

    @staticmethod
    def test_dev_required_for_dev_switches(monkeypatch):
        """NO_LOGIN and NO_LOGS must fail closed unless DEV=true."""
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.delenv("DEV", raising=False)
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("NO_LOGS", "true")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV=true"):
            validate_runtime_config()

    @staticmethod
    def test_dev_allows_dev_switches(monkeypatch):
        """DEV=true permits dev switches in a local environment."""
        monkeypatch.setenv("DEV", "true")
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("NO_LOGS", "true")
        monkeypatch.setenv("DEV_EMAIL", "smart-tools-dev@taic.org.nz")
        monkeypatch.setenv("APP_ENV", "local")
        _clear_azure_hosting(monkeypatch)

        validate_runtime_config()

    @staticmethod
    def test_no_login_requires_dev_email(monkeypatch):
        """NO_LOGIN fails fast without a valid DEV_EMAIL."""
        monkeypatch.setenv("DEV", "true")
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.delenv("DEV_EMAIL", raising=False)
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV_EMAIL"):
            validate_runtime_config()

    @staticmethod
    def test_no_login_rejects_invalid_dev_email(monkeypatch):
        """DEV_EMAIL must be an email address, not a display name."""
        monkeypatch.setenv("DEV", "true")
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("DEV_EMAIL", "devuser")
        monkeypatch.setenv("APP_ENV", "local")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV_EMAIL"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_dev_refused_on_production_slots(monkeypatch, slot):
        """DEV=true is refused in every deployed environment."""
        monkeypatch.setenv("DEV", "true")
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV=true"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("app_env", [None, "unknown", "prod"])
    def test_missing_or_unknown_environment_fails_fast(monkeypatch, app_env):
        """APP_ENV must be explicitly set to a recognised value."""
        if app_env is None:
            monkeypatch.delenv("APP_ENV", raising=False)
        else:
            monkeypatch.setenv("APP_ENV", app_env)
        monkeypatch.setenv("DEV", "false")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="APP_ENV"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_missing_session_secret_refused_in_production(monkeypatch, slot):
        """Every deployed environment requires SESSION_SECRET_KEY."""
        monkeypatch.setenv("DEV", "false")
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="SESSION_SECRET_KEY"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_deployed_environments_accept_with_session_secret(monkeypatch, slot):
        """A correctly configured deployed environment starts."""
        monkeypatch.setenv("DEV", "false")
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        _clear_azure_hosting(monkeypatch)

        validate_runtime_config()

    @staticmethod
    def test_local_environment_refused_on_azure(monkeypatch):
        """A local APP_ENV cannot silently disable safeguards on Azure."""
        monkeypatch.setenv("DEV", "false")
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        monkeypatch.setenv("WEBSITE_SITE_NAME", "taic-smart-tools")

        with pytest.raises(RuntimeError, match="Azure"):
            validate_runtime_config()

    @staticmethod
    def test_storage_uses_entra_credential():
        """Storage authentication uses the Entra credential chain."""
        assert isinstance(storage.get_storage_credential(), DefaultAzureCredential)

    @staticmethod
    def test_admin_shell_requires_login(client):
        """The admin shell redirects anonymous users to /login."""
        response = client.get("/admin", follow_redirects=False)
        assert response.status_code in {302, 307}
        assert response.headers["location"] == "/login"

    @staticmethod
    def test_admin_api_does_not_reflect_foreign_origins(client):
        """Cross-origin requests receive no allow-origin header."""
        response = client.get(
            "/api/admin/session",
            headers={"Origin": "https://evil.example"},
        )
        assert "access-control-allow-origin" not in response.headers


@pytest.mark.skipif(
    os.getenv("TEST_USE_REAL_SERVICES", "").lower() != "true",
    reason="Requires real services",
)
class TestRealAssistant:
    """Integration checks that require real Azure and OpenAI services."""

    @staticmethod
    def test_real_assistant_integration(client):
        """The real assistant has a searcher and tools."""
        services = client.app.state.services
        assert services.assistant is not None
        assert services.assistant.searcher is not None
        assert len(services.assistant.tools) > 0
