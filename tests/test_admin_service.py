"""Tests for the shared admin authorization/data helpers."""

import base64
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.admin import service as admin_service
from backend.admin.service import current_admin

HTTP_FORBIDDEN = 403


def test_version_usage_orders_by_latest_activity():
    """Version options are ordered by the most recently active version."""
    rows = [
        {
            "app_version": "old-version",
            "deleted": False,
            "last_updated": "2026-11-01 08:00:00",
        },
        {
            "app_version": "new-version",
            "deleted": False,
            "last_updated": "2026-12-01 08:00:00",
        },
    ]

    versions = admin_service.version_usage(rows)

    assert [row["version"] for row in versions] == ["new-version", "old-version"]


def test_user_identity_requires_email():
    """A display name alone is not accepted as a conversation owner."""
    with pytest.raises(admin_service.UserIdentityError):
        admin_service.user_identity({"name": "James Thompson"})


def test_admin_transcript_keeps_display_only_reasoning():
    """Reasoning is hidden from the model but remains visible to admins."""
    items = admin_service.conversation_entries(
        [
            {
                "role": "assistant",
                "content": "",
                "metadata": {
                    "title": "🛠️ Working",
                    "display_only": True,
                    "id": "activity-1",
                },
                "model_items": [],
            },
            {
                "role": "assistant",
                "content": "Planning text.",
                "metadata": {
                    "title": "🧠 Reasoning",
                    "display_only": True,
                    "parent_id": "activity-1",
                },
                "model_items": [],
            },
        ],
    )

    assert len(items) == 1
    assert items[0]["kind"] == "activity"
    assert items[0]["steps"][0]["kind"] == "reasoning"
    assert items[0]["steps"][0]["content"] == "Planning text."


def test_dev_email_requires_configured_valid_email(monkeypatch):
    """Dev no-login identity never falls back to a placeholder."""
    monkeypatch.delenv("DEV_EMAIL", raising=False)
    with pytest.raises(admin_service.UserIdentityError, match="DEV_EMAIL"):
        admin_service.dev_email()

    monkeypatch.setenv("DEV_EMAIL", "devuser")
    with pytest.raises(admin_service.UserIdentityError, match="DEV_EMAIL"):
        admin_service.dev_email()


def test_dev_email_is_normalised(monkeypatch):
    """Dev email is lower-cased and trimmed."""
    monkeypatch.setenv("DEV_EMAIL", " Smart-Tools-Dev@TAIC.org.nz ")
    assert admin_service.dev_email() == "smart-tools-dev@taic.org.nz"


def test_user_identity_normalises_email():
    """Conversation ownership uses a lower-case email address."""
    assert (
        admin_service.user_identity({"email": " James.Thompson@TAIC.org.nz "})
        == "james.thompson@taic.org.nz"
    )


def _principal_header(claims: list[dict[str, str]], **extra: str) -> str:
    """Encode a principal payload as the Easy Auth header value.

    Args:
        claims: Entra claim entries.
        **extra: Additional top-level principal metadata.

    Returns:
        str: Encoded client principal header.
    """
    payload = {"auth_typ": "aad", "claims": claims, **extra}
    raw = json.dumps(payload).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def _request(claims: list[dict[str, str]] | None = None) -> SimpleNamespace:
    """Build a minimal request-like object with Easy Auth headers.

    Returns:
        SimpleNamespace: Object with headers and a session mapping.
    """
    headers = {}
    if claims is not None:
        headers["x-ms-client-principal"] = _principal_header(claims)
    return SimpleNamespace(headers=headers, session={})


def test_decode_client_principal_normalises_entra_claims():
    """Standard Entra claims map to the app's user shape."""
    header = _principal_header(
        [
            {"typ": "name", "val": "Ada Admin"},
            {"typ": "preferred_username", "val": "Ada.Admin@TAIC.org.nz"},
            {"typ": "email", "val": "ada.admin@taic.org.nz"},
            {"typ": "roles", "val": "TAIC.User"},
            {"typ": "roles", "val": "TAIC.Admin"},
        ],
    )

    user = admin_service.decode_client_principal(header)

    assert user is not None
    assert user["name"] == "Ada Admin"
    assert user["email"] == "ada.admin@taic.org.nz"
    assert user["roles"] == ["TAIC.User", "TAIC.Admin"]


def test_decode_client_principal_accepts_mapped_claims():
    """Claims-mapped URIs and preferred_username still resolve correctly."""
    header = _principal_header(
        [
            {
                "typ": "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
                "val": "Mapped Admin",
            },
            {
                "typ": (
                    "http://schemas.microsoft.com/ws/2008/06/identity/"
                    "claims/role"
                ),
                "val": "TAIC.Admin",
            },
            {"typ": "preferred_username", "val": "mapped@taic.org.nz"},
        ],
    )

    user = admin_service.decode_client_principal(header)

    assert user is not None
    assert user["name"] == "Mapped Admin"
    assert user["email"] == "mapped@taic.org.nz"
    assert user["roles"] == ["TAIC.Admin"]


def test_decode_client_principal_ignores_extra_fields():
    """Extra Easy Auth/Entra fields and claims are tolerated."""
    header = _principal_header(
        [
            {"typ": "email", "val": "extra@taic.org.nz"},
            {"typ": "groups", "val": "some-group"},
        ],
        extra_field="ignored",
    )

    user = admin_service.decode_client_principal(header)

    assert user is not None
    assert user["email"] == "extra@taic.org.nz"


def test_decode_client_principal_rejects_non_string_claim_values():
    """Malformed claim values are rejected rather than coerced."""
    payload = {
        "auth_typ": "aad",
        "claims": [{"typ": "email", "val": 123}],
    }
    header = base64.b64encode(json.dumps(payload).encode()).decode("ascii")

    assert admin_service.decode_client_principal(header) is None


@pytest.mark.parametrize("header", [None, "", "not-base64!!", "e30="])
def test_decode_client_principal_rejects_malformed_headers(header):
    """Malformed or claimant-less headers are ignored."""
    assert admin_service.decode_client_principal(header) is None


def test_current_user_and_admin_dependencies_are_per_request(monkeypatch):
    """Dependencies keep separate identity and role state per request."""
    monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
    admin_request = _request(
        [
            {"typ": "email", "val": "admin@example.com"},
            {"typ": "roles", "val": "TAIC.Admin"},
        ],
    )
    user_request = _request([{"typ": "email", "val": "user@example.com"}])

    admin = admin_service.require_user(admin_request)
    user = admin_service.require_user(user_request)

    assert admin.username == "admin@example.com"
    assert admin.is_admin is True
    assert user.username == "user@example.com"
    assert user.is_admin is False
    assert admin_service.require_admin(admin) == "admin@example.com"
    with pytest.raises(HTTPException) as exc:
        admin_service.require_admin(user)
    assert exc.value.status_code == HTTP_FORBIDDEN


def test_easy_auth_headers_are_ignored_when_disabled(monkeypatch):
    """Client-supplied principal headers do not authenticate without Easy Auth."""
    monkeypatch.delenv("WEBSITE_AUTH_ENABLED", raising=False)
    monkeypatch.setenv("NO_LOGIN", "false")
    request = _request(
        [
            {"typ": "email", "val": "admin@example.com"},
            {"typ": "roles", "val": "TAIC.Admin"},
        ],
    )

    assert admin_service.request_user(request) == {}
    assert current_admin(request) is None


def test_current_admin_accepts_assigned_app_role(monkeypatch):
    """An assigned Entra app role grants admin access."""
    monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
    request = _request(
        [
            {"typ": "email", "val": "Admin@Example.com"},
            {"typ": "roles", "val": "TAIC.Admin"},
        ],
    )

    assert current_admin(request) == "admin@example.com"


def test_current_admin_accepts_claims_mapped_role(monkeypatch):
    """Claims-mapped role URIs also grant admin access."""
    monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
    request = _request(
        [
            {"typ": "email", "val": "admin@example.com"},
            {
                "typ": (
                    "http://schemas.microsoft.com/ws/2008/06/identity/"
                    "claims/role"
                ),
                "val": "taic.admin",
            },
        ],
    )

    assert current_admin(request) == "admin@example.com"


def test_current_admin_rejects_unassigned_role(monkeypatch):
    """A different app role does not grant admin access."""
    monkeypatch.setenv("WEBSITE_AUTH_ENABLED", "true")
    request = _request(
        [
            {"typ": "email", "val": "user@example.com"},
            {"typ": "roles", "val": "TAIC.User"},
        ],
    )

    assert current_admin(request) is None


def test_local_no_login_user_is_always_admin(monkeypatch):
    """The synthetic local user receives the real admin role automatically."""
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("NO_LOGIN", "true")
    monkeypatch.setenv("DEV_EMAIL", "dev@taic.org.nz")
    monkeypatch.delenv("WEBSITE_AUTH_ENABLED", raising=False)

    user = admin_service.require_user(_request())

    assert user.username == "dev@taic.org.nz"
    assert user.is_admin is True
    assert admin_service.require_admin(user) == "dev@taic.org.nz"
    assert current_admin(_request()) == "dev@taic.org.nz"


def test_no_login_is_ignored_in_production_even_without_startup_validation(monkeypatch):
    """Production requests never fall back to the synthetic local user."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("NO_LOGIN", "true")
    monkeypatch.setenv("DEV_EMAIL", "dev@taic.org.nz")
    monkeypatch.delenv("WEBSITE_AUTH_ENABLED", raising=False)

    assert admin_service.request_user(_request()) == {}
