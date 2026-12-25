# ADR 0001: Modular monolith with a PostgreSQL-backed ingestion queue

Status: Accepted for implementation.

The master specification requires strong tenant boundaries and reproducible local development. Use FastAPI, typed settings, SQLAlchemy, Alembic, PostgreSQL full-text search and pgvector. Keep provider, parsing, storage, retrieval, and generation boundaries explicit. One durable job table serves as the transactional work queue: the upload transaction creates the document and job together, and workers claim due jobs using row locks and `SKIP LOCKED`. Leases, fenced completion, and bounded retries let workers recover interrupted work. Keep Redis for shared limits. Use uv with a committed lock and test model-independent workflows with deterministic adapters.

This replaces a broker-plus-outbox stack with one explicit database transaction and one less service in the reliability path. It trades some queue-specific tooling and throughput for fewer failure modes at this scale. Job ownership checks, polling behavior, and recovery are application responsibilities. Use exact filtered vector search first; measure before adopting approximate indexes that can alter scoped recall. Workspace membership is the first release document access policy; document allowlists only narrow it. Revisit separate brokers, object storage, or service extraction after workload evidence warrants it.
