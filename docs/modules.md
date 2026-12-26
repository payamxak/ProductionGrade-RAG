# AtlasRAG module reference

Each row identifies a module's responsibility, where work enters, and the result or state change that comes out. The algorithm notes explain the calculations and decision rules the code uses. Modules such as routers and database adapters coordinate work rather than compute a relevance score.

## How the modules fit together

```mermaid
flowchart LR
    Upload["POST /documents"] --> Store["Validate and store original"]
    Store --> Queue["PostgreSQL job"]
    Queue --> Worker["Worker claims job"]
    Worker --> Parse["Parse text and provenance"]
    Parse --> Chunk["Chunk and embed"]
    Chunk --> Index[("PostgreSQL text + vectors")]
    Question["POST /search or /query"] --> Rank["Scope, retrieve, fuse, optionally rerank"]
    Index --> Rank
    Rank --> Search["/search: ranked chunks"]
    Rank --> Answer["/query: select context, generate, verify citations"]
    Answer --> History[("Private history + citations")]
    Answer --> Response["Answer or abstention"]
```

## Runtime and shared services

| Module | Responsibility | Entry / inputs | Exit / outputs |
| --- | --- | --- | --- |
| [main.py](../src/atlasrag/main.py) | Wire FastAPI, storage, database, providers, middleware and routers. | ASGI `atlasrag.main:app` or `create_app(settings)`. | FastAPI app and shared dependencies; `/health/live` checks the process and `/health/ready` returns readiness or 503. |
| [config.py](../src/atlasrag/config.py) | Read and validate app configuration. | `Settings()` reads `ATLASRAG_*` environment variables and `.env`; callers can pass explicit values. | Typed settings or validation errors; requires overlap smaller than chunk size and parser timeout shorter than job lease. |
| [security.py](../src/atlasrag/security.py) | Verify passwords, manage opaque credentials, and throttle requests. | `verify_password`, `rotate`, `find_session`, `consume_rate` take credentials, session/database state, or a rate scope and limit. | Password check, token pair, active session/user, or a 401/429. Stores password hashes and token digests, not raw tokens. See [limits](#limits-and-scheduling). |
| [authorization.py](../src/atlasrag/authorization.py) | Enforce workspace role permissions and membership. | `authorize(db, workspace_id, user_id, permission)` and `WorkspaceAccess.manage_role`. | Authorized workspace and role, 404 for invisible workspaces, or 403 for disallowed actions. The decision is membership in a role's permission set. |
| [audit.py](../src/atlasrag/audit.py) | Record selected administrative and document actions. | `audit` takes a session, workspace, actor, action and resource identifiers. | Adds an `AuditEvent`; the caller commits it with the related action. |
| [metrics.py](../src/atlasrag/metrics.py) | Define process-level Prometheus metrics. | Call sites increment counters and observe elapsed seconds, batch sizes, or reported token usage. | Counters sum events; histograms accumulate observations into buckets, plus count and sum. |
| [telemetry.py](../src/atlasrag/telemetry.py) | Configure structured application logging. | `configure_logging(level)` and log records passed to `JsonFormatter`. | JSON log entries with selected fields such as request ID, outcome, and duration. |
| Package initializers: [atlasrag](../src/atlasrag/__init__.py), [api](../src/atlasrag/api/__init__.py), [db](../src/atlasrag/db/__init__.py) | Mark importable packages. | Python imports. | Package namespaces; no pipeline stage or calculation. |

## Ingestion and retrieval pipeline

| Module | Responsibility | Entry / inputs | Exit / outputs |
| --- | --- | --- | --- |
| [file_validation.py](../src/atlasrag/file_validation.py) | Decide whether an upload is supported and inspect its actual content. | `identify_file(filename, content_type)`, then `check_content(stream, extension, size)`. | `FileIdentity` with sanitized filename and format; rejects invalid name/MIME/signature, excessive DOCX archive sizes, and invalid/empty UTF-8 text. |
| [storage.py](../src/atlasrag/storage.py) | Store and retrieve original files via the `FileStorage` boundary. | `LocalStorage.save(stream, key, limit=...)`, plus read, delete and parser materialization methods. | Atomically placed file and `StoredObject` (byte count and SHA-256 checksum), a readable stream, or a storage error. Counts bytes as it reads. |
| [jobs.py](../src/atlasrag/jobs.py) | Define legal job transitions and retry scheduling. | `transition`, `fail_job` and `reset_failed` take an existing job and transition details. | Updates status, lease fields, availability and/or safe error fields. See [retry timing](#limits-and-scheduling). |
| [worker.py](../src/atlasrag/worker.py) | Claim jobs, coordinate parse → chunk → embed, and commit indexing results. Also completes pending original-file deletion. | `python -m atlasrag.worker [--once]`; `Worker.step()` uses a database session factory, storage, settings, and optional embedder. | Persists parsed segments and matching chunk/vector rows, marks job success, or records a failure/retry. A stale claim cannot commit results. |
| [parser_process.py](../src/atlasrag/parser_process.py) | Run extraction outside the worker process and validate the result. | `parse_original(storage, key, extension, settings)` starts `python -m atlasrag.parser_process` with limits and the original on stdin. | Validated `ParsedDocument` from child JSON, or a safe `ParseFailure` on timeout, invalid output, or extraction failure. The address-space cap is Linux-only. |
| [parsing.py](../src/atlasrag/parsing.py) | Extract and normalize document text while retaining provenance. | `Parsers.parse(stream, extension)` dispatches to TXT/Markdown, PDF, or DOCX. | `ParsedDocument` with ordered `Segment` objects, parser/version, character count, and optional warnings/page count. Counts normalized characters and skips empty segments; PDF pages and Markdown/DOCX headings supply provenance where present. |
| [chunking.py](../src/atlasrag/chunking.py) | Split segments into bounded overlapping spans, preserving provenance. | `chunk_document(segments, size, overlap, strategy)`; `estimate_tokens(text)` is shared with retrieval. | `ChunkText` records with text, estimated tokens, segment-relative offsets, page/section, and a digest. See [chunking math](#chunking). |
| [embeddings.py](../src/atlasrag/embeddings.py) | Turn passages and questions into comparable vectors. | `make_embedder(settings)`, `embed_documents(texts)`, `embed_query(text)`, and `validate_vector(vector)`. | Finite 384-dimensional unit vectors and a model identity; raises `EmbeddingFailure` on invalid vectors or unavailable models. See [embedding math](#embeddings). |
| [deletion.py](../src/atlasrag/deletion.py) | Remove searchable data and clean up stored originals. | `stage_document_delete(db, document)` then `purge_original(document, storage)`. | Deletes parsed text/chunks, cancels active jobs, removes the original, and leaves a deleted document row. The worker can finish interrupted cleanup. |
| [retrieval.py](../src/atlasrag/retrieval.py) | Rank scoped chunks by lexical and/or vector search, optionally rerank, and select answer context. | `Retriever.search(db, scope, question, mode, rerank=...)`, then `context_for(candidates, settings)` for answers. | `SearchResult` with ranked `Evidence`, stage counts, and reranker status; `context_for` returns a bounded subset. See [ranking](#retrieval-and-context). |
| [generation.py](../src/atlasrag/generation.py) | Select source excerpts locally or call a configured provider; verify grounded output. | `Generator.generate(question, evidence, history)` and `validate_answer(result, evidence)`. | `ProviderResult` draft and optional usage, then `GroundedAnswer` with verified excerpt citations or an abstention. Provider transport failures can surface as 503. See [answer rules](#answers-and-citations). |

## HTTP modules

Paths in this table use the configured API prefix (default `/api/v1`), except for `/metrics`. See the [API reference](api.md) for the full route list.

| Module | Responsibility | Entry / inputs | Exit / outputs |
| --- | --- | --- | --- |
| [api/auth.py](../src/atlasrag/api/auth.py) | Register users and expose session operations and the current user dependency. | `/auth/register`, `/login`, `/refresh`, `/logout` and `/me` within the auth router; user details, password, refresh token or access bearer token as applicable. | User record, rotated token pair, 204 logout, or auth/validation error. |
| [api/workspaces.py](../src/atlasrag/api/workspaces.py) | List, create, update and archive workspaces; manage membership, ownership, and audit history. | `/workspaces` and workspace/member/audit subroutes with caller identity and relevant IDs, role, or metadata. | Workspace, member and audit records, or committed mutations and scope/role errors. |
| [api/documents.py](../src/atlasrag/api/documents.py) | Handle workspace file uploads, document listing, chunk inspection and deletion. | `/workspaces/{w}/documents` and document/chunk subroutes, multipart `file` or document ID. | Upload 202 with document/job IDs, document/chunk responses, or 204 deletion. Rejects a duplicate checksum per workspace and enforces limits. |
| [api/jobs.py](../src/atlasrag/api/jobs.py) | Expose job status, manual retry/cancel, and reprocessing. | Workspace job routes and document `/reprocess` with job/document IDs and caller identity. | Safe job status/error fields or queued work; invalid state transitions return 409. |
| [api/search.py](../src/atlasrag/api/search.py) | Validate retrieval requests and expose ranked evidence. | `POST /workspaces/{w}/search` and shared `retrieve` helper; question, optional scope filters and retrieval configuration. | Ranked evidence and summary, with results sliced to the requested limit. |
| [api/query.py](../src/atlasrag/api/query.py) | Orchestrate grounded answers, recheck evidence, and persist the exchange. | `POST /workspaces/{w}/query`; search request plus optional conversation UUID. | Answer, citations, abstention flag, context chunk IDs, conversation/message IDs, and timing. Rechecks membership and evidence before generation and before persistence. |
| [api/conversations.py](../src/atlasrag/api/conversations.py) | Manage a user's private history and answer feedback. | Workspace routes to create, list, read or delete conversations and append messages; `POST /messages/{m}/feedback`. | Conversation details, a new query reply, deletion, or stored feedback for the user's own assistant message. |
| [api/admin.py](../src/atlasrag/api/admin.py) | Provide system health details, counts, failed jobs, and the API metrics scrape. | `/admin/*` and unversioned `GET /metrics` with a system superuser bearer token. | Health and count summaries, paginated failed jobs, or Prometheus exposition. Counts are database row counts, with jobs grouped by status. |
| [api/common.py](../src/atlasrag/api/common.py) | Share input/output models, pagination bounds, and settings injection. | Incoming model values, pagination fields, or the request's app state. | Validated inputs or errors (including NUL rejection), response models, or the app's `Settings`. |
| [api/errors.py](../src/atlasrag/api/errors.py) | Translate app, request validation, and HTTP errors into one response format. | `ApiError` or a framework error handled by `install_error_handlers(app)`. | Safe `error` object with request ID and optional field errors/headers. |
| [api/middleware.py](../src/atlasrag/api/middleware.py) | Apply per-request body bounds, IDs, response headers, timing, and logging. | ASGI `RequestContext` receives the request scope and messages. | Forwards bounded requests; attaches `X-Request-ID` and security headers; logs status and elapsed time or rejects invalid bodies. |

## Database modules and migrations

| Module | Responsibility | Entry / inputs | Exit / outputs |
| --- | --- | --- | --- |
| [db/session.py](../src/atlasrag/db/session.py) | Create pooled connections and request sessions; check database readiness. | `make_engine(url)`, `make_sessions(engine)`, `get_db(request)`, `database_ready(engine)`. | Engine, session factory, per-request session, or readiness Boolean for migration head and pgvector. |
| [db/models.py](../src/atlasrag/db/models.py) | Declare ORM tables, enums, indexes and tenant-safe relationships. | SQLAlchemy maps model objects and SQL rows. | Persistent users, workspaces/memberships, sessions/rates, documents/jobs, segments/chunks, conversations/messages/citations, feedback, and audit events. See [schema](database.md). |
| [db/workspaces.py](../src/atlasrag/db/workspaces.py) | Resolve membership and list visible workspaces. | `membership_for(db, workspace_id, user_id)` or `workspaces_for(db, user_id, limit, offset)`. | Membership or `None`, or paginated workspace/role pairs. |
| [db/documents.py](../src/atlasrag/db/documents.py) | Find documents within the right workspace and hide deletion states. | `document_for(db, workspace_id, document_id, lock=...)`. | Visible document, optionally locked for the caller, or 404. |
| [db/conversations.py](../src/atlasrag/db/conversations.py) | Resolve conversation ownership and assemble bounded history. | `scoped_conversation` with workspace/user/conversation IDs; `recent_questions` with conversation IDs and count/character budgets. | Owned conversation or 404; recent user questions in chronological order, up to the budgets. |
| [migrations/env.py](../migrations/env.py) and [template](../migrations/script.py.mako) | Configure Alembic and scaffold new revisions. | Alembic command, app settings and ORM metadata. | Online migration execution or offline SQL; newly generated revisions use the template. |

Each revision takes the previous schema through `upgrade()` and provides a reverse `downgrade()`. Its output boundary is a schema change, not an API response.

| Revision | Schema change |
| --- | --- |
| [0001](../migrations/versions/0001_workspace_schema.py) | Users, workspaces, memberships and role constraints. |
| [0002](../migrations/versions/0002_auth_sessions.py) | Opaque-token session records and fixed-window rate counters. |
| [0003](../migrations/versions/0003_documents_jobs.py) | Document and ingestion job storage, constraints, and queue indexes. |
| [0004](../migrations/versions/0004_parsed_segments.py) | Normalized segments with page and section provenance. |
| [0005](../migrations/versions/0005_chunks.py) | pgvector extension and chunk table with `vector(384)` and source offsets. |
| [0006](../migrations/versions/0006_search_indexes.py) | GIN full-text expression indexes for English and simple dictionaries. |
| [0007](../migrations/versions/0007_conversations.py) | Private conversation, message, and citation tables. |
| [0008](../migrations/versions/0008_feedback.py) | User feedback on assistant messages. |
| [0009](../migrations/versions/0009_security_audit.py) | Workspace archive timestamps, audit events, and their workspace/time index. |

## Evaluation, scripts, and project infrastructure

| Module or file | Responsibility | Entry / inputs | Exit / outputs |
| --- | --- | --- | --- |
| [evaluation.py](../src/atlasrag/evaluation.py) | Validate benchmark cases and calculate ranking and latency metrics. | `load_cases(path)`, `rank_metrics(ranked, relevant, cutoff)`, `percentile(samples, quantile)`. | Validated cases and numeric scores. See [evaluation math](#evaluation). |
| [scripts/demo_client.py](../scripts/demo_client.py) | Share fixture setup and ingestion polling between CLI scripts. | HTTP client, purpose label, workspace path, and fixture files. | Authenticated client/workspace and an indexed filename-to-document-ID map; raises on HTTP or job failure. |
| [scripts/create_demo_data.py](../scripts/create_demo_data.py) | Run a complete synthetic search-and-answer demo. | API base URL, ingestion timeout, and running API and worker. | Grounded example answer and citation JSON on stdout; leaves a test account and workspace. |
| [scripts/run_evaluation.py](../scripts/run_evaluation.py) | Run the same questions across retrieval modes and score answers. | Live test API, fixtures, question labels, cutoff, optional reranker flag, and timeouts. | Per-case and aggregate JSON/CSV/Markdown reports under the chosen output directory. |
| [scripts/download_models.py](../scripts/download_models.py) | Explicitly cache optional pinned model weights. | Settings and optional `--reranker`. | Local embedding model cache and optional reranker cache used by the offline runtime. |
| [scripts/profile_retrieval.py](../scripts/profile_retrieval.py) | Inspect SQL plans on a local evaluation workspace. | Settings, an existing `eval-*` workspace, a fixture question, and the selected embedder. | JSON `EXPLAIN ANALYZE` timings and buffers for the script's English lexical and cosine vector queries. |
| [scripts/locustfile.py](../scripts/locustfile.py) | Smoke-test document uploads and grounded queries under load. | Locust host, user count, run duration, and a disposable server. | Request timing and failure metrics. Query/upload task weights are 3:1; upload timing measures acceptance before indexing. |
| [tests/unit](../tests/unit) and [tests/integration](../tests/integration) | Verify local algorithms and interactions with a real database. | pytest, fixtures in [conftest.py](../tests/conftest.py), and a disposable database for integration. | Pass/fail results; database tests exercise scratch schemas. |
| [evals](../evals) | Hold benchmark inputs and recorded outputs. | Sample documents and `questions.jsonl` as evaluation inputs. | Reference labels for scoring; recorded reports are artifacts, not runtime configuration. |
| [pyproject.toml](../pyproject.toml), [uv.lock](../uv.lock), [Makefile](../Makefile), [quality workflow](../.github/workflows/quality.yml) | Declare dependencies, local quality commands and CI checks. | uv, make, or a CI event. | Reproducible Python environment, checks/test reports, or build artifacts. |
| [Dockerfile](../Dockerfile), [docker-compose.yml](../docker-compose.yml), [.env.example](../.env.example), [alembic.ini](../alembic.ini) | Define image, service wiring, sample settings, and Alembic location. | Build context, environment settings, or Alembic command. | Image and running services, persistent database/uploads, or migration configuration. |

## Algorithm notes

### Limits and scheduling

- **Upload:** Size is the sum of bytes read. The default file limit is 25 MiB. The body middleware allows an extra 64 KiB on document uploads for multipart overhead; other bodies have a 64 KiB limit. For each user and workspace quota, the upload passes when `used bytes + new file bytes ≤ quota`. Rows marked `deleted` no longer count.
- **Rate limiting:** A fixed minute is `floor(unix_seconds / 60)`. Each scope increments a PostgreSQL counter for that minute; the first request in the next minute resets it to 1. Above the configured limit the API returns 429 with `Retry-After = 60 − (unix_seconds mod 60)`.
- **Leases and retries:** A worker sets `lease_until = database_now + job_lease_seconds` and increments the attempt counter when claiming a job. Only a matching unexpired lease can finish it. A retryable failure below the attempt limit waits `min(120, 2^min(7, attempt_count)) + U(0, 1)` seconds. The random fraction spreads retries apart; the first retry is scheduled 2–3 seconds after failure. Nonretryable or exhausted jobs fail.

### Chunking

For each whitespace-separated word, `cost(word) = max(1, ceil(UTF-8 byte length / 4))`. The estimated token count is the sum of word costs. For example, `"Blue permits"` costs `ceil(4/4) + ceil(7/4) = 3`. This is a budget heuristic; a model tokenizer can count differently.

The default window fits up to 256 estimated tokens. Structure mode prefers the last paragraph break within the window if its cost is at least `max(floor(chunk_size/2), overlap + 1)`; fixed mode uses the full window. Both work within each segment and move forward by at least one word, repeating a trailing span of up to 40 estimated tokens by default. Repeated exact-text digests are dropped across the document. Start and end offsets refer to the normalized segment, with the end exclusive.

### Embeddings

- **Hashing:** Case-fold the text and split it into Unicode letter/number runs. For each occurrence, hash the term into one of 384 bins (a 4-byte BLAKE2s value modulo 384) and add one to that bin. If there are no terms, a sentinel supplies one count. Divide the vector of bin counts by its Euclidean norm: `v = counts / sqrt(Σ counts[i]²)`. For example, a text with two occurrences in one bin and one in another has nonzero coordinates `2/√5` and `1/√5`. Distinct terms can share a bin; this lightweight baseline measures term overlap.
- **Semantic:** The default semantic adapter sends passages with `passage: ` and questions with `query: ` to the pinned multilingual E5 model. The model produces a dense 384-dimensional representation and the adapter requests L2 normalization. Both model paths validate finite values, length, and norm within a relative tolerance of `10⁻⁴` of 1. The semantic identity includes the model name and revision. Vector search only compares rows with the active embedder identity.

### Retrieval and context

1. **Scope:** Filter by workspace, membership, indexed status and any selected documents/page/section/extension before ranking candidates. The allowlist is verified against visible documents; an invalid ID returns 404.
2. **Lexical:** PostgreSQL normalizes text into lexemes with `to_tsvector` and parses the question with `websearch_to_tsquery`. Chunks must match `@@`. Sort by descending PostgreSQL cover-density rank (`ts_rank_cd`), which rewards matches with terms near one another, then by chunk ID. The application delegates the rank calculation to PostgreSQL; it does not use BM25. English is the default configuration; simple is also supported.
3. **Vector:** Embed the question and sort by ascending distance, then chunk ID. Cosine distance is `1 − (q · v) / (||q||₂ ||v||₂)`; L2 distance is `sqrt(Σ (q[i] − v[i])²)`. For unit vectors `d_l2² = 2 × d_cosine`. A smaller distance means closer embeddings, and neither distance nor lexical rank is a probability. Retrieval is exact over the filtered candidates, without an approximate vector index.
4. **Fusion:** Each enabled list contributes up to 25 candidates by default. For a chunk, sum `1 / (k + r)` over the lists where it appears, with rank `r` starting at 1 and default `k = 60`. Sort by descending sum, then chunk ID. For example, lexical rank 2 and vector rank 4 give `1/62 + 1/64 ≈ 0.03175`; a lexical-only rank 1 gives `1/61 ≈ 0.01639`. Fusion also orders single-mode results.
5. **Reranking:** When the server enables it and the request asks for it, a cross-encoder scores each `(question, chunk text)` pair in the first 20 fused candidates by default. Sort that prefix by descending model score, descending fusion score, then chunk ID. The remainder keeps its order. If the model fails, the fused list is returned with reranker status `unavailable`.
6. **Context selection:** After applying the request's result limit, scan the ranked list in order. Each excerpt costs `chunk estimate + estimated filename + estimated section title + 20`. Skip candidates that would exceed the remaining budget, exactly repeat selected text, or are adjacent same-document chunks with one text contained in the other. Keep at most 5 excerpts and 1,400 estimated tokens by default. This is a greedy pass; it does not search all possible subsets.

### Answers and citations

The extractive generator case-folds the question and each candidate sentence, makes sets of distinct terms, and removes a fixed stopword list. With query terms `Q` and sentence terms `S`, the score is `|Q ∩ S|`. It requires a nonempty `Q`, a score of at least `min(2, |Q|)`, and at least one sentence term outside `Q`. For “When are blue permits issued?”, the excerpt “Blue permits are issued in May.” matches `{blue, permits, issued}` and adds `may`. The generator takes up to three highest-score tied excerpts, skips repeated quotes and documents, and uses the context order for ties. The local generator ignores history; optional compatible generation receives bounded recent user questions, the current question, and only the selected evidence.

A separate validation step checks every answer line for a verbatim quote and numbered source markers. Each marker must refer to an item in the supplied context, and the exact quote must be present in each referenced chunk. The server resolves the document name, page or section, chunk ID, and quote itself. A missing or invalid draft, an explicit refusal for insufficient evidence, or any invalid line causes abstention with no citations. This check establishes quote provenance; it does not determine whether a source is true or whether a quote fully answers the question.

### Evaluation

Let `H` be the ranks of the first chunk for each relevant source label found in the top `K`; repeated source labels receive no extra credit. Let `R` be the set of all expected source labels.

| Metric | Code's calculation |
| --- | --- |
| Recall@K | `\|H\| / \|R\|` |
| Precision@K | `\|H\| / K`, including when fewer than K chunks are returned |
| Reciprocal rank | `1 / min(H)` when there is a hit; 0 otherwise. The report averages this as MRR. |
| nDCG@K | `Σ[r in H] 1/log₂(r + 1)` divided by the same sum for ideal ranks 1 through `min(K, \|R\|)` |
| Hit@K | 1 if `H` contains any hit, otherwise 0 |
| Latency percentile | Sort `n` samples ascending and take the value at one-based position `ceil(n × quantile)`; no interpolation. |

For example, if `K = 5`, three sources are expected and unique hits land at ranks 2 and 4, recall is `2/3`, precision is `2/5`, and reciprocal rank is `1/2`. Retrieval metrics aggregate over answerable cases. Answer checks look for expected phrases and citation validity; abstention checks look for the flag and no citations. See [evaluation design](evaluation.md) for the fixture and reporting details.

To run or call these entry points, see [Run AtlasRAG](run_atlasrag.md) and [Use AtlasRAG](use_atlasrag.md).
