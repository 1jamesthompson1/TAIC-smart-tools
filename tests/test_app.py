"""Tests for the main application module."""

import base64
import json
import os

import pytest
from azure.identity import DefaultAzureCredential

from app import validate_runtime_config
from backend import storage

UNAUTHORIZED = 401
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_OK = 200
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
    @pytest.mark.parametrize("path", ["/login", "/logout", "/login-page"])
    def test_removed_auth_paths_fall_back_to_spa(client, path):
        """Old auth bookmarks still load the SPA shell."""
        response = client.get(path, follow_redirects=False)
        assert response.status_code in {HTTP_OK, 503}

    @staticmethod
    def test_easy_auth_routes_unavailable_locally(client):
        """Local `/ .auth` paths return a clear 404 instead of the SPA."""
        response = client.get(
            "/.auth/login/aad?post_login_redirect_uri=%2Fchat",
            follow_redirects=False,
        )
        assert response.status_code == HTTP_NOT_FOUND
        assert "NO_LOGIN=true" in response.json()["detail"]

    @staticmethod
    def test_api_session_requires_auth(client):
        """The session API rejects anonymous callers."""
        response = client.get("/api/session")
        assert response.status_code == UNAUTHORIZED

    @staticmethod
    def test_api_session_reads_easy_auth_principal(client, monkeypatch):
        """A valid Easy Auth principal authenticates the session API."""
        monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
        payload = {
            "auth_typ": "aad",
            "claims": [
                {"typ": "name", "val": "Easy User"},
                {"typ": "preferred_username", "val": "User@TAIC.org.nz"},
            ],
        }
        header = base64.b64encode(json.dumps(payload).encode()).decode("ascii")

        response = client.get(
            "/api/session",
            headers={"x-ms-client-principal": header},
        )

        assert response.status_code == HTTP_OK
        body = response.json()
        assert body["username"] == "user@taic.org.nz"
        assert body["display_name"] == "Easy User"
        assert body["is_admin"] is False


class TestSearchApi:
    """Tests for knowledge-search filter forwarding."""

    @staticmethod
    def _principal_header() -> str:
        payload = {
            "auth_typ": "aad",
            "claims": [
                {"typ": "name", "val": "Easy User"},
                {"typ": "preferred_username", "val": "User@TAIC.org.nz"},
            ],
        }
        return base64.b64encode(json.dumps(payload).encode()).decode("ascii")

    def test_search_forwards_metadata_filters(self, client, monkeypatch):
        """Location, occurrence types, and fatalities bounds reach SearchParams."""
        monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
        headers = {"x-ms-client-principal": self._principal_header()}
        session = client.get("/api/session", headers=headers)
        assert session.status_code == HTTP_OK
        csrf_headers = {**headers, "X-CSRF-Token": session.json()["csrf_token"]}
        searcher = client.app.state.services.searching
        searcher.knowledge_search.reset_mock()

        response = client.post(
            "/api/search",
            headers=csrf_headers,
            json={
                "query": "",
                "location": " Wellington ",
                "occurrence_types": ["Derailment", "Collision"],
                "fatalities_min": 1,
                "fatalities_max": 3,
            },
        )

        assert response.status_code == HTTP_OK
        params = searcher.knowledge_search.call_args.args[0]
        assert params.location == "Wellington"
        assert params.occurrence_type == ["Derailment", "Collision"]
        assert params.fatalities_range == (1, 3)

        invalid = client.post(
            "/api/search",
            headers=csrf_headers,
            json={"query": "", "fatalities_min": 5, "fatalities_max": 2},
        )
        assert invalid.status_code == HTTP_BAD_REQUEST
        assert "fatalities_min" in invalid.json()["detail"]


class TestSecurityConfig:
    """Tests for local development settings, environment, and storage auth."""

    @staticmethod
    def test_local_allows_no_login_and_no_logs(monkeypatch):
        """APP_ENV=local allows the local no-login/no-logs switches."""
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("NO_LOGS", "true")
        monkeypatch.setenv("DEV_EMAIL", "smart-tools-dev@taic.org.nz")
        _clear_azure_hosting(monkeypatch)

        validate_runtime_config()

    @staticmethod
    def test_no_login_requires_dev_email(monkeypatch):
        """NO_LOGIN fails fast without a valid DEV_EMAIL."""
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.delenv("DEV_EMAIL", raising=False)
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV_EMAIL"):
            validate_runtime_config()

    @staticmethod
    def test_no_login_rejects_invalid_dev_email(monkeypatch):
        """DEV_EMAIL must be an email address, not a display name."""
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("DEV_EMAIL", "devuser")
        monkeypatch.setenv("APP_ENV", "local")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="DEV_EMAIL"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_no_login_and_no_logs_refused_on_production_slots(monkeypatch, slot):
        """NO_LOGIN and NO_LOGS are refused in every deployed environment."""
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.setenv("NO_LOGIN", "true")
        monkeypatch.setenv("NO_LOGS", "true")
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="NO_LOGIN"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("app_env", [None, "unknown", "prod"])
    def test_missing_or_unknown_environment_fails_fast(monkeypatch, app_env):
        """APP_ENV must be explicitly set to a recognised value."""
        if app_env is None:
            monkeypatch.delenv("APP_ENV", raising=False)
        else:
            monkeypatch.setenv("APP_ENV", app_env)
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="APP_ENV"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_missing_session_secret_refused_in_production(monkeypatch, slot):
        """Every deployed environment requires SESSION_SECRET_KEY."""
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.delenv("SESSION_SECRET_KEY", raising=False)
        monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="SESSION_SECRET_KEY"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_missing_easy_auth_refused_in_production(monkeypatch, slot):
        """Deployed environments must have App Service Easy Auth enabled."""
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        monkeypatch.delenv("WEBSITE_AUTH_ENABLED", raising=False)
        _clear_azure_hosting(monkeypatch)

        with pytest.raises(RuntimeError, match="Easy Auth"):
            validate_runtime_config()

    @staticmethod
    @pytest.mark.parametrize("slot", ["dev", "beta", "staging", "production"])
    def test_deployed_environments_accept_with_session_secret(monkeypatch, slot):
        """A correctly configured deployed environment starts."""
        monkeypatch.setenv("APP_ENV", slot)
        monkeypatch.setenv("SESSION_SECRET_KEY", "test-secret")
        monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
        _clear_azure_hosting(monkeypatch)

        validate_runtime_config()

    @staticmethod
    def test_local_environment_refused_on_azure(monkeypatch):
        """A local APP_ENV cannot silently disable safeguards on Azure."""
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
        """The admin shell redirects anonymous users to Easy Auth sign-in."""
        response = client.get("/admin", follow_redirects=False)
        assert response.status_code in {302, 307}
        assert (
            response.headers["location"]
            == "/.auth/login/aad?post_login_redirect_uri=%2Fadmin"
        )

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
