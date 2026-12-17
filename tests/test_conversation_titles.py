"""Tests for conversation title generation helpers."""

from backend.conversation_titles import (
    TitleRegistry,
    conversation_title,
    normalise_generated_title,
    title_due,
    title_request,
)


def test_title_request_is_explicit_and_short():
    """The extra agent message asks for a title without tools or formatting."""
    prompt = title_request("Helicopter reports")

    assert prompt.startswith("[CONVERSATION TITLE REQUEST]")
    assert prompt.endswith("[END CONVERSATION TITLE REQUEST]")
    assert "Do not call any tools" in prompt
    assert "Current title: Helicopter reports" in prompt
    assert "unchanged if it is still accurate" in prompt


def test_model_titles_are_cleaned_and_capped():
    """Model formatting is stripped before the title reaches the sidebar."""
    assert normalise_generated_title('Title: "A very long title."') == "A very long title"
    assert not normalise_generated_title("")
    assert len(conversation_title("one two three four five six seven eight nine")) <= 64  # noqa: PLR2004


def test_title_is_due_for_the_first_and_every_third_message():
    """Titles are generated initially and then every configured cadence."""
    assert title_due(
        title=None,
        title_count=0,
        user_count=1,
        first_user_changed=False,
        retitle_every=3,
    )
    assert not title_due(
        title="Existing title",
        title_count=1,
        user_count=2,
        first_user_changed=False,
        retitle_every=3,
    )
    assert title_due(
        title="Existing title",
        title_count=1,
        user_count=3,
        first_user_changed=False,
        retitle_every=3,
    )
    assert title_due(
        title="Old title",
        title_count=3,
        user_count=3,
        first_user_changed=True,
        retitle_every=3,
    )
    assert not title_due(
        title="Existing title",
        title_count=3,
        user_count=4,
        first_user_changed=False,
        retitle_every=3,
    )


def test_title_registry_only_matches_the_saved_user_count():
    """A stale title is not applied to a different conversation state."""
    registry = TitleRegistry()
    registry.set("user", "thread", "Generated title", 3)

    assert registry.pop("user", "thread", 2) is None
    assert registry.pop("user", "thread", 3) == "Generated title"
    assert registry.pop("user", "thread", 3) is None
