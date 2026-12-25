# Development

## Native setup

1. Install Python 3.12, uv and PostgreSQL 16+ with pgvector. Create an empty application database and a disposable `atlasrag_integration` database. The migration role needs permission to enable pgvector, or have an administrator enable it in `public` first.
2. Run `uv sync --locked --python 3.12`. Copy `.env.example` to `.env`, set `ATLASRAG_DATABASE_URL` to your application database and set `ATLASRAG_EMBEDDING_PROVIDER=hashing` for the offline demo. Both processes must share storage and embedding configuration.
3. Run `uv run --locked alembic upgrade head`. In separate terminals run `uv run --locked uvicorn atlasrag.main:app --no-access-log --no-proxy-headers` and `uv run --locked python -m atlasrag.worker`.
4. Run `uv run --locked python scripts/create_demo_data.py`. Add `--base-url http://127.0.0.1:PORT/api/v1` when using a different port.

Set `ATLASRAG_TEST_DATABASE_URL` to a database ending in `_integration` with the `postgresql+psycopg` driver. Integration tests create and drop random scratch schemas and can install pgvector in `public`. Without the variable pytest skips database tests. Use `uv run pytest --cov=atlasrag --cov-report=term-missing`, `uv run ruff check .`, `uv run ruff format --check .` and `uv run mypy src`. Install hooks with `uv run pre-commit install` after initializing Git. Make schema changes with Alembic and verify `alembic check`.

## Optional semantic models

```sh
uv sync --locked --extra models --python 3.12
uv run --locked --extra models python scripts/download_models.py
```

`intfloat/multilingual-e5-small` provides 384-dimensional normalized vectors and expects query/passage prefixes. The model card reports an MIT license, 12 layers and 118M parameters. Allow about 500 MB for weights and tokenizer, plus the PyTorch runtime. CPU is the default. Add `--reranker` when downloading to cache the optional English cross-encoder `cross-encoder/ms-marco-MiniLM-L6-v2`; enable it with `ATLASRAG_RERANKER_ENABLED=true`. Requests use offline weights. Hashing is for offline smoke tests, not semantic benchmarks.

Run the API and worker with `uv run --extra models --locked ...` to preserve the optional dependencies. Use identical model identifiers in both processes. Reprocess indexed originals after changing models; vector retrieval excludes other embedding identities.

## Extension points

- Parsers implement `Parser`; register MIME and signature validation and test page/section provenance.
- Storage implements `FileStorage`; a remote adapter must stage a bounded local parser file.
- Embeddings and generation implement `Embedder` and `Generator`; validate response bounds and keep external calls opt-in.
- Retrieval stages live in `retrieval.py` and must apply scope before returning SQL candidates.
