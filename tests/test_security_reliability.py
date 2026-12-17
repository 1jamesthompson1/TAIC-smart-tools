"""Security and reliability regression tests.

These tests are self-contained: they do not import ``app`` and do not require
Azure credentials or the vector database.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openai import APITimeoutError
from starlette.responses import StreamingResponse

from backend.admin.auth import verify_csrf
from backend.agui_store import (
    AzureAGUIThreadSnapshotStore,
    InMemoryAGUIThreadSnapshotStore,
)
from backend.searching import AzureAITextEmbeddingFunction, SearchParams
from backend.storage import is_valid_partition_key, is_valid_record_id
from backend.web_api import (
    NoStoreApiMiddleware,
    _as_float,
    _as_int,
    _as_str_list,
)

EMBED_TIMEOUT_SECONDS = 30
HTTP_OK = 200
HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403


class FakeRequest:
    """Minimal Request stand-in for CSRF verification."""

    def __init__(self, session_token: str | None, submitted: str | None):
        """Store the session token and submitted header."""
        self.session = {} if session_token is None else {"admin_csrf": session_token}
        self.headers = {} if submitted is None else {"x-csrf-token": submitted}


def _no_store_client() -> TestClient:
    """Build an app that exercises the no-store middleware.

    Returns:
        TestClient: Client for the minimal application.
    """
    app = FastAPI()
    app.add_middleware(NoStoreApiMiddleware)

    @app.get("/api/value")
    def api_value() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/page")
    def page() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        def chunks():
            yield b"a"
            yield b"b"

        return StreamingResponse(chunks(), media_type="text/plain")

    return TestClient(app)


def test_no_store_header_is_added_to_api_responses_only():
    """Sensitive API responses are not cacheable; static pages are unaffected."""
    client = _no_store_client()

    api = client.get("/api/value")
    page = client.get("/page")

    assert api.headers["cache-control"] == "no-store, private"
    assert "cache-control" not in page.headers


def test_no_store_middleware_does_not_buffer_streams():
    """Streaming bodies pass through unchanged."""
    response = _no_store_client().get("/api/stream")

    assert response.status_code == HTTP_OK
    assert response.headers["cache-control"] == "no-store, private"
    assert response.content == b"ab"


def test_csrf_accepts_the_session_token():
    """A matching header token is accepted."""
    verify_csrf(FakeRequest("token", "token"))


@pytest.mark.parametrize(
    ("session_token", "submitted"),
    [(None, "token"), ("token", None), ("token", "other"), ("", "")],
)
def test_csrf_rejects_missing_or_mismatched_tokens(session_token, submitted):
    """Missing, empty, and mismatched tokens are refused with 403."""
    with pytest.raises(HTTPException) as exc:
        verify_csrf(FakeRequest(session_token, submitted))

    assert exc.value.status_code == HTTP_FORBIDDEN


@pytest.mark.parametrize(
    "value",
    ["0f6c2e1a-1111-2222-3333-444455556666", "thread_1", "a.b-c"],
)
def test_safe_record_ids_are_accepted(value):
    """UUIDs and simple IDs are valid storage keys."""
    assert is_valid_record_id(value) is True


@pytest.mark.parametrize("value", ["", "a/b", "a\\b", "a#b", "a?b", "../x", "x" * 129])
def test_unsafe_record_ids_are_rejected(value):
    """Path and row-key metacharacters are rejected."""
    assert is_valid_record_id(value) is False


@pytest.mark.parametrize("value", ["", "a/b", "a#b", "a?b", "a\\b"])
def test_unsafe_partition_keys_are_rejected(value):
    """Partition keys reject characters Azure Table Storage forbids."""
    assert is_valid_partition_key(value) is False


def test_partition_key_accepts_email_identity():
    """Normal email identities are valid partition keys."""
    assert is_valid_partition_key("james.thompson@taic.org.nz") is True


def _search_params(**overrides) -> SearchParams:
    """Build a SearchParams with the required fields filled in.

    Returns:
        SearchParams: Parameters with the required fields populated.
    """
    values = {
        "query": "",
        "search_type": None,
        "year_range": (2000, 2026),
        "document_type": [],
        "modes": [],
        "agencies": [],
    }
    values.update(overrides)
    return SearchParams(**values)


def test_search_params_list_defaults_are_not_shared():
    """Each instance gets its own list fields."""
    first = _search_params()
    second = _search_params()

    first.occurrence_type.append("engine failure")

    assert second.occurrence_type == []


def test_search_params_round_trip_through_storage():
    """as_dict output can rebuild an equal SearchParams."""
    params = _search_params(
        query="fire",
        search_type="fts",
        document_type=["summary"],
        occurrence_type=["collision"],
    )

    assert SearchParams(**params.as_dict()) == params


class _TimedOutEmbeddings:
    """Embeddings client that always times out."""

    def __init__(self):
        """Record the last request arguments."""
        self.kwargs: dict | None = None

    def create(self, **kwargs):
        """Fail with the SDK's timeout exception.

        Raises:
            APITimeoutError: Always.
        """
        self.kwargs = kwargs
        raise APITimeoutError(
            request=httpx.Request("POST", "https://example.invalid/embeddings"),
        )


def test_embedding_timeout_is_enforced_by_the_client(monkeypatch):
    """The SDK timeout is passed through and surfaced as TimeoutError."""
    embeddings = _TimedOutEmbeddings()
    monkeypatch.setattr(
        AzureAITextEmbeddingFunction,
        "client",
        SimpleNamespace(embeddings=embeddings),
    )
    function = AzureAITextEmbeddingFunction(name="text-embedding-3-small")

    with pytest.raises(TimeoutError):
        function.generate_embeddings(["hello"])

    assert embeddings.kwargs is not None
    assert embeddings.kwargs["timeout"] == EMBED_TIMEOUT_SECONDS


class _SnapshotBlobStore:
    """Record snapshot writes."""

    def __init__(self):
        """Create empty recorders."""
        self.snapshots: list[tuple[str, str, dict]] = []

    def store_snapshot_blob(self, username, thread_id, data):
        """Record a canonical snapshot write.

        Returns:
            str: The canonical blob name.
        """
        self.snapshots.append((username, thread_id, data))
        return f"{username}/{thread_id}.agui.json"


class _SnapshotConversationStore:
    """Minimal conversation store for snapshot tests."""

    def __init__(self):
        """Create the fake blob store."""
        self.blob_store = _SnapshotBlobStore()
        self.saved: dict | None = None

    @staticmethod
    def get_conversation_metadata(_scope, _thread_id, **_kwargs):
        """Report that no conversation exists yet."""

    def create_or_update_conversation(self, **kwargs):
        """Record metadata updates.

        Returns:
            bool: Always True for the fixture.
        """
        self.saved = kwargs
        return True


async def test_snapshot_is_the_only_saved_conversation_blob():
    """A save writes the canonical AG-UI snapshot."""
    conversation_store = _SnapshotConversationStore()
    store = AzureAGUIThreadSnapshotStore(conversation_store, db_version=1)
    snapshot = SimpleNamespace(
        messages=[{"id": "u1", "role": "user", "content": "hello"}],
        state=None,
        interrupt=None,
        session_state=None,
    )

    await store.save(scope="user@example.com", thread_id="thread-1", snapshot=snapshot)

    blob_store = conversation_store.blob_store
    assert blob_store.snapshots[0][2]["messages"] == snapshot.messages
    assert conversation_store.saved is not None


async def test_in_memory_snapshot_store_is_scoped_per_user():
    """The NO_LOGS store keeps separate snapshots per user and can clear one."""
    store = InMemoryAGUIThreadSnapshotStore()
    alice = SimpleNamespace(messages=[], state={"owner": "alice"})
    bob = SimpleNamespace(messages=[], state={"owner": "bob"})

    await store.save(scope="alice", thread_id="thread", snapshot=alice)
    await store.save(scope="bob", thread_id="thread", snapshot=bob)

    assert await store.get(scope="alice", thread_id="thread") is alice
    assert await store.get(scope="bob", thread_id="thread") is bob

    await store.clear(scope="alice")

    assert await store.get(scope="alice", thread_id="thread") is None
    assert await store.get(scope="bob", thread_id="thread") is bob


def test_request_int_wrapper_rejects_non_integers():
    """Malformed search request values return 400, not 500."""
    with pytest.raises(HTTPException) as exc:
        _as_int("not-a-year", field="year_start", default=2007)

    assert exc.value.status_code == HTTP_BAD_REQUEST


def test_request_float_wrapper_rejects_non_finite_values():
    """NaN/Infinity relevance values are refused."""
    with pytest.raises(HTTPException) as exc:
        _as_float("nan", field="relevance", default=0.2)

    assert exc.value.status_code == HTTP_BAD_REQUEST


def test_request_list_wrapper_rejects_non_string_items():
    """Filter lists must contain strings only."""
    with pytest.raises(HTTPException) as exc:
        _as_str_list(["TAIC", 1], field="agencies", default=[])

    assert exc.value.status_code == HTTP_BAD_REQUEST
