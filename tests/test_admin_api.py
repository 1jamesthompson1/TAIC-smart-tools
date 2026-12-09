"""Tests for the JSON admin API used by the React console."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from backend.admin import api as admin_api
from tests.admin_fakes import (
    FakeConversationStore,
    FakeSearchStore,
    FakeTraceService,
)

EXPECTED_ACTIVE = 2
EXPECTED_USER_MESSAGES = 1


@pytest.fixture
def api_client(monkeypatch):
    """Build an isolated API app with fake stores.

    Yields:
        tuple: Test client and fake stores.
    """
    monkeypatch.setenv("DEV", "false")
    monkeypatch.delenv("NO_LOGIN", raising=False)

    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-secret")  # noqa: S106

    @app.get("/login-as")
    def login_as(request: Request, email: str):
        roles = ["TAIC.Admin"] if email == "admin@example.com" else []
        request.session["user"] = {
            "name": email,
            "email": email,
            "roles": roles,
        }
        return {"ok": True}

    conversations = FakeConversationStore()
    searches = FakeSearchStore()
    admin_api.mount_admin_api(
        app,
        conversation_store=conversations,
        knowledge_search_store=searches,
        trace_service=FakeTraceService(),
    )
    with TestClient(app) as client:
        yield client, conversations


def _login(client: TestClient) -> None:
    assert client.get("/login-as?email=admin@example.com").status_code == HTTPStatus.OK


def _csrf(client: TestClient) -> str:
    response = client.get("/api/admin/session")
    assert response.status_code == HTTPStatus.OK
    return response.json()["csrf_token"]


def test_api_requires_login(api_client):
    """The API returns 401 before authentication."""
    client, *_ = api_client
    assert client.get("/api/admin/session").status_code == HTTPStatus.UNAUTHORIZED


def test_api_rejects_non_admin(api_client):
    """A signed-in non-admin receives 403."""
    client, *_ = api_client
    client.get("/login-as?email=someone@example.com")
    assert client.get("/api/admin/session").status_code == HTTPStatus.FORBIDDEN


def test_api_session_and_overview(api_client):
    """The session and overview endpoints return admin data."""
    client, *_ = api_client
    _login(client)
    session = client.get("/api/admin/session").json()
    assert session["admin"] == "admin@example.com"
    assert session["csrf_token"]
    assert session["environment"]

    overview = client.get("/api/admin/overview")
    assert overview.status_code == HTTPStatus.OK
    body = overview.json()
    assert body["stats"]["conversations_active"] == EXPECTED_ACTIVE
    assert body["stats"]["conversations_7d"] == EXPECTED_ACTIVE
    assert body["stats"]["conversations_30d"] == EXPECTED_ACTIVE
    assert body["stats"]["cost_7d"] > 0
    assert body["stats"]["cost_30d"] > 0
    assert body["stats"]["avg_cost_30d"] > 0
    assert body["stats"]["avg_user_messages_30d"] == EXPECTED_USER_MESSAGES
    assert body["stats"]["users_7d"] == EXPECTED_ACTIVE
    assert body["stats"]["users_30d"] == EXPECTED_ACTIVE
    assert body["versions"][0]["version"] == "1.0"
    assert body["versions"][0]["conversations"] == EXPECTED_ACTIVE
    assert any(row["trace_cost"] for row in body["recent_conversations"])


def test_api_conversation_detail_and_mutation(api_client):
    """Conversation detail exposes trace-derived cost and mutations use CSRF."""
    client, conversations = api_client
    _login(client)
    detail = client.get(
        "/api/admin/conversations/testuser/11111111-1111-1111-1111-111111111111",
    )
    assert detail.status_code == HTTPStatus.OK
    body = detail.json()
    assert body["cost"]["available"] is True
    assert body["traces"][0]["trace_id"] == "a" * 32
    assert body["transcript"]

    rejected = client.post(
        "/api/admin/conversations/testuser/11111111-1111-1111-1111-111111111111/delete",
    )
    assert rejected.status_code == HTTPStatus.FORBIDDEN
    assert conversations.deleted == []

    allowed = client.post(
        "/api/admin/conversations/testuser/11111111-1111-1111-1111-111111111111/delete",
        headers={"X-CSRF-Token": _csrf(client)},
    )
    assert allowed.status_code == HTTPStatus.OK
    assert allowed.json()["ok"] is True
    assert conversations.deleted


def test_api_responses_are_not_cached(api_client):
    """Admin API responses carry no-store headers."""
    client, _ = api_client
    _login(client)

    response = client.get("/api/admin/session")

    assert response.status_code == HTTPStatus.OK
    assert response.headers["cache-control"].startswith("no-store")


@pytest.mark.parametrize(
    "path",
    [
        "/api/admin/conversations/user/bad%20id",
        "/api/admin/conversations/bad%23name/11111111-1111-1111-1111-111111111111",
    ],
)
def test_api_rejects_unsafe_path_ids(api_client, path):
    """Path parameters used as storage keys are validated."""
    client, _ = api_client
    _login(client)

    assert client.get(path).status_code == HTTPStatus.BAD_REQUEST


def test_api_overview_filters_app_version(api_client):
    """The overview can be restricted to one app version."""
    client, _ = api_client
    _login(client)

    response = client.get("/api/admin/overview?app_version=1.0")

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["selected_version"] == "1.0"
    assert body["stats"]["conversations_active"] == EXPECTED_ACTIVE
