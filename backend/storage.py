"""Azure Table and Blob Storage implementation for conversations and search logs.

Table Storage holds metadata and indexes; Blob Storage holds conversation
snapshots and search details. Blob adapters live in
:mod:`backend.blob_storage` and are re-exported here for compatibility.
"""

import contextlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import plotly.io
from azure.core import MatchConditions
from azure.core.exceptions import (
    HttpResponseError,
    ResourceExistsError,
    ResourceModifiedError,
    ResourceNotFoundError,
)
from azure.data.tables import TableClient
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

from . import searching, version
from .azure_ai import get_credential
from .conversation import (
    ChatEntry,
    ConversationHistory,
    legacy_entries_to_history,
    timestamp_sort_key,
)

logger = logging.getLogger(__name__)

# User-supplied IDs become Table row keys and Blob path segments.
_RECORD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_PARTITION_KEY_RE = re.compile(r"^[^/\\#?\x00-\x1f]{1,320}$")

# Admin dashboards scan entire tables. Cache the scan briefly so navigating
# between admin pages does not rescan Table Storage on every request.
_ADMIN_SCAN_CACHE_SECONDS = 30

__all__ = [
    "BaseBlobStore",
    "ConversationBlobStore",
    "ConversationMetadataStore",
    "KnowledgeSearchBlobStore",
    "KnowledgeSearchMetadataStore",
    "build_blob_service_client",
    "get_blob_endpoint",
    "get_storage_account_name",
    "get_storage_credential",
    "get_table_endpoint",
    "is_valid_partition_key",
    "is_valid_record_id",
    "search_blob_name",
    "snapshot_blob_name",
    "warn_if_shared_key_configured",
]


def is_valid_record_id(value: str | None) -> bool:
    """Return whether a value is safe to use as a Table/Blob record ID.

    Args:
        value: Candidate record ID.

    Returns:
        bool: True for 1-128 characters from ``A-Z a-z 0-9 . _ -``.
    """
    return isinstance(value, str) and bool(_RECORD_ID_RE.fullmatch(value))


def is_valid_partition_key(value: str | None) -> bool:
    """Return whether a value is safe to use as a Table partition key.

    Args:
        value: Candidate partition key (normally an email address).

    Returns:
        bool: True when the value has no characters Table Storage rejects.
    """
    return isinstance(value, str) and bool(_PARTITION_KEY_RE.fullmatch(value))


def _copy_rows(rows: list[dict]) -> list[dict]:
    """Return shallow copies so callers cannot mutate cached rows.

    Parameters:
        rows: Cached rows.

    Returns:
        list[dict]: Copied rows.
    """
    return [dict(row) for row in rows]


def get_table_endpoint() -> str:
    """Return the Azure Table endpoint for the configured account.

    Returns:
        str: Table service endpoint.
    """
    return f"https://{get_storage_account_name()}.table.core.windows.net"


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


def _record_blob_name(owner: str, record_id: str, suffix: str = "") -> str:
    """Build a blob name for an owner-scoped record.

    Args:
        owner: Partition key / owner identity.
        record_id: Record ID.
        suffix: Optional suffix before ``.json`` (for example ``.agui``).

    Returns:
        str: Blob name.
    """
    return f"{owner}/{record_id}{suffix}.json"


def snapshot_blob_name(owner: str, conversation_id: str) -> str:
    """Return the canonical AG-UI snapshot blob name.

    Returns:
        str: Blob name.
    """
    return _record_blob_name(owner, conversation_id, ".agui")


def search_blob_name(owner: str, search_id: str) -> str:
    """Return the knowledge-search detail blob name.

    Returns:
        str: Blob name.
    """
    return _record_blob_name(owner, search_id)


# Admin dashboards scan entire tables. Cache the scan briefly so navigating
# between admin pages does not rescan Table Storage on every request. Mutations
# through this process invalidate the cache immediately.
_ADMIN_SCAN_CACHE_SECONDS = 30


class BaseBlobStore:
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
        with contextlib.suppress(ResourceExistsError):
            self.container_client.create_container()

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
        if data is None:
            return None

        # Convert data to JSON
        json_data = json.dumps(data, ensure_ascii=False, indent=None, default=str)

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
        try:
            blob_data = blob_client.download_blob()
        except ResourceNotFoundError:
            return None
        return json.loads(blob_data.readall().decode("utf-8"))

    def delete_blob(self, blob_name: str) -> bool:
        """Delete a blob.

        Args:
            blob_name: Name/path of the blob to delete

        Returns:
            True if successful, False otherwise
        """
        blob_client = self.container_client.get_blob_client(blob_name)
        try:
            blob_client.delete_blob()
        except ResourceNotFoundError:
            return False
        return True


class ConversationBlobStore(BaseBlobStore):
    """Handles conversation snapshot storage using Azure Blob Storage.

    The conversation blob is the AG-UI thread snapshot; display history is
    derived from it on read.
    """

    def store_snapshot_blob(
        self,
        username: str,
        conversation_id: str,
        snapshot: dict,
    ) -> str | None:
        """Store the canonical AG-UI snapshot for a conversation.

        Args:
            username: Username of the conversation owner.
            conversation_id: Unique identifier for the conversation.
            snapshot: Raw AG-UI thread snapshot.

        Returns:
            Blob name/path for the stored snapshot, or None when empty.
        """
        if not snapshot:
            return None
        blob_name = snapshot_blob_name(username, conversation_id)
        return self.store_blob(blob_name, snapshot)

    def retrieve_snapshot_blob(
        self,
        username: str,
        conversation_id: str,
    ) -> dict | None:
        """Retrieve the canonical AG-UI snapshot for a conversation.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation to retrieve.

        Returns:
            dict | None: Snapshot when found and shaped correctly.
        """
        data = self.retrieve_blob(
            snapshot_blob_name(username, conversation_id),
        )
        return data if isinstance(data, dict) else None

    def delete_snapshot_blob(self, username: str, conversation_id: str) -> bool:
        """Delete the canonical AG-UI snapshot for a conversation.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation to delete.

        Returns:
            True if the snapshot existed and was deleted.
        """
        return self.delete_blob(
            snapshot_blob_name(username, conversation_id),
        )


class KnowledgeSearchBlobStore(BaseBlobStore):
    """Handles knowledge search log storage using Azure Blob Storage for detailed search data.

    Stores comprehensive search results and parameters that exceed Table Storage limits.
    """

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

        blob_name = search_blob_name(username, search_id)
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
        blob_name = search_blob_name(username, search_id)
        return self.retrieve_blob(blob_name)

    def delete_search_blob(self, username: str, search_id: str) -> bool:
        """Delete a knowledge search blob.

        Args:
            username: Username of the search owner
            search_id: ID of the search to delete

        Returns:
            True if successful, False otherwise
        """
        blob_name = search_blob_name(username, search_id)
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


class _CachedTableStore:
    """Table-backed store with a short-lived admin scan cache."""

    def __init__(self, table_client: TableClient):
        """Store the Table client and create the scan cache.

        Args:
            table_client: Azure Table Storage client.
        """
        self.table_client = table_client
        self._scan_cache: dict[str, tuple[float, list[dict]]] = {}
        self._scan_cache_lock = threading.Lock()

    def _invalidate_scan_cache(self) -> None:
        """Drop cached admin scans after a write."""
        with self._scan_cache_lock:
            self._scan_cache.clear()

    def _cached_scan(self, key: str, loader) -> list[dict]:
        """Return a cached admin scan, loading it when needed.

        Args:
            key: Cache key.
            loader: Zero-argument callable returning rows.

        Returns:
            list[dict]: Cached or freshly loaded rows.
        """
        now = time.monotonic()
        with self._scan_cache_lock:
            hit = self._scan_cache.get(key)
            if hit is not None and hit[0] > now:
                return hit[1]
        rows = loader()
        with self._scan_cache_lock:
            self._scan_cache[key] = (now + _ADMIN_SCAN_CACHE_SECONDS, rows)
        return rows

    def _get_entity(self, partition_key: str, row_key: str) -> dict | None:
        """Return one Table entity, or None when it does not exist.

        Args:
            partition_key: Table partition key.
            row_key: Table row key.

        Returns:
            dict | None: Entity, or None when missing.
        """
        try:
            return self.table_client.get_entity(
                partition_key=partition_key,
                row_key=row_key,
            )
        except ResourceNotFoundError:
            return None


def _conversation_record(entity: dict) -> dict:
    """Map a Table entity to the admin conversation record shape.

    Args:
        entity: Conversation metadata entity.

    Returns:
        dict: Normalised conversation metadata.
    """
    username = str(entity.get("PartitionKey", ""))
    conversation_id = str(entity.get("RowKey", ""))
    return {
        "username": username,
        "id": conversation_id,
        "conversation_title": entity.get(
            "conversation_title",
            "Untitled Conversation",
        ),
        "title_user_message_count": int(
            entity.get("title_user_message_count") or 0,
        ),
        "message_count": int(entity.get("message_count") or 0),
        "user_message_count": int(entity.get("user_message_count") or 0),
        "created_at": entity.get("created_at", ""),
        "last_updated": entity.get("last_updated", ""),
        "deleted": bool(entity.get("deleted")),
        "deleted_at": entity.get("deleted_at", ""),
        "blob_name": entity.get("blob_name")
        or snapshot_blob_name(username, conversation_id),
        "environment": entity.get("environment", ""),
        "app_version": entity.get("app_version", ""),
        "db_version": entity.get("db_version", ""),
        "last_run_status": entity.get("last_run_status", ""),
        "last_error": entity.get("last_error", ""),
        "last_error_at": entity.get("last_error_at", ""),
    }


def _search_record(entity: dict) -> dict:
    """Map a Table entity to the saved-search record shape.

    Args:
        entity: Search metadata entity.

    Returns:
        dict: Normalised search metadata.
    """
    return {
        "search_id": str(entity.get("RowKey", "")),
        "query": entity.get("query", ""),
        "search_type": entity.get("search_type", ""),
        "total_results": int(entity.get("total_results") or 0),
        "relevant_results": int(entity.get("relevant_results") or 0),
        "has_error": bool(entity.get("has_error")),
        "error_message": entity.get("error_message", ""),
        "search_timestamp": entity.get("search_timestamp", ""),
        "created_at": entity.get("created_at", ""),
        "blob_name": entity.get("blob_name", ""),
        "app_version": entity.get("app_version", ""),
    }


class ConversationMetadataStore(_CachedTableStore):
    """Handles conversation metadata storage in Table Storage.

    This works alongside the blob storage for complete conversation management.
    """

    def __init__(self, table_client: TableClient, blob_store: ConversationBlobStore):
        """Initialize with existing table client and blob store.

        Args:
            table_client: Azure Table Storage client (reuse existing)
            blob_store: ConversationBlobStore instance
        """
        super().__init__(table_client)
        self.blob_store = blob_store

    def create_or_update_conversation(  # noqa: PLR0913, PLR0917
        self,
        username: str,
        conversation_id: str,
        db_version: int,
        history: ConversationHistory | list[dict],
        conversation_title: str | None = None,
        title_user_message_count: int | None = None,
    ) -> bool:
        """Store conversation metadata; the AG-UI store owns the blob.

        The canonical conversation blob is written by
        :class:`backend.agui_store.AzureAGUIThreadSnapshotStore` before this
        method is called. This method only maintains the Table Storage index
        and never writes a display transcript.

        Args:
            username: Username of the conversation owner
            conversation_id: Unique identifier for the conversation
            db_version: Version of the database
            history: Display history used to calculate counts
            conversation_title: Title for the conversation
            title_user_message_count: User-message count at the last AI title

        Returns:
            True if successful, False otherwise
        """
        if version.logs_disabled():
            logger.info("Conversation persistence disabled by NO_LOGS")
            return False
        if not history:
            return False

        # 1. Update the Table Storage index. The canonical AG-UI snapshot
        #    blob is written by the snapshot store.
        now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        # Check if conversation already exists to preserve created_at
        try:
            existing_entity = self._get_entity(username, conversation_id)
        except HttpResponseError:
            logger.exception(
                "Could not read conversation %s for user %s",
                conversation_id,
                username,
            )
            existing_entity = None

        existing_title_count = (
            int(existing_entity.get("title_user_message_count") or 0)
            if existing_entity
            else 0
        )
        if existing_entity and existing_entity.get("deleted"):
            logger.warning(
                "Refusing to update deleted conversation %s for user %s",
                conversation_id,
                username,
            )
            return False
        existing_etag = (
            existing_entity.get("etag") if isinstance(existing_entity, dict) else None
        )
        entity = {
            "PartitionKey": username,
            "RowKey": conversation_id,
            "conversation_title": conversation_title or "Untitled Conversation",
            "title_user_message_count": (
                int(title_user_message_count)
                if title_user_message_count is not None
                else existing_title_count
            ),
            "blob_name": snapshot_blob_name(
                username,
                conversation_id,
            ),
            "message_count": len(history),
            "user_message_count": _user_message_count(history),
            "last_updated": now,
            "created_at": existing_entity.get("created_at", now)
            if existing_entity
            else now,
            "environment": version.get_environment(),
            "app_version": version.get_display_version(),
            "db_version": db_version,
            "deleted": False,
            "last_run_status": "ok",
            "last_error": "",
            "last_error_at": "",
        }

        # Upsert the entity. When the row already exists, require its ETag to
        # be unchanged: a concurrent delete (tombstone) or update must win
        # rather than being silently overwritten.
        try:
            if existing_etag:
                self.table_client.upsert_entity(
                    entity=entity,
                    etag=existing_etag,
                    match_condition=MatchConditions.IfNotModified,
                )
            else:
                self.table_client.upsert_entity(entity=entity)
        except ResourceModifiedError:
            logger.warning(
                "Conversation %s for user %s changed concurrently; refusing to overwrite",
                conversation_id,
                username,
            )
            return False
        self._invalidate_scan_cache()

        return True

    def record_run_error(
        self,
        username: str,
        conversation_id: str,
        error: str,
    ) -> bool:
        """Record the last failed assistant run on the conversation row.

        Only existing, non-deleted conversations are annotated. The message is
        truncated so the Table entity stays small.

        Args:
            username: Conversation owner.
            conversation_id: Conversation ID.
            error: Error message shown in the admin console.

        Returns:
            bool: True when the row was updated.
        """
        if version.logs_disabled():
            return False
        entity = self._get_entity(username, conversation_id)
        if entity is None or entity.get("deleted"):
            logger.warning(
                "Cannot record run error for missing/deleted conversation %s/%s",
                username,
                conversation_id,
            )
            return False
        now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        entity["last_run_status"] = "error"
        entity["last_error"] = str(error or "")[:1000]
        entity["last_error_at"] = now
        entity["last_updated"] = now
        try:
            self.table_client.update_entity(entity)
        except HttpResponseError:
            logger.exception(
                "Error recording run error for conversation %s for user %s",
                conversation_id,
                username,
            )
            return False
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
            key=lambda x: timestamp_sort_key(x.get("last_updated")),
            reverse=True,
        )

        return conversations

    def get_conversation_metadata(
        self,
        username: str,
        conversation_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict | None:
        """Load only a conversation's Table Storage metadata row.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation.
            include_deleted: Whether a soft-deleted row may be returned.

        Returns:
            dict | None: Metadata, or None when missing or excluded.
        """
        entity = self._get_entity(username, conversation_id)
        if entity is None:
            return None
        record = _conversation_record(entity)
        if record["deleted"] and not include_deleted:
            return None
        return record

    def load_single_conversation(
        self,
        username: str,
        conversation_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict | None:
        """Load a conversation and derive its display transcript.

        The canonical AG-UI snapshot is the only content source.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to load
            include_deleted: Whether soft-deleted conversations may be loaded

        Returns:
            Dictionary with conversation data including full message history, or None if not found
        """
        metadata = self.get_conversation_metadata(
            username,
            conversation_id,
            include_deleted=include_deleted,
        )
        if metadata is None:
            return None

        snapshot = self.blob_store.retrieve_snapshot_blob(
            username,
            conversation_id,
        )
        try:  # noqa: PLW0717
            if isinstance(snapshot, dict) and isinstance(
                snapshot.get("messages"),
                list,
            ):
                # Imported lazily to avoid a storage <-> agui_store import cycle.
                from backend.agui_store import (  # noqa: PLC0415
                    agui_messages_to_history,
                )

                messages = agui_messages_to_history(
                    snapshot["messages"],
                ).to_storage()
            else:
                legacy_entries = self._retrieve_legacy_entries(
                    metadata,
                    username,
                    conversation_id,
                )
                if legacy_entries is None:
                    return None
                messages = legacy_entries_to_history(legacy_entries).to_storage()
        except (TypeError, ValueError):
            logger.exception(
                "Could not derive display history from conversation blob %s/%s",
                username,
                conversation_id,
            )
            return None

        metadata["messages"] = messages
        if not metadata.get("message_count"):
            metadata["message_count"] = len(messages)
        return metadata

    def _retrieve_legacy_entries(
        self,
        metadata: dict[str, Any],
        username: str,
        conversation_id: str,
    ) -> list[Any] | None:
        """Read a pre-AG-UI flat-list conversation blob when present.

        Args:
            metadata: Conversation metadata row.
            username: Conversation owner.
            conversation_id: Conversation ID.

        Returns:
            list[Any] | None: Legacy entries, or None when no legacy blob exists.
        """
        candidates: list[str] = []
        blob_name = metadata.get("blob_name")
        if (
            isinstance(blob_name, str)
            and blob_name
            and not blob_name.endswith(".agui.json")
        ):
            candidates.append(blob_name)
        legacy_name = _record_blob_name(username, conversation_id)
        if legacy_name not in candidates:
            candidates.append(legacy_name)

        for name in candidates:
            try:
                raw = self.blob_store.retrieve_blob(name)
            except Exception:
                logger.exception(
                    "Could not read legacy conversation blob %s for %s",
                    name,
                    username,
                )
                continue
            if isinstance(raw, list):
                return raw
            if isinstance(raw, dict) and isinstance(raw.get("messages"), list):
                return raw["messages"]
        return None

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
        records = self._cached_scan(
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
                    "title_user_message_count",
                    "message_count",
                    "user_message_count",
                    "created_at",
                    "last_updated",
                    "deleted",
                    "deleted_at",
                    "blob_name",
                    "environment",
                    "app_version",
                    "db_version",
                ],
            ),
        )
        records = [_conversation_record(entity) for entity in entities]
        records.sort(
            key=lambda record: timestamp_sort_key(record.get("last_updated")),
            reverse=True,
        )
        return records

    def _set_deleted(
        self,
        username: str,
        conversation_id: str,
        *,
        deleted: bool,
    ) -> bool:
        """Set or clear the soft-delete tombstone.

        Args:
            username: Conversation owner.
            conversation_id: Conversation ID.
            deleted: True to soft-delete, False to restore.

        Returns:
            bool: True when the row was updated.
        """
        entity = self._get_entity(username, conversation_id)
        if entity is None:
            logger.warning(
                "Conversation %s not found for user %s",
                conversation_id,
                username,
            )
            return False
        entity["deleted"] = deleted
        entity["deleted_at"] = (
            datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if deleted
            else ""
        )
        try:
            self.table_client.update_entity(entity)
        except HttpResponseError:
            logger.exception(
                "Error %s conversation %s for user %s",
                "deleting" if deleted else "restoring",
                conversation_id,
                username,
            )
            return False
        self._invalidate_scan_cache()
        return True

    def restore_conversation(self, username: str, conversation_id: str) -> bool:
        """Restore a soft-deleted conversation.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation.

        Returns:
            bool: True when the conversation was restored.
        """
        return self._set_deleted(username, conversation_id, deleted=False)

    def purge_conversation(self, username: str, conversation_id: str) -> bool:
        """Permanently remove a conversation's snapshot and metadata row.

        Args:
            username: Username of the conversation owner.
            conversation_id: ID of the conversation.

        Returns:
            bool: True when the metadata row or a conversation blob was removed.
        """
        snapshot_deleted = False
        try:
            snapshot_deleted = self.blob_store.delete_snapshot_blob(
                username,
                conversation_id,
            )
        except Exception:
            logger.exception(
                "Error deleting AG-UI snapshot %s for user %s",
                conversation_id,
                username,
            )
            # Keep the metadata row so the admin can retry the purge.
            return False

        table_state = "deleted"
        try:
            self.table_client.delete_entity(
                partition_key=username,
                row_key=conversation_id,
            )
        except ResourceNotFoundError:
            table_state = "missing"
        except HttpResponseError:
            logger.exception(
                "Error purging conversation %s for user %s",
                conversation_id,
                username,
            )
            table_state = "error"

        self._invalidate_scan_cache()
        if not snapshot_deleted:
            logger.warning(
                "Conversation %s for user %s had no snapshot to delete",
                conversation_id,
                username,
            )
        if table_state == "error":
            return False
        return table_state == "deleted" or snapshot_deleted

    def delete_conversation(self, username: str, conversation_id: str) -> bool:
        """Mark a conversation as deleted. The blob data is kept for restore.

        Args:
            username: Username of the conversation owner
            conversation_id: ID of the conversation to mark as deleted

        Returns:
            True if successful, False otherwise
        """
        return self._set_deleted(username, conversation_id, deleted=True)


class KnowledgeSearchMetadataStore(_CachedTableStore):
    """Handles knowledge search metadata storage in Table Storage.

    Works alongside KnowledgeSearchBlobStore for complete search log management.
    """

    def __init__(self, table_client: TableClient, blob_store: KnowledgeSearchBlobStore):
        """Initialize with existing table client and blob store.

        Args:
            table_client: Azure Table Storage client (reuse existing)
            blob_store: KnowledgeSearchBlobStore instance
        """
        super().__init__(table_client)
        self.blob_store = blob_store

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
        if version.logs_disabled():
            logger.info("Search log persistence disabled by NO_LOGS")
            return False

        # convert each plot to json serializable format
        plots_serializable = {
            key: plot.to_json() if plot is not None else None
            for key, plot in (plots or {}).items()
        }

        download_payload = download_dict or {}
        settings = download_payload.get("settings") or search_settings
        if isinstance(settings, searching.SearchParams):
            settings_payload = settings.as_dict()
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

        searches = [_search_record(entity) for entity in entities]

        # Sort by search timestamp (most recent first); malformed rows sort last.
        searches.sort(
            key=lambda x: timestamp_sort_key(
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
        records = self._cached_scan(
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
        records = [
            {
                "username": str(entity.get("PartitionKey", "")),
                **_search_record(entity),
            }
            for entity in entities
        ]
        records.sort(
            key=lambda record: timestamp_sort_key(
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
        entity = self._get_entity(username, search_id)
        if entity is None:
            return None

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
            True if the metadata row was deleted, False otherwise
        """
        self.blob_store.delete_search_blob(username, search_id)

        # Delete metadata from table
        try:
            self.table_client.delete_entity(
                partition_key=username,
                row_key=search_id,
            )
        except ResourceNotFoundError:
            return False
        except HttpResponseError:
            logger.exception(
                "Error deleting search log %s for user %s",
                search_id,
                username,
            )
            return False
        self._invalidate_scan_cache()

        return True
