# ruff: noqa: T201, TRY003, EM101, EM102, DOC201, DOC501, PLR0914
"""Prepare and apply the conversation-owner email migration.

The migration copies existing conversation/search blobs and Table entities
from display-name partition keys to email partition keys. It is dry-run by
default and requires an explicit mapping file.

Generate a mapping from Entra ID, for example:

    az ad user list --query '[].{displayName:displayName,email:mail,upn:userPrincipalName}' -o json

Then create ``owner-mapping.json``:

    {
      "James Thompson": "james.thompson@taic.org.nz"
    }

Run a dry run:

    uv run python workbench/migrate_conversation_owners.py \
        --mapping owner-mapping.json

Apply after verifying the dry run:

    uv run python workbench/migrate_conversation_owners.py \
        --mapping owner-mapping.json --apply

Do not run this until the email-only identity code is deployed to the target
environment.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import dotenv
from azure.core.exceptions import ResourceNotFoundError
from azure.data.tables import TableServiceClient
from azure.storage.blob import BlobServiceClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import storage

dotenv.load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SYSTEM_ENTITY_KEYS = {"Timestamp", "etag", "odata.metadata"}


def _email(value: str) -> str:
    """Validate and normalise an email address."""
    email = value.strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise ValueError(f"Invalid email address: {value!r}")
    return email


def _mapping() -> dict[str, str]:
    """Read the display-name to email mapping file from argv."""
    path = Path(ARGS.mapping)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("Mapping must be a JSON object")
    mapping: dict[str, str] = {}
    for name, email in data.items():
        if not isinstance(name, str) or not isinstance(email, str):
            raise SystemExit("Mapping keys and values must be strings")
        mapping[name.strip().casefold()] = _email(email)
    return mapping


def _entity_email(
    partition_key: str,
    mapping: dict[str, str],
    *,
    strict: bool,
) -> str | None:
    """Return the mapped email for an owner, or None when unmapped."""
    if "@" in partition_key:
        return _email(partition_key)
    email = mapping.get(partition_key.strip().casefold())
    if email:
        return email
    if strict:
        raise SystemExit(f"No email mapping for conversation owner: {partition_key!r}")
    return None


def _clean_entity(entity: dict[str, Any]) -> dict[str, Any]:
    """Remove Azure-managed fields before writing a copied entity."""
    return {
        key: value for key, value in entity.items() if key not in SYSTEM_ENTITY_KEYS
    }


def _copy_blob(
    container,
    old_name: str,
    new_name: str,
    *,
    apply: bool,
) -> None:
    """Copy one blob, preserving its payload."""
    source = container.get_blob_client(old_name)
    target = container.get_blob_client(new_name)
    if not source.exists():
        raise FileNotFoundError(f"Missing source blob: {old_name}")
    if not apply:
        return
    payload = source.download_blob().readall()
    target.upload_blob(payload, overwrite=True)
    source.delete_blob()


def _migrate_table(
    *,
    table,
    container,
    mapping: dict[str, str],
    apply: bool,
    strict: bool,
) -> Counter:
    """Migrate one table and its blobs.

    Returns:
        Counter: Summary counts.
    """
    summary: Counter = Counter()
    entities = list(table.query_entities("PartitionKey ne ''"))
    for entity in entities:
        old_owner = str(entity.get("PartitionKey", ""))
        row_key = str(entity.get("RowKey", ""))
        if "@" in old_owner:
            summary["already_email"] += 1
            continue
        new_owner = _entity_email(old_owner, mapping, strict=strict)
        if not new_owner:
            summary["unmapped"] += 1
            continue

        old_blob = str(
            entity.get("blob_name") or f"{old_owner}/{row_key}.json",
        )
        new_blob = f"{new_owner}/{row_key}.json"
        summary["planned"] += 1

        try:
            table.get_entity(partition_key=new_owner, row_key=row_key)
        except ResourceNotFoundError:
            pass
        else:
            summary["target_exists"] += 1
            continue

        if not apply:
            print(f"[dry-run] {old_owner!r} -> {new_owner}: {row_key}")
            continue

        try:
            _copy_blob(container, old_blob, new_blob, apply=apply)
        except FileNotFoundError as exc:
            print(f"[skip] {exc}")
            summary["missing_blob"] += 1
            continue

        new_entity = _clean_entity(entity)
        new_entity["PartitionKey"] = new_owner
        new_entity["blob_name"] = new_blob
        new_entity["owner_email"] = new_owner
        table.upsert_entity(entity=new_entity)
        table.delete_entity(partition_key=old_owner, row_key=row_key)
        summary["migrated"] += 1
        print(f"[migrated] {old_owner!r} -> {new_owner}: {row_key}")
    return summary


def _owners(table) -> Counter:
    """Return non-email partition keys and their entity counts."""
    owners: Counter = Counter()
    for entity in table.query_entities("PartitionKey ne ''"):
        owner = str(entity.get("PartitionKey", ""))
        if "@" not in owner:
            owners[owner] += 1
    return owners


def main() -> None:
    """Run the migration or print the current owner list."""
    account = os.getenv("AZURE_STORAGE_ACCOUNT_NAME")
    conversation_table_name = os.getenv("CONVERSATION_METADATA_TABLE_NAME")
    conversation_container_name = os.getenv("CONVERSATION_CONTAINER_NAME")
    search_table_name = os.getenv("KNOWLEDGE_SEARCH_LOGS_TABLE_NAME")
    search_container_name = os.getenv("KNOWLEDGE_SEARCH_CONTAINER_NAME")
    if not all(
        (
            account,
            conversation_table_name,
            conversation_container_name,
            search_table_name,
            search_container_name,
        ),
    ):
        raise SystemExit("Storage environment variables are incomplete")

    credential = storage.get_storage_credential()
    table_service = TableServiceClient(
        endpoint=storage.get_table_endpoint(),
        credential=credential,
    )
    conversations_table = table_service.get_table_client(conversation_table_name)
    searches_table = table_service.get_table_client(search_table_name)
    blob_service = BlobServiceClient(
        account_url=f"https://{account}.blob.core.windows.net",
        credential=credential,
    )
    conversations_container = blob_service.get_container_client(
        conversation_container_name,
    )
    searches_container = blob_service.get_container_client(search_container_name)

    if ARGS.list_owners:
        print("Conversation owners:")
        for owner, count in _owners(conversations_table).most_common():
            print(f"  {owner!r}: {count}")
        print("\nSearch owners:")
        for owner, count in _owners(searches_table).most_common():
            print(f"  {owner!r}: {count}")
        return

    if not ARGS.mapping:
        raise SystemExit("Pass --mapping owner-mapping.json, or --list-owners")
    mapping = _mapping()
    apply = bool(ARGS.apply)
    strict = not ARGS.allow_unmapped

    print(f"Mode: {'APPLY' if apply else 'DRY RUN'}")
    conversation_summary = _migrate_table(
        table=conversations_table,
        container=conversations_container,
        mapping=mapping,
        apply=apply,
        strict=strict,
    )
    search_summary = _migrate_table(
        table=searches_table,
        container=searches_container,
        mapping=mapping,
        apply=apply,
        strict=strict,
    )
    print(f"Conversations: {dict(conversation_summary)}")
    print(f"Searches: {dict(search_summary)}")
    if not apply:
        print("Dry run only. Re-run with --apply after verifying the mapping.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mapping", help="JSON mapping of display name to email")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-unmapped", action="store_true")
    parser.add_argument("--list-owners", action="store_true")
    ARGS = parser.parse_args()
    main()
