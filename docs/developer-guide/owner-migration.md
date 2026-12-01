# Conversation Owner Migration

New conversations and search logs use the signed-in user's **email address**
as the owner key. Existing data may still use Entra display names such as
`James Thompson`. This migration rewrites those legacy owners to email keys.

The migration lives in `workbench/migrate_conversation_owners.py`. It is
prepared but is **not run automatically**. Run it only after the email-only
identity code is deployed to the target environment.

## 1. Back up

Export or snapshot:

- the conversation metadata table
- the knowledge-search metadata table
- the conversation blob container
- the knowledge-search blob container

## 2. Build the mapping

Export Entra users and map display names to email/UPN:

```bash
az ad user list \
  --query '[].{displayName:displayName,email:mail,upn:userPrincipalName}' \
  -o json > users.json
```

Create `owner-mapping.json`:

```json
{
  "James Thompson": "james.thompson@taic.org.nz"
}
```

Display names are not guaranteed to be unique, so verify the mapping manually.

## 3. Inspect current owners

```bash
uv run python workbench/migrate_conversation_owners.py --list-owners
```

## 4. Dry run

```bash
uv run python workbench/migrate_conversation_owners.py \
  --mapping owner-mapping.json
```

The script reports migrations, already-email owners, missing mappings, and
missing blobs. It does not write during a dry run.

## 5. Apply

```bash
uv run python workbench/migrate_conversation_owners.py \
  --mapping owner-mapping.json --apply
```

For each legacy entity the script:

1. copies the blob to `email/conversation-id.json`;
2. upserts a new Table entity with the email partition key;
3. deletes the old Table entity;
4. deletes the old blob.

It is idempotent for owners that already use an email key. If the destination
entity already exists, it skips the row.

## 6. After migration

- Old conversation URLs containing display names no longer resolve.
- Restart the app and verify `/admin` lists and stats.
- Remove `owner-mapping.json` after verification; it contains identity data.

The admin dashboard excludes `ADMIN_USERS` emails by default; after migration,
legacy admin conversations are excluded consistently too.
