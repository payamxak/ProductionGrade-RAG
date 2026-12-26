# AtlasRAG engineering handoff

AtlasRAG implements tenant-scoped registration, sessions and workspaces; bounded PDF/DOCX/TXT/Markdown uploads; leased ingestion, parsing, chunking and vector indexing; lexical/vector/hybrid search; optional reranking; grounded extractive generation and citations; private history, feedback, audit events and operational metrics. It ships nine Alembic revisions, a locked Python project, tests, a demo, measured evaluation, a non-root Compose deployment and a gated GitHub Actions release workflow.

## Verification on December 24, 2026

Native Windows 11 used Python 3.12.16, PostgreSQL 16.15 and pgvector 0.8.6. PostgreSQL integration tests isolate state in disposable schemas. A second, initially empty application database was migrated and served by separate Uvicorn and worker processes.

| Check | Result |
| --- | --- |
| `uv lock --check`, `ruff check .`, `ruff format --check .`, `mypy src` | Passed |
| `pytest --cov=atlasrag --cov-report=term-missing --cov-report=xml -q` | 54 passed, 90% total branch-aware coverage |
| `coverage report --include="*/atlasrag/authorization.py,*/atlasrag/chunking.py,*/atlasrag/generation.py,*/atlasrag/jobs.py,*/atlasrag/evaluation.py" --fail-under=80` | Passed at 91% |
| `alembic upgrade head`, `alembic current`, `alembic check` | Clean database reached revision `0009`; no drift. Tests also ran downgrade/upgrade on scratch schemas. |
| `uv build` | Built the sdist and wheel |
| `actionlint -color=false .github/workflows/quality.yml` | Passed static workflow validation |
| `docker compose config --quiet` | Passed |
| `docker compose up --build -d --wait --wait-timeout 30` | Blocked before image build: Docker Desktop's Linux engine pipe was absent |
| `uv audit --locked --no-dev` | Blocked: OSV returned HTTP 403 |

The suite includes role, session, tenant isolation, injection, upload, job recovery, and citation validation checks. The live demo returned “Blue permits are issued in May” with a citation to the correct Markdown section. The [release hash evaluation](../evals/results/native-release/evaluation.md) covers lexical, vector and hybrid modes across eight questions. Hybrid answered five of seven answerable cases and abstained on the unanswerable case; all returned citations passed integrity checks. See the [recorded load smoke](../evals/results/native-hashing/performance/README.md) for its different pre-hardening configuration and limits.

The [CPU semantic run](../evals/results/native-semantic/evaluation.md) used the pinned multilingual E5 embedder and MiniLM cross-encoder after explicitly downloading safe weights, with `HF_HUB_OFFLINE=1` and `OMP_NUM_THREADS=2`. The same eight questions were evaluated in four modes. Semantic hybrid measured Recall@5 of 1.0, five of seven answerable cases succeeded, and the one unanswerable case abstained. All 22 citations across the four modes checked out. The reranker did not improve these metrics on this corpus. Cold model loading is included in the timings: the initial ingestion waited more than 90 seconds and the first vector-query latency pushed search p95 for that mode above 22 seconds. These are small-fixture measurements.

## Run the demo

With Docker's Linux engine available, run:

```sh
uv sync --locked --python 3.12
docker compose up --build -d --wait
uv run --locked python scripts/create_demo_data.py
uv run --locked python scripts/run_evaluation.py
```

Native command equivalents for the release smoke, after setting `ATLASRAG_DATABASE_URL`, `ATLASRAG_LOCAL_STORAGE_PATH` to a writable shared path and `ATLASRAG_EMBEDDING_PROVIDER=hashing`:

```sh
uv run --locked alembic upgrade head
uv run --locked uvicorn atlasrag.main:app --port 18636 --no-access-log --no-proxy-headers
uv run --locked python -m atlasrag.worker
uv run --locked python scripts/create_demo_data.py --base-url http://127.0.0.1:18636/api/v1
uv run --locked python scripts/run_evaluation.py --base-url http://127.0.0.1:18636/api/v1 --output evals/results/native-release
```

Run the API and worker lines in their own terminals. See [development](development.md), [security](security.md), and [operations](operations.md).

For the semantic run, the evaluation command was `python scripts/run_evaluation.py --base-url http://127.0.0.1:18637/api/v1 --output evals/results/native-semantic --reranker --ingestion-timeout 300 --request-timeout 180`. It used the isolated Python environment with the locked models extra and CPU cache.

## Release verification on December 26, 2026

| Check | Result |
| --- | --- |
| Docker Compose build and startup | Passed on Docker Desktop's Linux engine in an isolated Compose project. Migrations exited successfully, the database, Redis and API were healthy, and the worker stayed up. |
| Container demo | Passed. The worker ingested the demo corpus and the API answered “Blue permits are issued in May,” citing the matching section of `permits.md`. The test stack and its volumes were removed. |
| Locked runtime dependency audit via PyPI | Passed. `pip-audit` 2.10.1 checked all 39 package versions exported by `uv export --locked --no-dev --no-emit-project`, including platform-specific pins. No packages were skipped and no known vulnerabilities were reported. |
| Hosted workflow static validation | Passed with `actionlint`. |

## Hosted verification and release status

The initial December 26, 2026 [hosted run](https://github.com/payamxak/ProductionGrade-RAG/actions/runs/51961261604) on `b3332a0` stopped at `mypy`: Linux type checking could not resolve the Windows-only `subprocess.CREATE_NO_WINDOW` constant. The parser now sets that flag inside an explicit Windows branch.

The [follow-up run](https://github.com/payamxak/ProductionGrade-RAG/actions/runs/51962959501) on `eae852d` passed type checking, PostgreSQL tests, the coverage gate, the package build, the OSV audit, and Compose configuration validation. The image built and migrations completed, but `docker compose up --build -d --wait --wait-timeout 150` rejected the running worker because it had no health check. Compose now probes the worker's loopback metrics endpoint.

The December 26, 2026 [hosted verification run](https://github.com/payamxak/ProductionGrade-RAG/actions/runs/51964414831) on `3af80f1` passed all verification steps, including the PostgreSQL tests, dependency audit, Compose startup, and demo. The publish job was skipped on `main`. The workflow publishes to GHCR only after verification succeeds on a `v*` tag.

With the fix, the locked Linux environment passed Ruff, mypy, all 54 tests against PostgreSQL with pgvector, the 80% core coverage gate (91% measured), and the package build. Windows type checking also passed. The local Linux `uv audit --locked --no-dev` attempt still received HTTP 403 from OSV.

With the worker health check in place, the same `docker compose up` command passed locally. Docker reported the worker healthy, and the demo ingested its documents and returned a grounded answer citing `permits.md`.

The external generation adapter was contract-tested using an HTTP mock, without a paid-provider run.

Advanced features deferred beyond this release include S3, Qdrant, OpenTelemetry, query rewriting, compression, per-workspace retrieval settings, streaming, and full retention automation. OCR, spreadsheet extraction and a frontend are not included. See [the implementation plan](implementation_plan.md) for milestones and the resume point.
