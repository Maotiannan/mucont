from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0006"
down_revision: str | None = "20260515_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "generated_files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("output_kind", sa.String(length=64), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=64), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.Column("document_job_id", sa.String(length=36), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["document_job_id"], ["document_jobs.id"]),
        sa.ForeignKeyConstraint(["created_by_account_id"], ["accounts.id"]),
    )
    for column in [
        "output_kind",
        "object_type",
        "object_id",
        "storage_path",
        "mime_type",
        "file_hash",
        "document_job_id",
        "created_by_account_id",
        "created_at",
    ]:
        op.create_index(
            f"ix_generated_files_{column}",
            "generated_files",
            [column],
            unique=column == "storage_path",
        )

    op.create_table(
        "attachment_template_categories",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("required_fields", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index(
        "ix_attachment_template_categories_category",
        "attachment_template_categories",
        ["category"],
        unique=True,
    )
    op.create_index(
        "ix_attachment_template_categories_active",
        "attachment_template_categories",
        ["active"],
    )


def downgrade() -> None:
    op.drop_index("ix_attachment_template_categories_active", table_name="attachment_template_categories")
    op.drop_index("ix_attachment_template_categories_category", table_name="attachment_template_categories")
    op.drop_table("attachment_template_categories")

    for column in [
        "created_at",
        "created_by_account_id",
        "document_job_id",
        "file_hash",
        "mime_type",
        "storage_path",
        "object_id",
        "object_type",
        "output_kind",
    ]:
        op.drop_index(f"ix_generated_files_{column}", table_name="generated_files")
    op.drop_table("generated_files")
