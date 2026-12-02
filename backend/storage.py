"""Azure Blob Storage implementation for storing conversation histories and knowledge search logs.

This provides a base class for blob storage operations and specialized classes for different data types.
"""

import contextlib
import json
import logging
import os
import threading
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import plotly.io
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.data.tables import TableClient
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

from .azure_ai import get_credential

logger = logging.getLogger(__name__)

from . import searching, version  # noqa: E402
from .conversation import ChatEntry, ConversationHistory  # noqa: E402

# Admin dashboards scan entire tables. Cache the scan briefly so navigating
# between admin pages does not rescan Table Storage on every request. Mutations
# through this process invalidate the cache immediately.
_ADMIN_SCAN_CACHE_SECONDS = 30


def _cached_admin_scan(
    cache: dict[str, tuple[float, list[dict]]],
    lock: threading.Lock,
    key: str,
    loader,
) -> list[dict]:
    """Return a cached admin scan, or run and cache the loader.

    Parameters:
        cache: Per-store cache mapping keys to expiry and rows.
        lock: Lock protecting the cache.
        key: Cache key.
        loader: Zero-argument callable returning rows.

    Returns:
        list[dict]: Cached or freshly loaded rows.
    """
    now = time.monotonic()
    with lock:
        hit = cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    rows = loader()
    with lock:
        cache[key] = (now + _ADMIN_SCAN_CACHE_SECONDS, rows)
    return rows


def _copy_rows(rows: list[dict]) -> list[dict]:
    """Return shallow copies so callers cannot mutate cached rows.

    Parameters:
        rows: Cached rows.

    Returns:
        list[dict]: Copied rows.
    """
    return [dict(row) for row in rows]


def warn_if_shared_key_configured() -> None:
    """Warn when obsolete shared-key storage settings are still present."""
    if os.getenv("AZURE_STORAGE_ACCOUNT_KEY") or os.getenv(
        "AZURE_STORAGE_CONNECTION_STRING",
    ):
        logger.warning(
            "AZURE_STORAGE_ACCOUNT_KEY/AZURE_STORAGE_CONNECTION_STRING are "
            "ignored: Azure Storage now requires managed identity / Microsoft "
            "Entra authentication. Remove these settings.",
        )


def get_storage_account_name() -> str:
    """Return the configured Azure Storage account name.

    Returns:
        str: Storage account name.

    Raises:
        ValueError: If AZURE_STORAGE_ACCOUNT_NAME is missing.
    """
    account_name = os.getenv("AZURE_STORAGE_ACCOUNT_NAME")
    if not account_name:
        msg = "AZURE_STORAGE_ACCOUNT_NAME must be set"
        raise ValueError(msg)
    return account_name


def get_storage_credential() -> DefaultAzureCredential:
    """Return a non-interactive Azure credential for managed-identity auth.

    Returns:
        DefaultAzureCredential: Credential for Azure Storage data-plane access.
    """
    return get_credential()


def get_table_endpoint() -> str:
    """Return the Azure Table endpoint for the configured account.

    Returns:
        str: Table service endpoint.
    """
    return f"https://{get_storage_account_name()}.table.core.windows.net"


def get_blob_endpoint() -> str:
    """Return the Azure Blob endpoint for the configured account.

    Returns:
        str: Blob service endpoint.
    """
    return f"https://{get_storage_account_name()}.blob.core.windows.net"


def build_blob_service_client() -> BlobServiceClient:
    """Build a BlobServiceClient using Microsoft Entra / managed identity.

    Returns:
        BlobServiceClient: Configured Blob service client.
    """
    return BlobServiceClient(
        account_url=get_blob_endpoint(),
        credential=get_storage_credential(),
    )


class BaseBlobStore(ABC):
    """Base class for Azure Blob Storage operations.

    Provides common functionality for storing and retrieving JSON data as blobs.
    """

    def __init__(
        self,
        blob_service_client: BlobServiceClient,
        container_name: str,
    ):
        """Initialize the Blob Storage client.

        Args:
            blob_service_client: Authenticated BlobServiceClient using Microsoft
                Entra / managed identity.
            container_name: Name of the container to store blobs
        """
        self.container_name = container_name
        self.blob_client = blob_service_client

        # Create container if it doesn't exist
        self._setup_container()

    def _setup_container(self):
        """Create blob container if it doesn't exist."""
        self.container_client = self.blob_client.get_container_client(
            self.container_name,
        )

        # Create container if it doesn't exist
        if not self.container_client.exists():
            self.container_client.create_container()

    @abstractmethod
    def _get_blob_name(self, *args, **kwargs) -> str:
        """Generate blob name for the specific data type. Must be implemented by subclasses."""

    def store_blob(
        self,
        blob_name: str,
        data: dict | list,
        content_type: str = "application/json",
    ) -> str | None:
        """Store data as a JSON blob.

        Args:
            blob_name: Name/path for the blob
            data: Data to store (will be JSON serialized)
            content_type: MIME type for the blob content

        Returns:
            Blob name/path for the stored data
        """
        if not data:
            return None

        # Convert data to JSON
        json_data = json.dumps(data, ensure_ascii=False, indent=None)

        # Upload to blob storage
        blob_client = self.container_client.get_blob_client(blob_name)
        blob_client.upload_blob(
            json_data,
            content_type=content_type,
            overwrite=True,
            encoding="utf-8",
        )

        return blob_name

    def retrieve_blob(self, blob_name: str) -> dict | list | None:
        """Retrieve data from blob storage.

        Args:
            blob_name: Name/path of the blob to retrieve

        Returns:
            Parsed JSON data or None if not found
        """
        blob_client = self.container_client.get_blob_client(blob_name)

        if not blob_client.exists():
            return None

        # Download blob content
        blob_data = blob_client.download_blob()
        json_content = blob_data.readall().decode("utf-8")

        # Parse JSON
        return json.loads(json_content)

    def delete_blob(self, blob_name: str) -> bool:
        """Delete a blob.

        Args:
            blob_name: Name/path of the blob to delete

        Returns:
            True if successful, False otherwise
        """
        blob_client = self.container_client.get_blob_client(blob_name)
        if not blob_client.exists():
            return False
        blob_client.delete_blob()
        return True


class ConversationBlobStore(BaseBlobStore):
    """Handles conversation storage using Azure Blob Storage for JSON data.

    Inherits from BaseBlobStore for common blob operations.
    """

    @staticmethod
    def _get_blob_name(username: str, conversation_id: str) -> str:
        """Generate blob name for a conversation.

        Returns:
            str: Blob name for conversation.
        """
        return f"{username}/{conversation_id}.json"

    def store_conversation_blob(
        self,
        username: str,
        conversation_id: str,
        history: list[dict],
    ) -> str | None:
        """Store conversation history as a JSON blob.

        Args:
            username: Username of the conversation owner
            conversation_id: Unique identifier for the conversation
            history: List of conversation messages

        Returns:
            Blob name/path for the stored conversation or None if failed
        """
        if not history:
            return None

        blob_name = self._get_blob_name(username, conversation_id)
        return self.store_blob(blob_name, history)

    def retrieve_conversation_blob(
        self,
        username: str,
        conversation_id: str,
    ) -> list[dict] | None:
        """Retrieve conversation history from blob storage.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to retrieve

        Returns:
            List of conversation messages or None if not found
        """
        blob_name = self._get_blob_name(username, conversation_id)
        data = self.retrieve_blob(blob_name)
        # Ensure we return the correct type - conversations should be lists
        if isinstance(data, list):
            return data
        return None

    def delete_conversation_blob(self, username: str, conversation_id: str) -> bool:
        """Delete a conversation blob.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to delete

        Returns:
            True if successful, False otherwise
        """
        blob_name = self._get_blob_name(username, conversation_id)
        return self.delete_blob(blob_name)


class KnowledgeSearchBlobStore(BaseBlobStore):
    """Handles knowledge search log storage using Azure Blob Storage for detailed search data.

    Stores comprehensive search results and parameters that exceed Table Storage limits.
    """

    @staticmethod
    def _get_blob_name(username: str, search_id: str) -> str:
        """Generate blob name for a knowledge search log.

        Returns:
            str: Blob name for knowledge search.
        """
        return f"{username}/{search_id}.json"

    def store_search_blob(
        self,
        username: str,
        search_id: str,
        search_data: dict,
    ) -> str | None:
        """Store knowledge search data as a JSON blob.

        Args:
            username: Username of the search owner
            search_id: Unique identifier for the search
            search_data: Complete search data including results, settings, and metadata

        Returns:
            Blob name/path for the stored search data or None if failed
        """
        if not search_data:
            return None

        blob_name = self._get_blob_name(username, search_id)
        return self.store_blob(blob_name, search_data)

    def retrieve_search_blob(
        self,
        username: str,
        search_id: str,
    ) -> dict | list | None:
        """Retrieve knowledge search data from blob storage.

        Args:
            username: Username of the search owner
            search_id: ID of the search to retrieve

        Returns:
            Search data dictionary or None if not found
        """
        blob_name = self._get_blob_name(username, search_id)
        return self.retrieve_blob(blob_name)

    def delete_search_blob(self, username: str, search_id: str) -> bool:
        """Delete a knowledge search blob.

        Args:
            username: Username of the search owner
            search_id: ID of the search to delete

        Returns:
            True if successful, False otherwise
        """
        blob_name = self._get_blob_name(username, search_id)
        return self.delete_blob(blob_name)


def _user_message_count(history: ConversationHistory | list[dict]) -> int:
    """Return the number of user messages in a conversation payload.

    Args:
        history: Conversation history or stored messages.

    Returns:
        int: Count of user-role entries.
    """
    if isinstance(history, ConversationHistory):
        return history.user_message_count
    count = 0
    for item in history:
        try:
            entry = ChatEntry.from_storage(item)
        except (TypeError, ValueError):
            continue
        if entry.role == "user":
            count += 1
    return count


def _parse_stored_timestamp(value: Any) -> datetime | None:
    """Parse a stored timestamp without failing the surrounding list query.

    Table Storage rows written by older versions can have missing or malformed
    timestamps. A bad row should sort to the bottom, not break the whole list.

    Args:
        value: Stored datetime or timestamp string.

    Returns:
        datetime | None: Aware UTC datetime, or None when the value is invalid.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:  # noqa: PERF203 - a few known formats only
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _timestamp_sort_key(value: Any) -> datetime:
    """Return a sortable UTC datetime for a possibly malformed stored value."""
    return _parse_stored_timestamp(value) or datetime.min.replace(tzinfo=timezone.utc)


class ConversationMetadataStore:
    """Handles conversation metadata storage in Table Storage.

    This works alongside the blob storage for complete conversation management.
    """

    def __init__(self, table_client: TableClient, blob_store: ConversationBlobStore):
        """Initialize with existing table client and blob store.

        Args:
            table_client: Azure Table Storage client (reuse existing)
            blob_store: ConversationBlobStore instance
        """
        self.table_client = table_client
        self.blob_store = blob_store
        self._scan_cache: dict[str, tuple[float, list[dict]]] = {}
        self._scan_cache_lock = threading.Lock()

    def _invalidate_scan_cache(self) -> None:
        """Drop cached admin scans after a write."""
        with self._scan_cache_lock:
            self._scan_cache.clear()

    def create_or_update_conversation(
        self,
        username: str,
        conversation_id: str,
        db_version: int,
        history: ConversationHistory | list[dict],
        conversation_title: str | None = None,
    ) -> bool:
        """Store conversation: blob for JSON data, Table Storage for metadata.

        Args:
            username: Username of the conversation owner
            conversation_id: Unique identifier for the conversation
            db_version: Version of the database
            history: List of conversation messages
            conversation_title: Title for the conversation

        Returns:
            True if successful, False otherwise
        """
        if not history:
            return False

        # 1. Store conversation JSON in blob storage
        payload = (
            history.to_storage()
            if isinstance(history, ConversationHistory)
            else history
        )
        blob_name = self.blob_store.store_conversation_blob(
            username,
            conversation_id,
            payload,
        )
        if not blob_name:
            return False

        # 2. Store metadata in Table Storage
        now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        # Check if conversation already exists to preserve created_at
        existing_entity = None
        with contextlib.suppress(Exception):
            # Get entity if it exists
            existing_entity = self.table_client.get_entity(
                partition_key=username,
                row_key=conversation_id,
            )

        entity = {
            "PartitionKey": username,
            "RowKey": conversation_id,
            "conversation_title": conversation_title or "Untitled Conversation",
            "blob_name": blob_name,
            "message_count": len(history),
            "user_message_count": _user_message_count(history),
            "last_updated": now,
            "created_at": existing_entity.get("created_at", now)
            if existing_entity
            else now,
            "app_version": version.get_display_version(),
            "db_version": db_version,
            "deleted": False,
        }

        # Upsert the entity (create or update)
        self.table_client.upsert_entity(entity=entity)
        self._invalidate_scan_cache()

        return True

    def get_user_conversations_metadata(self, username: str) -> list[dict]:
        """Retrieve only conversation metadata for a user (no full message history).

        Args:
            username: Username to retrieve conversations for

        Returns:
            List of conversation metadata without full message history
        """
        # Get metadata from Table Storage only
        entities = self.table_client.query_entities(
            query_filter="PartitionKey eq @username and deleted ne true",
            parameters={"username": username},
        )

        conversations = [
            {
                "conversation_title": entity.get("conversation_title"),
                "id": entity.get("RowKey"),
                "last_updated": entity.get("last_updated"),
                "created_at": entity.get("created_at"),
                "message_count": entity.get("message_count", 0),
                "user_message_count": entity.get("user_message_count"),
                "blob_name": entity.get("blob_name"),
                "app_version": entity.get("app_version"),
            }
            for entity in entities
        ]

        # Sort by last updated; malformed rows are kept and sorted last.
        conversations.sort(
            key=lambda x: _timestamp_sort_key(x.get("last_updated")),
            reverse=True,
        )

        return conversations

    def load_single_conversation(
        self,
        username: str,
        conversation_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict | None:
        """Load a single conversation with full message history.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to load
            include_deleted: Whether soft-deleted conversations may be loaded

        Returns:
            Dictionary with conversation data including full message history, or None if not found
        """
        # Get metadata from Table Storage
        try:
            entity = self.table_client.get_entity(
                partition_key=username,
                row_key=conversation_id,
            )

            # Get full conversation history from blob storage
            history = self.blob_store.retrieve_conversation_blob(
                username,
                conversation_id,
            )
        except ResourceNotFoundError:
            return None
        if history is None:
            return None

        if entity.get("deleted", False) and not include_deleted:
            return None

        return {
            "conversation_title": entity.get("conversation_title"),
            "messages": history,
            "id": conversation_id,
            "username": username,
            "last_updated": entity.get("last_updated"),
            "created_at": entity.get("created_at"),
            "message_count": entity.get("message_count", len(history)),
            "user_message_count": entity.get("user_message_count"),
            "app_version": entity.get("app_version"),
            "db_version": entity.get("db_version"),
            "deleted": bool(entity.get("deleted", False)),
            "deleted_at": entity.get("deleted_at", ""),
        }

    def list_all_conversations(
        self,
        *,
        include_deleted: bool = False,
    ) -> list[dict]:
        """List conversation metadata across all users.

        Table Storage is scanned once. This is intended for the internal admin
        console, where the number of conversations is modest.

        Args:
            include_deleted: Whether soft-deleted conversations are included.

        Returns:
            list[dict]: Conversation metadata, newest first.
        """
        records = _cached_admin_scan(
            self._scan_cache,
            self._scan_cache_lock,
            "all_conversations",
            self._load_all_conversations,
        )
        if include_deleted:
            return _copy_rows(records)
        return _copy_rows([record for record in records if not record["deleted"]])

    def _load_all_conversations(self) -> list[dict]:
        """Scan every conversation metadata row.

        Returns:
            list[dict]: Conversation metadata, newest first.
        """
        entities = list(
            self.table_client.query_entities(
                "PartitionKey ne ''",
                select=[
                    "PartitionKey",
                    "RowKey",
                    "conversation_title",
                    "message_count",
                    "user_message_count",
                    "created_at",
                    "last_updated",
                    "deleted",
                    "deleted_at",
                    "blob_name",
                    "app_version",
                    "db_version",
                ],
            ),
        )
        records: list[dict] = []
        for entity in entities:
            username = str(entity.get("PartitionKey", ""))
            conversation_id = str(entity.get("RowKey", ""))
            records.append(
                {
                    "username": username,
                    "id": conversation_id,
                    "conversation_title": entity.get(
                        "conversation_title",
                        "Untitled Conversation",
                    ),
                    "message_count": int(entity.get("message_count") or 0),
                    "user_message_count": int(
                        entity.get("user_message_count") or 0,
                    ),
                    "created_at": entity.get("created_at", ""),
                    "last_updated": entity.get("last_updated", ""),
                    "deleted": bool(entity.get("deleted", False)),
                    "deleted_at": entity.get("deleted_at", ""),
                    "blob_name": entity.get("blob_name")
                    or f"{username}/{conversation_id}.json",
                    "app_version": entity.get("app_version", ""),
                    "db_version": entity.get("db_version", ""),
                },
            )

        records.sort(
            key=lambda record: _timestamp_sort_key(record.get("last_updated")),
            reverse=True,
        )
        return records

    def restore_conversation(self, username: str, conversation_id: str) -> bool:
        """Restore a soft-deleted conversation.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation.

        Returns:
            bool: True when the conversation was restored.
        """
        try:
            entity = self.table_client.get_entity(
                partition_key=username,
                row_key=conversation_id,
            )
        except ResourceNotFoundError:
            logger.warning(
                "Conversation %s not found for user %s",
                conversation_id,
                username,
            )
            return False

        entity["deleted"] = False
        entity["deleted_at"] = ""
        try:
            self.table_client.update_entity(entity)
        except HttpResponseError:
            logger.exception(
                "Error restoring conversation %s for user %s",
                conversation_id,
                username,
            )
            return False
        self._invalidate_scan_cache()
        return True

    def purge_conversation(self, username: str, conversation_id: str) -> bool:
        """Permanently remove a conversation's blob and metadata row.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation.

        Returns:
            bool: True when the metadata row was removed.
        """
        try:
            self.table_client.delete_entity(
                partition_key=username,
                row_key=conversation_id,
            )
        except ResourceNotFoundError:
            return False
        except HttpResponseError:
            logger.exception(
                "Error purging conversation %s for user %s",
                conversation_id,
                username,
            )
            return False
        if not self.blob_store.delete_conversation_blob(username, conversation_id):
            logger.warning(
                "Conversation %s for user %s was removed from metadata but its "
                "blob was missing or could not be deleted",
                conversation_id,
                username,
            )
        self._invalidate_scan_cache()
        return True

    def delete_conversation(self, username: str, conversation_id: str) -> bool:
        """Marks a conversation as deleted in the metadata. The blob data is kept.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to mark as deleted

        Returns:
            True if successful, False otherwise
        """
        try:
            entity = self.table_client.get_entity(
                partition_key=username,
                row_key=conversation_id,
            )
        except ResourceNotFoundError:
            logger.warning(
                "Conversation %s not found for user %s",
                conversation_id,
                username,
            )
            return False
        else:
            entity["deleted"] = True
            entity["deleted_at"] = datetime.now(tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S",
            )
            try:
                self.table_client.update_entity(entity)
            except HttpResponseError:
                logger.exception(
                    "Error marking conversation %s as deleted for user %s",
                    conversation_id,
                    username,
                )
                return False
            self._invalidate_scan_cache()
            return True


class KnowledgeSearchMetadataStore:
    """Handles knowledge search metadata storage in Table Storage.

    Works alongside KnowledgeSearchBlobStore for complete search log management.
    """

    def __init__(self, table_client: TableClient, blob_store: KnowledgeSearchBlobStore):
        """Initialize with existing table client and blob store.

        Args:
            table_client: Azure Table Storage client (reuse existing)
            blob_store: KnowledgeSearchBlobStore instance
        """
        self.table_client = table_client
        self.blob_store = blob_store
        self._scan_cache: dict[str, tuple[float, list[dict]]] = {}
        self._scan_cache_lock = threading.Lock()

    def _invalidate_scan_cache(self) -> None:
        """Drop cached admin scans after a write."""
        with self._scan_cache_lock:
            self._scan_cache.clear()

    def store_search_log(  # noqa: PLR0913, PLR0917
        self,
        username: str,
        search_id: str,
        search_settings: searching.SearchParams | None,
        relevance: float,
        results_info: dict | None,
        results: pd.DataFrame | None,
        plots: dict | None,
        download_dict: dict | None,
        message: str,
        error_info: dict | None = None,
    ) -> bool:
        """Store knowledge search: blob for detailed data, Table Storage for metadata.

        Failed searches may not have search settings, results, plots, or a
        downloadable result set. They must still produce a metadata row and a
        blob so the admin error view can see them.

        Args:
            username (str): Username of the search owner
            search_id (str): Unique identifier for the search
            search_settings (searching.SearchParams | None): Search parameters
            relevance (float): Relevance score for the search
            results_info (dict | None): Information about search results
            results (pd.DataFrame | None): DataFrame with detailed results
            plots (dict | None): Plotly figures for search analytics
            download_dict (dict | None): Data for download/export
            message (str): Search result message
            error_info (dict | None): Error information if search failed

        Returns:
            True if successful, False otherwise
        """
        # convert each plot to json serializable format
        plots_serializable = {
            key: plot.to_json() if plot is not None else None
            for key, plot in (plots or {}).items()
        }

        download_payload = download_dict or {}
        settings = download_payload.get("settings") or search_settings
        if isinstance(settings, searching.SearchParams):
            settings_payload = settings._asdict()
        elif isinstance(settings, dict):
            settings_payload = settings
        else:
            settings_payload = None

        download_results = download_payload.get("results")
        if isinstance(download_results, pd.DataFrame):
            download_results_payload = download_results.to_dict(orient="records")
        elif download_results is not None:
            download_results_payload = download_results
        else:
            download_results_payload = []

        search_start_time = download_payload.get("search_start_time")
        search_start_time_payload = (
            search_start_time.isoformat()
            if isinstance(search_start_time, datetime)
            else search_start_time
        )

        download_dict_serializable = {
            "settings": settings_payload,
            "results": download_results_payload,
            "search_start_time": search_start_time_payload,
            "username": download_payload.get("username", username),
        }

        blob_data = {
            "results": (
                results.to_dict(orient="records")
                if isinstance(results, pd.DataFrame)
                else []
            ),
            "plots": plots_serializable,
            "download_dict": download_dict_serializable,
            "message": message or "",
            "error": error_info or None,
        }

        # Store detailed data in blob storage
        blob_name = self.blob_store.store_search_blob(
            username,
            search_id,
            blob_data,
        )
        if not blob_name:
            return False

        # 2. Store lightweight metadata in Table Storage
        now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        results_info = results_info or {}
        entity = {
            "PartitionKey": username,
            "RowKey": search_id,
            "query": search_settings.query[:100] if search_settings else "",
            "search_type": (
                str(search_settings.search_type)
                if search_settings and search_settings.search_type
                else ""
            ),
            "year_range": str(search_settings.year_range) if search_settings else "",
            "document_types": (
                str(search_settings.document_type) if search_settings else ""
            ),
            "modes": str(search_settings.modes) if search_settings else "",
            "agencies": str(search_settings.agencies) if search_settings else "",
            "relevance_threshold": relevance,
            "total_results": results_info.get("total_results", 0),
            "relevant_results": results_info.get("relevant_results", 0),
            "has_error": error_info is not None,
            "error_message": str(error_info.get("error", ""))[:200]
            if error_info
            else "",
            "blob_name": blob_name,
            "search_timestamp": now,
            "created_at": now,
            "app_version": version.get_display_version(),
        }

        # Store metadata
        self.table_client.create_entity(entity=entity)
        self._invalidate_scan_cache()

        return True

    def get_user_search_history(
        self,
        username: str,
        limit: int | None = None,
    ) -> list[dict]:
        """Retrieve search history metadata for a user (without full detailed data).

        Args:
            username: Username to retrieve search history for
            limit: Optional limit on number of results

        Returns:
            List of search metadata without full detailed data
        """
        # Get metadata from Table Storage only
        entities = self.table_client.query_entities(
            query_filter="PartitionKey eq @username",
            parameters={"username": username},
        )

        searches = [
            {
                "search_id": entity.get("RowKey"),
                "query": entity.get("query"),
                "search_type": entity.get("search_type"),
                "total_results": entity.get("total_results", 0),
                "relevant_results": entity.get("relevant_results", 0),
                "has_error": entity.get("has_error", False),
                "error_message": entity.get("error_message"),
                "search_timestamp": entity.get("search_timestamp"),
                "created_at": entity.get("created_at"),
                "blob_name": entity.get("blob_name"),
                "app_version": entity.get("app_version"),
            }
            for entity in entities
        ]

        # Sort by search timestamp (most recent first); malformed rows sort last.
        searches.sort(
            key=lambda x: _timestamp_sort_key(
                x.get("search_timestamp") or x.get("created_at"),
            ),
            reverse=True,
        )

        # Apply limit if specified
        if limit:
            searches = searches[:limit]

        return searches

    def list_all_search_logs(self) -> list[dict]:
        """List search metadata across all users for the admin console.

        Table Storage is scanned once. This is intended for the internal admin
        console, where the number of searches is modest.

        Returns:
            list[dict]: Search metadata, newest first.
        """
        records = _cached_admin_scan(
            self._scan_cache,
            self._scan_cache_lock,
            "all_search_logs",
            self._load_all_search_logs,
        )
        return _copy_rows(records)

    def _load_all_search_logs(self) -> list[dict]:
        """Scan every search metadata row.

        Returns:
            list[dict]: Search metadata, newest first.
        """
        entities = list(
            self.table_client.query_entities(
                "PartitionKey ne ''",
                select=[
                    "PartitionKey",
                    "RowKey",
                    "query",
                    "search_type",
                    "total_results",
                    "relevant_results",
                    "has_error",
                    "error_message",
                    "search_timestamp",
                    "created_at",
                    "blob_name",
                    "app_version",
                ],
            ),
        )
        records: list[dict] = []
        for entity in entities:
            username = str(entity.get("PartitionKey", ""))
            records.append(
                {
                    "username": username,
                    "search_id": str(entity.get("RowKey", "")),
                    "query": entity.get("query", ""),
                    "search_type": entity.get("search_type", ""),
                    "total_results": int(entity.get("total_results") or 0),
                    "relevant_results": int(entity.get("relevant_results") or 0),
                    "has_error": bool(entity.get("has_error", False)),
                    "error_message": entity.get("error_message", ""),
                    "search_timestamp": entity.get("search_timestamp", ""),
                    "created_at": entity.get("created_at", ""),
                    "blob_name": entity.get("blob_name", ""),
                    "app_version": entity.get("app_version", ""),
                },
            )

        records.sort(
            key=lambda record: _timestamp_sort_key(
                record.get("search_timestamp") or record.get("created_at"),
            ),
            reverse=True,
        )
        return records

    def load_detailed_search(self, username: str, search_id: str) -> dict | None:
        """Load a single search with full detailed data from blob storage.

        Args:
            username: Username of the search owner
            search_id: ID of the search to load

        Returns:
            Dictionary with complete search data including detailed results, or None if not found
        """
        # Get metadata from Table Storage
        entity = self.table_client.get_entity(
            partition_key=username,
            row_key=search_id,
        )

        # Get full detailed data from blob storage
        results_dict = self.blob_store.retrieve_search_blob(username, search_id)

        if not isinstance(results_dict, dict):
            return None

        results_df = pd.DataFrame.from_dict(results_dict.get("results") or [])
        raw_download = results_dict.get("download_dict")
        download_dict = dict(raw_download) if isinstance(raw_download, dict) else {}

        raw_settings = download_dict.get("settings")
        if isinstance(raw_settings, dict):
            try:
                download_dict["settings"] = searching.SearchParams(**raw_settings)
            except (TypeError, ValueError):
                logger.warning("Invalid stored search settings for %s", search_id)
                download_dict["settings"] = None
        else:
            download_dict["settings"] = None

        raw_download_results = download_dict.get("results")
        download_dict["results"] = (
            pd.DataFrame.from_dict(raw_download_results)
            if isinstance(raw_download_results, list)
            else pd.DataFrame()
        )

        raw_start_time = download_dict.get("search_start_time")
        if isinstance(raw_start_time, str):
            try:
                download_dict["search_start_time"] = datetime.fromisoformat(
                    raw_start_time,
                )
            except ValueError:
                download_dict["search_start_time"] = None
        else:
            download_dict["search_start_time"] = raw_start_time
        download_dict.setdefault("username", username)

        message = results_dict.get("message", "")
        raw_plots = results_dict.get("plots")
        if not isinstance(raw_plots, dict):
            raw_plots = {}
        plots = {
            key: plotly.io.from_json(plot_dict) if plot_dict is not None else None
            for key, plot_dict in (raw_plots or {}).items()
        }
        logger.info(
            "Loaded detailed search %s: settings=%r",
            search_id,
            download_dict["settings"],
        )

        # Combine metadata and detailed data
        return {
            "search_id": search_id,
            "results": results_df,
            "plots": plots,
            "download_dict": download_dict,
            "message": message,
            **entity,
        }

    def delete_search_log(self, username: str, search_id: str) -> bool:
        """Delete both metadata and blob for a search log.

        Args:
            username: Username of the search owner
            search_id: ID of the search to delete

        Returns:
            True if successful, False otherwise
        """
        self.blob_store.delete_search_blob(username, search_id)

        # Delete metadata from table
        self.table_client.delete_entity(
            partition_key=username,
            row_key=search_id,
        )
        self._invalidate_scan_cache()

        return True
