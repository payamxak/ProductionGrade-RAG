# AtlasRAG decisions

| Milestone | Decision |
| --- | --- |
| M0 | Use a modular monolith and transactional PostgreSQL queue; see [ADR 0001](docs/architecture_decisions/ADR-0001-project-architecture.md). |
| M1 | Generate request IDs at the server and log route templates rather than paths; never echo raw request data or exceptions in structured errors. |
| M2 | Keep migrations explicit and immutable. FastAPI runs synchronous SQLAlchemy work in its thread pool; each request owns a session and commands commit explicitly. Integration tests use disposable PostgreSQL schemas and the real pgvector extension. |
| M3 | Use high-entropy opaque credentials with only digests stored. Rotating the pair invalidates both old tokens. Keep first release throttles in PostgreSQL to share limits across processes without a second authority. Only owners may assign or manage admins. |
| M4 | Use generated UUID pairs for storage keys. Serialize workspace/user quota updates with row locks. Hide a document and cancel active jobs before deleting its bytes. Preserve bytes on ambiguous commits for later reconciliation. |
| M5 | Workers claim document rows using SKIP LOCKED and fence all writes with a lease and workspace/document pair. Persist document extraction and job success in one transaction. Parsers preserve known boundaries and classify malformed documents as permanent failures. |
| M6 | Use 384-dimensional normalized embeddings; persist provider identity per chunk and switch models via reprocessing. The offline model uses pinned safe weights. Use approximate token accounting that never splits source words. |
| M7 | Scope each SQL retriever by membership and indexed workspace documents before ranking. Use exact vector scoring, English or simple FTS expression indexes, deterministic RRF and explicit reranker fallback status. |
| M8 | Require verbatim claims and reconstitute citations from the evidence set; invalid drafts abstain. Provider calls run outside a database transaction. Verify membership and evidence again before recording any answer. Preserve immutable citation snapshots for history. |
| M9 | History sent to generation contains only bounded user questions. Conversation owners alone can read, append or rate their exchanges. Conversation deletion cascades to messages, feedback and citation snapshots. |
| M10 | Evaluate labeled source/section hits and exact expected answer points through the live API. Independently validate citations against indexed chunk data and the returned context IDs. Report model and configuration with measured results. |
| M11 | Restrict API metrics and operations to platform superusers; allow an optional loopback worker scrape port. Label metrics with route templates, bounded stages and outcomes. |
| M12 | Parse in a subprocess with a stripped environment and hard timeout; cap address space on Linux. Make workspace archival remove contents from access immediately and queue durable filesystem cleanup. Persist sanitized workspace audit records in the write transaction. |
| M13 | Build one non-root image for the API, migration job and worker. Keep Compose offline by default, pin base/data images by digest and gate tagged image publication on CI verification. |
| M14 | Record offline and semantic CPU runs separately. Keep cold startup visible in the numbers and allow explicit evaluation deadlines for slow machines. Keep hosted release gates open when infrastructure is unavailable. |
