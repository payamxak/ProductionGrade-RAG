# Run AtlasRAG locally

AtlasRAG runs as an HTTP API and a separate ingestion worker. The API accepts uploads and answers questions; the worker turns originals into searchable chunks. Both processes need the same PostgreSQL database and access to the same originals. The API also serves the Atlas chat workspace directly, with no separate frontend server or build step.

Run commands from the repository root. Choose one startup path, then run the demo or follow the [API walkthrough](use_atlasrag.md).

## Option 1: Docker Compose

Install Docker with a running Linux engine. Install Python 3.12 and uv on the host if you want to run the demo or evaluation scripts there.

```powershell
docker info --format '{{.ServerVersion}}'
docker compose up --build -d --wait
docker compose ps -a
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

Readiness should return `{"status":"ok"}`. The one-off `migrate` service should have completed successfully; `api` and `worker` should be running. Compose starts PostgreSQL with pgvector and also provisions Redis, which AtlasRAG does not currently use. The stack uses hash embeddings and the local extractive generator.

Open the [Atlas chat workspace](http://127.0.0.1:8000/) or [Swagger UI](http://127.0.0.1:8000/docs). If port 8000 is occupied, set `$env:ATLASRAG_HTTP_PORT = '8001'` before launching Compose and use port 8001 in the health, chat, Swagger, and API URLs. For logs use `docker compose logs --tail 100 migrate api worker`. Stop with `docker compose down`; named volumes retain the database and uploaded files.

## Option 2: Native Windows with PowerShell

Install Python 3.12, uv, and a running PostgreSQL 16+ server with the server-side pgvector extension available. Create a local database named `atlasrag` and a login role that owns it. For example, at a `psql` prompt connected as the local PostgreSQL administrator:

```sql
CREATE ROLE atlasrag LOGIN;
\password atlasrag
CREATE DATABASE atlasrag OWNER atlasrag;
\connect atlasrag
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
```

If the database and role already exist, use their actual names and credentials. For a fresh checkout:

```powershell
uv sync --locked --python 3.12
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit these entries in `.env`. Substitute your database password and port; URL-encode reserved characters in the password.

```dotenv
ATLASRAG_DATABASE_URL=postgresql+psycopg://atlasrag:YOUR_PASSWORD@localhost:5432/atlasrag
ATLASRAG_LOCAL_STORAGE_PATH=.data/uploads
ATLASRAG_EMBEDDING_PROVIDER=hashing
ATLASRAG_GENERATION_PROVIDER=extractive
```

Apply migrations before starting either process:

```powershell
uv run --locked alembic upgrade head
uv run --locked alembic current
```

In terminal 1:

```powershell
uv run --locked uvicorn atlasrag.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

In terminal 2, also from the repository root:

```powershell
uv run --locked python -m atlasrag.worker
```

In terminal 3:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

`live` checks the API process. `ready` checks the expected Alembic revision and pgvector; it does not check the worker. The demo below verifies ingestion too. Stop the native API and worker with Ctrl+C in their respective terminals. Use the same working directory or the same absolute storage path in both processes.

## Verify with the demo and evaluation

For Compose, first run `uv sync --locked --python 3.12` on the host. For either startup path:

```powershell
uv run --locked python scripts/create_demo_data.py
uv run --locked python scripts/run_evaluation.py --output .data/evaluation --cutoff 5
```

The demo registers a test user, creates a workspace, uploads the synthetic corpus, waits for the worker, and prints an answer with source citations for “When are blue permits issued?” The answer should include “Blue permits are issued in May.” The evaluation creates its own test account and workspace and writes CSV, JSON, and Markdown reports. Use a disposable instance; both commands leave test data in the application. If the port or API prefix differs, pass `--base-url http://127.0.0.1:8001/api/v1` with the corresponding URL.

## Other configurations and checks

- **Semantic embeddings:** For a native run, install and cache the optional models with `uv sync --locked --extra models --python 3.12` and `uv run --locked --extra models python scripts/download_models.py`. Set `ATLASRAG_EMBEDDING_PROVIDER=sentence_transformers` and run the API and worker with `uv run --locked --extra models ...`. For optional reranking, add `--reranker` to the download command and set `ATLASRAG_RERANKER_ENABLED=true`. Restart both processes with matching embedding settings and reprocess existing documents after changing the embedding identity. See [development](development.md#optional-semantic-models).
- **Tests:** Run `uv run --locked pytest`. For database tests, set `ATLASRAG_TEST_DATABASE_URL` to a disposable database ending in `_integration`, using `postgresql+psycopg://`. Without it, tests requiring PostgreSQL skip.
- **Readiness returns 503:** Check the connection string, pgvector installation, and migration logs or `alembic current`. If `live` also fails, verify that the API started and that the host and port match.
- **Uploads stay queued:** Check worker logs and confirm both processes use the same database, storage root, and embedding settings. For failed jobs, inspect `last_error_code` in the job response. Semantic indexing and vector search need cached model weights and the optional dependencies.

For production settings, backups, metrics, and recovery, see [operations](operations.md). For request bodies and everyday tasks, continue to [Use AtlasRAG](use_atlasrag.md).
