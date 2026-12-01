"""Tests for the shared admin authorization/data helpers."""

import pytest

from backend.admin import service as admin_service


def test_admin_allowlist_parsing(monkeypatch):
    """Allowlist entries may be separated by commas or semicolons."""
    monkeypatch.setenv(
        "ADMIN_USERS",
        "Admin@Example.com; second@example.com, third@example.com",
    )

    assert admin_service.is_admin_name("admin@example.com")
    assert admin_service.is_admin_name("SECOND@example.com")
    assert not admin_service.is_admin_name("nobody@example.com")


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


def test_user_identity_normalises_email():
    """Conversation ownership uses a lower-case email address."""
    assert (
        admin_service.user_identity({"email": " James.Thompson@TAIC.org.nz "})
        == "james.thompson@taic.org.nz"
    )
