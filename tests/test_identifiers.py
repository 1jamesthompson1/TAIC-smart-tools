"""Tests for storage identifier validation."""

import pytest

from backend.storage import is_valid_partition_key, is_valid_record_id


@pytest.mark.parametrize(
    "value",
    [
        "0f6c2e1a-1111-2222-3333-444455556666",
        "thread_1",
        "conversation.v2",
        "a",
    ],
)
def test_valid_record_ids(value):
    """UUIDs and simple IDs are accepted."""
    assert is_valid_record_id(value) is True


@pytest.mark.parametrize(
    "value",
    ["", "a/b", "a\\b", "a#b", "a?b", "../etc", "x" * 129],
)
def test_invalid_record_ids(value):
    """Path/row-key metacharacters and overlong IDs are rejected."""
    assert is_valid_record_id(value) is False


@pytest.mark.parametrize(
    "value",
    ["james.thompson@taic.org.nz", "testuser", "user+tag@example.com"],
)
def test_valid_partition_keys(value):
    """Email-style partition keys are accepted."""
    assert is_valid_partition_key(value) is True


@pytest.mark.parametrize("value", ["", "a/b", "a\\b", "a#b", "a?b"])
def test_invalid_partition_keys(value):
    """Partition keys reject characters Azure Table Storage forbids."""
    assert is_valid_partition_key(value) is False
