"""Store versioned chunk metadata and fixed-size embeddings."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "parser_warnings", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )
    op.create_table(
        "chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count_estimate", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.Column("section_title", sa.String(240)),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("metadata", JSONB(), nullable=False),
        sa.Column("embedding_model", sa.String(256), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["documents.workspace_id", "documents.id"],
            ondelete="CASCADE",
            name=op.f("fk_chunks_workspace_id_documents"),
        ),
        sa.CheckConstraint("token_count_estimate > 0", name=op.f("ck_chunks_positive_tokens")),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name=op.f("ck_chunks_valid_offsets")
        ),
        sa.UniqueConstraint(
            "workspace_id", "document_id", "chunk_index", name=op.f("uq_chunks_workspace_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
    )
    op.execute("""
        INSERT INTO ingestion_jobs (id, workspace_id, document_id, idempotency_key)
        SELECT gen_random_uuid(), doc.workspace_id, doc.id, gen_random_uuid()
        FROM documents doc WHERE doc.status = 'processing'
          AND EXISTS (SELECT 1 FROM parsed_segments seg WHERE seg.document_id = doc.id)
          AND NOT EXISTS (SELECT 1 FROM ingestion_jobs job WHERE job.document_id = doc.id
                          AND job.status IN ('pending','running','retrying'))
    """)


def downgrade() -> None:
    op.drop_table("chunks")
    op.drop_column("documents", "parser_warnings")
