"""Persist document generation idempotency keys and protect active executions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20261012_0055"
down_revision: str | Sequence[str] | None = "20260903_0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "document_jobs",
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
    )
    op.create_index("ix_document_jobs_idempotency_key", "document_jobs", ["idempotency_key"])
    op.create_index(
        "ux_document_jobs_active_idempotency_key",
        "document_jobs",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
        sqlite_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("ux_document_jobs_active_idempotency_key", table_name="document_jobs")
    op.drop_index("ix_document_jobs_idempotency_key", table_name="document_jobs")
    op.drop_column("document_jobs", "idempotency_key")
