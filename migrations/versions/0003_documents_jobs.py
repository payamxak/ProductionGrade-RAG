"""Add tenant-scoped documents and durable ingestion jobs."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("safe_filename", sa.String(120), nullable=False),
        sa.Column("mime_type", sa.String(120), nullable=False),
        sa.Column("file_extension", sa.String(12), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(65), nullable=False),
        sa.Column("status", sa.String(12), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("parser_name", sa.String(50)),
        sa.Column("parser_version", sa.String(40)),
        sa.Column("page_count", sa.Integer()),
        sa.Column(
            "extracted_char_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("error_code", sa.String(50)),
        sa.Column("error_message_safe", sa.String(240)),
        sa.Column("indexed_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        *timestamps(),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_documents_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_user_id"],
            ["users.id"],
            name=op.f("fk_documents_uploaded_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("file_size_bytes > 0", name=op.f("ck_documents_positive_size")),
        sa.CheckConstraint(
            "status IN ('queued','processing','indexed','failed','deleting','deleted')",
            name=op.f("ck_documents_valid_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_documents_storage_key")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_documents_workspace_id")),
    )
    op.create_index(
        "ix_documents_workspace_status", "documents", ["workspace_id", "status", "created_at"]
    )
    op.create_index("ix_documents_uploader", "documents", ["uploaded_by_user_id"])
    op.create_index(
        "uq_documents_workspace_hash",
        "documents",
        ["workspace_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("status <> 'deleted'"),
    )
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(12), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(50)),
        sa.Column("last_error_safe", sa.String(240)),
        *timestamps(),
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["documents.workspace_id", "documents.id"],
            name=op.f("fk_ingestion_jobs_workspace_id_documents"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed','retrying','cancelled')",
            name=op.f("ck_ingestion_jobs_valid_status"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND max_attempts > 0 AND attempt_count <= max_attempts",
            name=op.f("ck_ingestion_jobs_valid_attempts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_jobs")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_ingestion_jobs_idempotency_key")),
    )
    op.create_index("ix_jobs_queue", "ingestion_jobs", ["status", "available_at", "created_at"])
    op.create_index(
        "ix_jobs_workspace_document",
        "ingestion_jobs",
        ["workspace_id", "document_id", "created_at"],
    )
    op.create_index(
        "uq_jobs_active_document",
        "ingestion_jobs",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','running','retrying')"),
    )


def downgrade() -> None:
    op.drop_table("ingestion_jobs")
    op.drop_table("documents")
