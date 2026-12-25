"""Index the supported full text search configurations."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    for language in ("english", "simple"):
        op.create_index(
            f"ix_chunks_fts_{language}",
            "chunks",
            [sa.text(f"to_tsvector('pg_catalog.{language}'::regconfig, text)")],
            postgresql_using="gin",
        )


def downgrade() -> None:
    op.drop_index("ix_chunks_fts_simple", table_name="chunks")
    op.drop_index("ix_chunks_fts_english", table_name="chunks")
