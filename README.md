# AtlasRAG

AtlasRAG is a Python 3.12 document search and question-answering platform. Its FastAPI application and ingestion worker share PostgreSQL with pgvector. It supports workspace roles, PDF/DOCX/TXT/Markdown uploads, hybrid search, source citations, private conversations and feedback. The default generator extracts supported source text locally.

[Run AtlasRAG](docs/run_atlasrag.md) · [Use AtlasRAG](docs/use_atlasrag.md) · [Modules and algorithms](docs/modules.md)

[Architecture](docs/architecture.md) · [API](docs/api.md) · [Security](docs/security.md) · [Implementation plan](docs/implementation_plan.md)

## Quick start

Install Python 3.12, uv and Docker with a running Linux engine. From this directory:

```sh
uv sync --locked --python 3.12
docker compose up --build -d --wait
uv run --locked python scripts/create_demo_data.py
uv run --locked python scripts/run_evaluation.py
```

Compose starts PostgreSQL, Redis, a migration job, the API and the worker. Visit [the Atlas chat workspace](http://127.0.0.1:8000/) to try the sample library or create an account and upload your own documents. Development OpenAPI remains available at `http://127.0.0.1:8000/docs`. Compose uses hashing embeddings and the extractive generator. The demo registers an isolated account, uploads synthetic documents and prints a grounded answer. Use a disposable database for demos and evaluation.

This host could verify the native stack and validate Compose configuration. Its Docker Linux engine was unavailable. See [native setup](docs/development.md), [handoff](docs/engineering_handoff.md) and [operations](docs/operations.md).

## Tests and results

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src
uv run --locked pytest
```

Set `ATLASRAG_TEST_DATABASE_URL` to a disposable PostgreSQL database ending in `_integration` for real database, isolation and end-to-end tests. CI provisions it and is configured to exercise Compose.

- [Evaluation method](docs/evaluation.md), [hash baseline](evals/results/native-release/evaluation.md) and [CPU model baseline](evals/results/native-semantic/evaluation.md)
- [Load smoke and resource samples](evals/results/native-hashing/performance/README.md)
- [Optional semantic models](docs/development.md)

There is no OCR or spreadsheet parser. The small corpus and load smoke do not establish production quality or capacity.
