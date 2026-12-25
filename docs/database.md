# Database

```mermaid
erDiagram
  USERS ||--o{ AUTH_SESSIONS : owns
  USERS ||--o{ WORKSPACE_MEMBERSHIPS : joins
  WORKSPACES ||--o{ WORKSPACE_MEMBERSHIPS : contains
  WORKSPACES ||--o{ DOCUMENTS : owns
  WORKSPACES ||--o{ CONVERSATIONS : owns
  WORKSPACES ||--o{ AUDIT_EVENTS : records
  USERS ||--o{ CONVERSATIONS : owns
  DOCUMENTS ||--o{ INGESTION_JOBS : queues
  DOCUMENTS ||--o{ PARSED_SEGMENTS : extracts
  DOCUMENTS ||--o{ CHUNKS : indexes
  CONVERSATIONS ||--o{ MESSAGES : contains
  MESSAGES ||--o{ CITATIONS : cites
  DOCUMENTS ||--o{ CITATIONS : references
  MESSAGES ||--o{ FEEDBACK : receives
```

- UUIDs identify resources and timestamps are timezone-aware. Users have normalized unique emails and Argon2id passwords. Session rows store digests of opaque random tokens, expiration and revocation. Rate windows use hashed scopes.
- Membership checks and owner uniqueness have indexes. Document checksums are unique per workspace while active or deleting. Chunks include normalized segment offsets, source metadata and `vector(384)`.
- Jobs use state/availability ordering, a partial unique index for an active job, and leases. Reprocessing replaces chunks and parsed segments atomically.
- English and simple FTS use GIN expression indexes. Vector retrieval exactly ranks candidates after filters. There is no ANN index.
- Composite tenant foreign keys protect jobs, chunks, messages, citations and feedback. Citation snapshots keep historical chunk IDs after reindexing or deletion. Conversation deletion cascades. Workspace archival drops conversation contents, stages document cleanup and preserves tombstones and audit events.

`uv run alembic upgrade head` applies migrations; `uv run alembic check` detects drift. Use a migration role distinct from the application role in production. For a clean local reset prefer a fresh disposable database.
