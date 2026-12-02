"""Tests for the shared admin authorization/data helpers."""

from types import SimpleNamespace

import pytest

from backend.admin import service as admin_service
from backend.admin.service import current_admin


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


def _request(user: dict) -> SimpleNamespace:
    """Build a minimal request-like object for authorization tests.

    Returns:
        SimpleNamespace: Object with a session mapping.
    """
    return SimpleNamespace(session={"user": user})


def test_current_admin_accepts_assigned_app_role():
    """An assigned Entra app role grants admin access."""
    request = _request(
        {
            "email": "Admin@Example.com",
            "roles": ["TAIC.Admin"],
        },
    )

    assert current_admin(request) == "admin@example.com"


def test_current_admin_accepts_role_from_nested_userinfo():
    """Authlib may nest roles under userinfo."""
    request = _request(
        {
            "userinfo": {
                "email": "admin@example.com",
                "roles": ["taic.admin"],
            },
        },
    )

    assert current_admin(request) == "admin@example.com"


def test_current_admin_rejects_unassigned_role():
    """A different app role does not grant admin access."""
    request = _request(
        {
            "email": "user@example.com",
            "roles": ["TAIC.User"],
        },
    )

    assert current_admin(request) is None
