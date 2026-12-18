"""Test fixtures and configuration for the TAIC Smart Tools test suite."""

import os
import tempfile
from contextlib import ExitStack
from unittest.mock import Mock, patch

import dotenv
import pytest
from fastapi.testclient import TestClient

# Configure the test environment before importing app.py. Tests run in a
# non-production environment without the local no-login/no-logs switches.
os.environ.setdefault("APP_ENV", "test")
os.environ["NO_LOGIN"] = "false"
os.environ["NO_LOGS"] = "false"
# Keep test runs from exporting traces to Application Insights.
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("STARTUP_RETRY_ATTEMPTS", "1")
dotenv.load_dotenv(override=False)  # Load .env only for values not already set

# Defaults for mock/unit test mode. Real .env values take precedence.
os.environ.setdefault("AZURE_STORAGE_ACCOUNT_NAME", "teststorage")
os.environ.setdefault("KNOWLEDGE_SEARCH_LOGS_TABLE_NAME", "testknowledgesearchlogs")
os.environ.setdefault("CONVERSATION_METADATA_TABLE_NAME", "testconversationmetadata")
os.environ.setdefault("CONVERSATION_CONTAINER_NAME", "testconversations")
os.environ.setdefault("KNOWLEDGE_SEARCH_CONTAINER_NAME", "testknowledgesearchlogs")
os.environ.setdefault("VECTORDB_PATH", tempfile.mkdtemp(prefix="taic-test-vectordb-"))
os.environ.setdefault("VECTORDB_TABLE_NAME", "testtable")
os.environ.setdefault("AZURE_OPENAI_ENDPOINT", "https://test.openai.azure.com/")
os.environ.setdefault("OPENAI_MODEL", "test-model")

# The test environment must point at test-only storage. app.py performs real
# storage I/O at import, so refuse to collect/run tests against resources that
# are not explicitly test-prefixed. This prevents a local .env that points at
# production (or any non-test) containers/tables from reading or writing real
# data during a test run.
_TEST_PREFIXED_VARS = (
    "CONVERSATION_CONTAINER_NAME",
    "KNOWLEDGE_SEARCH_CONTAINER_NAME",
    "CONVERSATION_METADATA_TABLE_NAME",
    "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME",
)
_non_test_resources = [
    (name, os.getenv(name, ""))
    for name in _TEST_PREFIXED_VARS
    if not os.getenv(name, "").lower().startswith("test")
]
if _non_test_resources:
    details = ", ".join(f"{name}={value!r}" for name, value in _non_test_resources)
    msg = (
        "Refusing to run tests against non-test storage resources: "
        f"{details}. Every test resource name must start with 'test'. Point "
        "your .env or shell environment at test-prefixed containers and tables."
    )
    raise RuntimeError(msg)

from app import app as fastapi_app  # noqa: E402
from backend import searching  # noqa: E402
from backend.assistant import Assistant  # noqa: E402


@pytest.fixture(scope="session")
def use_real_services():
    """Check if tests should use real services or mocks.

    Returns:
        True if TEST_USE_REAL_SERVICES is set to "true".
    """
    return os.getenv("TEST_USE_REAL_SERVICES", "false").lower() == "true"


@pytest.fixture(scope="session")
def mock_env_vars(use_real_services):
    """Mock environment variables required for the app."""
    env_vars = {
        "AZURE_STORAGE_ACCOUNT_NAME": os.getenv(
            "AZURE_STORAGE_ACCOUNT_NAME",
            "teststorage",
        ),
        "AZURE_STORAGE_ACCOUNT_KEY": os.getenv("AZURE_STORAGE_ACCOUNT_KEY", "testkey"),
        "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME": os.getenv(
            "KNOWLEDGE_SEARCH_LOGS_TABLE_NAME",
            "testlogs",
        ),
        "CONVERSATION_METADATA_TABLE_NAME": os.getenv(
            "CONVERSATION_METADATA_TABLE_NAME",
            "testmeta",
        ),
        "CONVERSATION_CONTAINER_NAME": os.getenv(
            "CONVERSATION_CONTAINER_NAME",
            "testconv",
        ),
        "VECTORDB_PATH": os.getenv(
            "VECTORDB_PATH",
            tempfile.NamedTemporaryFile(delete=False).name,  # noqa: SIM115
        ),
        "VECTORDB_TABLE_NAME": os.getenv("VECTORDB_TABLE_NAME", "testtable"),
        "AZURE_OPENAI_ENDPOINT": os.getenv(
            "AZURE_OPENAI_ENDPOINT",
            "https://test.openai.azure.com/",
        ),
        "NO_LOGS": "false",  # Enable logging for real tests
    }

    # Only patch if not using real services
    if not use_real_services:
        with patch.dict(os.environ, env_vars):
            yield
    else:
        # Use real environment variables
        yield


@pytest.fixture(scope="session")
def mock_azure_storage(use_real_services):
    """Mock Azure storage components.

    Yields:
        Dict of mocked storage clients, or None if using real services.
    """
    if use_real_services:
        # Don't mock, let it use real services
        yield None
    else:
        with (
            patch("app.TableServiceClient") as mock_table_client,
            patch("app.storage") as mock_storage,
            patch("backend.storage") as mock_backend_storage,
        ):
            # Mock table client
            mock_client = Mock()
            mock_table_client.from_connection_string.return_value = mock_client
            mock_client.create_table_if_not_exists.return_value = None

            # Mock storage classes
            mock_conv_store = Mock()
            mock_knowledge_store = Mock()
            mock_conv_meta_store = Mock()
            mock_knowledge_meta_store = Mock()

            mock_storage.ConversationBlobStore.return_value = mock_conv_store
            mock_storage.KnowledgeSearchBlobStore.return_value = mock_knowledge_store
            mock_backend_storage.ConversationMetadataStore.return_value = (
                mock_conv_meta_store
            )
            mock_backend_storage.KnowledgeSearchMetadataStore.return_value = (
                mock_knowledge_meta_store
            )

            yield {
                "table_client": mock_client,
                "conv_store": mock_conv_store,
                "knowledge_store": mock_knowledge_store,
                "conv_meta_store": mock_conv_meta_store,
                "knowledge_meta_store": mock_knowledge_meta_store,
            }


@pytest.fixture(scope="session")
def mock_searcher(use_real_services):
    """Mock or use real searching.Searcher class.

    Yields:
        Searcher instance (real or mock).
    """
    if use_real_services:
        yield searching.Searcher(
            db_uri=os.getenv("VECTORDB_PATH"),
            table_name=os.getenv("VECTORDB_TABLE_NAME"),
        )
    else:
        mock_searcher = Mock()
        mock_searcher.db_version = "test-v1.0"
        mock_searcher.last_updated = "2024-01-01"
        mock_searcher.all_document_types_table = Mock()
        mock_searcher.all_document_types_table.schema.names = [
            "id",
            "content",
            "type",
        ]
        mock_searcher.all_document_types_table.count_rows.return_value = 1000
        mock_searcher.row_count = 1000
        mock_searcher.knowledge_search.return_value = (
            Mock(),
            {"total_results": 10, "relevant_results": 5},
            {},
        )
        mock_searcher.get_occurrence_types.return_value = ["Collision", "Derailment"]
        yield mock_searcher


@pytest.fixture(scope="session")
def mock_openai(use_real_services):
    """Mock or use real OpenAI client.

    Yields:
        Mock OpenAI client, or None if using real services.
    """
    if use_real_services:
        # Use real OpenAI client with env vars
        yield None
    else:
        with patch("openai.OpenAI") as mock_openai_class:
            mock_client = Mock()
            mock_response = Mock()
            mock_response.choices = [Mock()]
            mock_response.choices[0].message.content = "Test response"

            # For the new responses API
            mock_chunk = Mock()
            mock_chunk.type = "response.output_text.delta"
            mock_chunk.delta = "Test response"
            mock_client.responses.create.return_value = [mock_chunk]

            mock_openai_class.return_value = mock_client
            yield mock_client


@pytest.fixture(scope="session")
def client(
    mock_env_vars,  # noqa: ARG001
    mock_azure_storage,  # noqa: ARG001
    mock_searcher,
    mock_openai,  # noqa: ARG001
    use_real_services,
):
    """Test client for the FastAPI app.

    Uses session scope to load only once for all tests, improving performance.
    Dependencies are explicitly listed to ensure proper initialization order.
    The Searcher patch is only active during app startup so it does not leak
    into tests that exercise the real Searcher class.

    Yields:
        TestClient instance for the FastAPI app.
    """
    if use_real_services:
        with TestClient(fastapi_app) as test_client:
            yield test_client
        return

    client_stack = ExitStack()
    patcher = patch("backend.searching.Searcher", return_value=mock_searcher)
    patcher.start()
    try:
        test_client = client_stack.enter_context(TestClient(fastapi_app))
    finally:
        patcher.stop()
    try:
        yield test_client
    finally:
        client_stack.close()


@pytest.fixture(scope="session")
def mock_assistant(mock_searcher, use_real_services):
    """Mock or real Assistant instance.

    Session-scoped for performance.

    Returns:
        Assistant instance.
    """
    if use_real_services:
        assistant = Assistant(
            openai_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
            model=os.getenv("OPENAI_MODEL"),
            searcher=mock_searcher,
        )
    else:
        assistant = Assistant(
            openai_endpoint="https://test.openai.azure.com/",
            model="test-model",
            searcher=mock_searcher,
        )
    return assistant
