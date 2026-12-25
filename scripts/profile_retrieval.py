import argparse
import json
from pathlib import Path

from sqlalchemy import text

from atlasrag.config import Settings
from atlasrag.db.session import make_engine
from atlasrag.embeddings import make_embedder

LEXICAL = """
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
SELECT chunks.id, ts_rank_cd(to_tsvector('english'::regconfig, chunks.text), query) AS score
FROM chunks JOIN documents
  ON documents.workspace_id = chunks.workspace_id AND documents.id = chunks.document_id
JOIN workspace_memberships memberships ON memberships.workspace_id = chunks.workspace_id,
websearch_to_tsquery('english'::regconfig, :question) AS query
WHERE chunks.workspace_id = :workspace_id AND memberships.user_id = :user_id
  AND documents.status = 'indexed' AND to_tsvector('english'::regconfig, chunks.text) @@ query
ORDER BY score DESC, chunks.id LIMIT 25
"""
VECTOR = """
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
SELECT chunks.id, chunks.embedding <=> CAST(:embedding AS vector) AS distance
FROM chunks JOIN documents
  ON documents.workspace_id = chunks.workspace_id AND documents.id = chunks.document_id
JOIN workspace_memberships memberships ON memberships.workspace_id = chunks.workspace_id
WHERE chunks.workspace_id = :workspace_id AND memberships.user_id = :user_id
  AND documents.status = 'indexed' AND chunks.embedding_model = :model
ORDER BY distance, chunks.id LIMIT 25
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Profile scoped retrieval on the local demo corpus."
    )
    parser.add_argument("--output", type=Path, default=Path(".data/retrieval-plans.json"))
    args = parser.parse_args()
    settings = Settings()
    engine = make_engine(settings.database_url)
    embedding = make_embedder(settings)
    question = "blue permits"
    params = {
        "question": question,
        "embedding": json.dumps(embedding.embed_query(question)),
        "model": embedding.model,
    }
    try:
        with engine.connect() as connection:
            workspace = connection.execute(
                text(
                    "SELECT id, created_by_user_id FROM workspaces WHERE slug LIKE 'eval-%' "
                    "ORDER BY created_at DESC LIMIT 1"
                )
            ).one()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            params.update(workspace_id=workspace.id, user_id=workspace.created_by_user_id)
            args.output.write_text(
                json.dumps(
                    {
                        "lexical": connection.scalar(text(LEXICAL), params),
                        "vector": connection.scalar(text(VECTOR), params),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
