from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260630_0039"
down_revision: str | None = "20260625_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("factory_profiles") as batch_op:
        batch_op.add_column(sa.Column("full_name", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("production_address", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("unified_social_credit_code", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("payment_name", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("bank_account", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("bank_name", sa.Text(), nullable=True))
        batch_op.drop_column("aliases")
        batch_op.drop_column("category_tags")
        batch_op.drop_column("remark")
    op.create_index(
        "ix_factory_profiles_unified_social_credit_code",
        "factory_profiles",
        ["unified_social_credit_code"],
    )
    op.create_index("ix_factory_profiles_bank_account", "factory_profiles", ["bank_account"])

    with op.batch_alter_table("factory_profile_attachments") as batch_op:
        batch_op.add_column(
            sa.Column(
                "recognition_status",
                sa.String(length=32),
                nullable=False,
                server_default="not_recognized",
            )
        )
        batch_op.add_column(sa.Column("last_recognized_at", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("last_recognition_run_id", sa.String(length=36), nullable=True))
    op.create_index(
        "ix_factory_profile_attachments_recognition_status",
        "factory_profile_attachments",
        ["recognition_status"],
    )
    op.create_index(
        "ix_factory_profile_attachments_last_recognized_at",
        "factory_profile_attachments",
        ["last_recognized_at"],
    )
    op.create_index(
        "ix_factory_profile_attachments_last_recognition_run_id",
        "factory_profile_attachments",
        ["last_recognition_run_id"],
    )

    op.create_table(
        "factory_profile_recognition_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("factory_profile_id", sa.String(length=36), nullable=False),
        sa.Column("attachment_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=128), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_snapshot", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("raw_result", sa.JSON(), nullable=True),
        sa.Column("extracted_fields", sa.JSON(), nullable=False),
        sa.Column("auto_applied_fields", sa.JSON(), nullable=False),
        sa.Column("conflict_fields", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("completed_at", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["attachment_id"], ["factory_profile_attachments.id"]),
        sa.ForeignKeyConstraint(["factory_profile_id"], ["factory_profiles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_factory_profile_id",
        "factory_profile_recognition_runs",
        ["factory_profile_id"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_attachment_id",
        "factory_profile_recognition_runs",
        ["attachment_id"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_provider",
        "factory_profile_recognition_runs",
        ["provider"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_model",
        "factory_profile_recognition_runs",
        ["model"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_status",
        "factory_profile_recognition_runs",
        ["status"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_created_at",
        "factory_profile_recognition_runs",
        ["created_at"],
    )
    op.create_index(
        "ix_factory_profile_recognition_runs_completed_at",
        "factory_profile_recognition_runs",
        ["completed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_factory_profile_recognition_runs_completed_at", table_name="factory_profile_recognition_runs")
    op.drop_index("ix_factory_profile_recognition_runs_created_at", table_name="factory_profile_recognition_runs")
    op.drop_index("ix_factory_profile_recognition_runs_status", table_name="factory_profile_recognition_runs")
    op.drop_index("ix_factory_profile_recognition_runs_model", table_name="factory_profile_recognition_runs")
    op.drop_index("ix_factory_profile_recognition_runs_provider", table_name="factory_profile_recognition_runs")
    op.drop_index("ix_factory_profile_recognition_runs_attachment_id", table_name="factory_profile_recognition_runs")
    op.drop_index(
        "ix_factory_profile_recognition_runs_factory_profile_id",
        table_name="factory_profile_recognition_runs",
    )
    op.drop_table("factory_profile_recognition_runs")

    op.drop_index(
        "ix_factory_profile_attachments_last_recognition_run_id",
        table_name="factory_profile_attachments",
    )
    op.drop_index("ix_factory_profile_attachments_last_recognized_at", table_name="factory_profile_attachments")
    op.drop_index("ix_factory_profile_attachments_recognition_status", table_name="factory_profile_attachments")
    with op.batch_alter_table("factory_profile_attachments") as batch_op:
        batch_op.drop_column("last_recognition_run_id")
        batch_op.drop_column("last_recognized_at")
        batch_op.drop_column("recognition_status")

    op.drop_index("ix_factory_profiles_bank_account", table_name="factory_profiles")
    op.drop_index("ix_factory_profiles_unified_social_credit_code", table_name="factory_profiles")
    with op.batch_alter_table("factory_profiles") as batch_op:
        batch_op.add_column(sa.Column("remark", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("category_tags", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("aliases", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.drop_column("bank_name")
        batch_op.drop_column("bank_account")
        batch_op.drop_column("payment_name")
        batch_op.drop_column("unified_social_credit_code")
        batch_op.drop_column("production_address")
        batch_op.drop_column("full_name")
