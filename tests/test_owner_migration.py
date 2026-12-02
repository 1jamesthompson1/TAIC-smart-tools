"""Tests for the prepared conversation-owner migration helpers."""

# ruff: noqa: SLF001

from __future__ import annotations

import pytest

from workbench import migrate_conversation_owners as migration


def test_email_normalisation():
    """Emails are lower-cased and validated."""
    assert migration._email(" James.Thompson@TAIC.org.nz ") == (
        "james.thompson@taic.org.nz"
    )


def test_invalid_email_rejected():
    """Display names cannot be used as owner keys."""
    with pytest.raises(ValueError, match="Invalid email"):
        migration._email("James Thompson")


def test_entity_email_uses_mapping():
    """Legacy display-name owners resolve through the supplied map."""
    mapping = {"james thompson": "james.thompson@taic.org.nz"}

    assert (
        migration._entity_email(
            "James Thompson",
            mapping,
            strict=True,
        )
        == "james.thompson@taic.org.nz"
    )
