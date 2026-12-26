# AtlasRAG implementation plan

The [master specification](../AtlasRAG_Master_Implementation_Spec.md) defines acceptance. Check off a milestone only after its checks run successfully; record environment blocks separately.

| Milestone | Acceptance gate | Status |
| --- | --- | --- |
| 0. Reconnaissance | Inspect workspace and tools; publish plan, architecture and ADR | Done |
| 1. Foundation | Start FastAPI; verify typed settings, health, safe errors, correlation and quality gates | Done |
| 2. Database | Apply Alembic migrations to clean PostgreSQL with pgvector; verify repository and tenant constraints | Done |
| 3. Authentication | Verify session lifecycle, role policy, membership and cross-tenant refusals | Done |
| 4. Upload | Verify bounded file validation, tenant quotas, persistence and safe deletion | Done |
| 5. Parsing and worker | Verify four parsers, lifecycle, retries, stale recovery and idempotency | Done |
| 6. Chunking and embeddings | Verify deterministic chunk metadata and durable vectors from provider interface | Done (including real CPU E5 run at M14) |
| 7. Retrieval | Verify SQL-scoped lexical/vector/RRF, optional reranking and context budgeting | Done (including real CPU reranker run at M14) |
| 8. Answers | Verify grounded answers, source-only citations, provider validation and abstention | Done |
| 9. History and feedback | Verify owner-scoped conversation lifecycle, history window and persisted feedback | Done |
| 10. Evaluation | Run baselines and record metrics, versions, limitations and citation checks | Done |
| 11. Operations | Verify metrics and run controlled query/upload load tests | Done |
| 12. Security | Verify all specification §13.2 cases, input limits and prompt boundaries | Done |
| 13. Deployment | Verify Docker, documented demo workflow, and CI quality gates | Compose passed; hosted verification stopped at Linux type checking |
| 14. Release verification | Rerun quality, migrations, end-to-end, evaluation and deployment; publish handoff | Native and Compose verification passed; hosted verification on the fix is pending |

## Reconnaissance

- Workspace contains the specification and an unrelated `jerk.txt`; both are preserved. There is no `.git` and no existing application. No scoped `AGENTS.md` found.
- Windows PowerShell, Git, Docker CLI and Compose are installed. Python 3.14 is on PATH; Python 3.12.16 is available in the Astral runtime cache. `uv` is not on PATH. Node and `psql` are not needed for the foundation.
- Docker Linux engine is unreachable and WSL is not installed. Attempt native PostgreSQL/pgvector for actual integration evidence. Never substitute SQLite for PostgreSQL retrieval or report skipped tests as passed.
- Choose uv with a checked-in lock and Python 3.12 as the reproducibility baseline. Planned commands: `uv sync --locked`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run pytest`, `uv run alembic upgrade head`.

## Verification log

- M0: `git status --short --branch` confirmed this is not a Git repository; `docker version` confirmed client present and Linux engine unavailable; direct Python runtime probe returned `Python 3.12.16`. Read every section of the master specification before code changes.
- M1: `ruff check .`, `ruff format --check .` and `mypy src` passed; `pytest -q` passed 7 tests with a Starlette TestClient deprecation warning. Started Uvicorn on loopback port 18633 and fetched both health endpoints with `curl.exe -fsS`, confirming HTTP 200 and the expected JSON.
- M2 entry: native conda-forge PostgreSQL 16.15 and pgvector 0.8.6 installed; disposable loopback database initialized. Gate: clean upgrade/downgrade/upgrade, schema drift check, FK/role/uniqueness tests and health with and without the database.
- M2: `ruff check .` and `mypy src` passed. With `ATLASRAG_TEST_DATABASE_URL` pointing at the native disposable database, `pytest -q` passed 11 tests. Integration tests executed Alembic upgrade/check/downgrade/upgrade/check against fresh schemas.
- M3 entry: build on the existing membership repository and workspace row lock. Gate: registration/login/refresh/logout, expiry/replay/tamper rejection, throttling, owner transfer, role constraints and cross-tenant API isolation.
- M3: `ruff check .`, `ruff format --check .`, `mypy src` and PostgreSQL-backed `pytest -q` passed (14 tests). Reproduced a throttle-test failure at a wall-clock minute boundary and fixed the test to pin the rate window.
- M4 entry: introduce a filesystem port and transactional document/job rows. Gate: upload all four supported formats, reject malformed/oversized files, enforce tenant quotas and role boundaries, and verify that deletion hides content before file cleanup.
- M4: With the native PostgreSQL test URL set, `pytest -q` passed 25 tests, including cross-tenant composite FK enforcement, upload safety and deletion. Ruff formatting/lint and strict mypy passed.
- M5 entry: use the existing transactional jobs table and introduce a lease token, parser port and persisted segments. Gate: worker parses supported inputs, retries transient failures, recovers stale claims, rejects stale completions and scopes job APIs by workspace.
- M5: `pytest -q` passed 31 tests. After adding the required type annotation, `ruff check .`, `ruff format --check .`, `mypy src`, and the targeted parser/worker suite (6 tests) passed.
- M6 entry: add chunk records with provider identity and pgvector. Gate: deterministic chunk offsets and overlap, malformed vector rejection, checked model dimensions, deterministic reprocessing and an atomic transition to indexed.
- M6: `ruff check .`, `ruff format --check .`, `mypy src`, and PostgreSQL-backed `pytest -q` passed (34 tests). pgvector integration used the deterministic hashing adapter; no model weights were downloaded implicitly.
- M7 entry: build both SQL retrieval paths on the same tenant filter and run three baseline modes against one corpus. Gate: exact lexical/phrase matching, vector distance, deterministic RRF, optional reranker behavior, context budgets and authorization on both paths.
- M7: `ruff check .`, `ruff format --check .` and `mypy src` passed. `pytest -q tests/integration/test_database.py tests/integration/test_retrieval.py tests/unit/test_ranking.py` passed 6 tests using native PostgreSQL, including all three search modes, an injected reranker, and the migration round trip. Fixed native index reflection differences before advancing.
- M8 entry: connect retrieval to generation and persist source snapshots and messages atomically. Gate: abstention, valid citations derived only from passed context, rejection of malformed and fabricated citations, and a tested opt-in HTTP provider contract.
- M8: Targeted citation/provider/answer/database tests passed (14); full PostgreSQL-backed `pytest -q` passed 48. Ruff and strict mypy passed. External mode was verified with injected HTTP transport only.
- M9 entry: reuse scoped conversation/message IDs and introduce database-enforced feedback ownership. Gate: create, list, append, paginate, own/delete history, bounded provider context, and prevent feedback/reading by even another workspace owner.
- M9: `ruff check .`, formatting, and `mypy src` passed. `pytest -q tests/integration/test_conversations.py tests/integration/test_answers.py tests/integration/test_database.py` passed five tests on PostgreSQL.
- M10 entry: use public synthetic documents with stable relevance labels and a live API/worker. Gate: hand-calculated metric tests; capture real baseline comparisons, answer/abstention/citation checks, versions and latency reports.
- M10: Three targeted metric/live-answer tests and Ruff/mypy passed. Applied `alembic upgrade head` and `alembic check` to the native demo database. Ran separate Uvicorn and worker processes, then `python scripts/run_evaluation.py --base-url http://127.0.0.1:18634/api/v1 --output evals/results/native-hashing` with hashing configured. JSON/CSV/Markdown generated for 8 questions and 3 modes.
- M11 entry: add low-cardinality instrumentation and privileged operational APIs, run bounded Locust upload/query smoke, capture latency, throughput, errors and resource samples.
- M11: `ruff check .`, format check and `mypy src` passed; four targeted operations/worker/answer integration tests passed. Recorded the live [Locust smoke and resource samples](../evals/results/native-hashing/performance/README.md), scoped SQL plans and loopback worker scrape.
- M12 entry: broaden release-blocking security tests. Gate: verify all §13.2 cases, isolate parsers in bounded child processes, verify audit/deletion behavior and keep client/log payloads redacted.
- M12: `ruff check .` and `mypy src` passed. Seven targeted PostgreSQL tests passed, covering archive permissions, worker cleanup, prompt injection, null validation, stale worker fencing and migration round trip. Other §13.2 tests are in the document, search, answer and conversation suites.
- M13 entry: package the same API and worker into non-root containers and verify a hosted gate plus documented native fallback. Windows Docker Linux engine remains unreachable; validate the Compose graph and run the native smoke on the release candidate.
- M13: `docker compose config --quiet` passed and listed all five services. `docker compose up --build -d --wait --wait-timeout 30` failed before image build because the Linux engine pipe was absent. `uv lock --check`, Ruff, and `uv build` passed (wheel and sdist). `uv audit --locked --no-dev` was blocked by OSV HTTP 403; the hosted gate still requires it.
- M14 entry: repeat all gates, migrate an empty native database, smoke the separate API and worker, rerun evaluation on the release candidate, and record Docker/hosted limitations.
- M14: `pytest --cov=atlasrag --cov-report=term-missing --cov-report=xml -q` passed 54 tests (90% total); the configured core `coverage report --fail-under=80` gate passed at 91%. Ruff and mypy passed. Empty native database migrated to `0009` with no drift; live demo and hash evaluation ran on port 18636. `actionlint -color=false .github/workflows/quality.yml` passed.
- M14 model check: downloaded both pinned safe model snapshots explicitly, then ran offline through separate API/worker processes on port 18637. The first E5 cold start exceeded the original demo wait. With configurable deadlines, the four-mode evaluation succeeded; artifacts are under `evals/results/native-semantic/`.

## Resume Point

The Docker Compose build and live demo passed on December 26, 2026. The PyPI audit found no known vulnerabilities in the 39 locked runtime dependencies. The hosted run on `b3332a0` stopped at Linux type checking. Push the parser fix, then confirm the hosted integration tests, OSV audit, and Compose smoke test before publishing a release image. See the [engineering handoff](engineering_handoff.md) for the run and verification commands.
