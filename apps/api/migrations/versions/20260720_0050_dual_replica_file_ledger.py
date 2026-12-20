"""Add the transactional R2 and NAS dual-replica file ledger."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260720_0050"
down_revision: str | Sequence[str] | None = "20260719_0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("storage_objects") as batch:
        batch.alter_column(
            "file_size",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=False,
        )
        batch.add_column(sa.Column("active_version_id", sa.String(length=36), nullable=True))
        batch.add_column(
            sa.Column(
                "lifecycle_state",
                sa.String(length=32),
                nullable=False,
                server_default="legacy",
            )
        )
        batch.add_column(sa.Column("recovery_deadline_at", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("updated_at", sa.String(length=64), nullable=True))
        batch.create_index("ix_storage_objects_active_version_id", ["active_version_id"])
        batch.create_index("ix_storage_objects_lifecycle_state", ["lifecycle_state"])
        batch.create_index("ix_storage_objects_recovery_deadline_at", ["recovery_deadline_at"])
        batch.create_index("ix_storage_objects_updated_at", ["updated_at"])

    op.create_table(
        "storage_file_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("storage_object_id", sa.String(length=36), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.String(length=768), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("content_md5", sa.String(length=32), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("operation_scope", sa.String(length=191), nullable=False),
        sa.Column("idempotency_key", sa.String(length=191), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_account_id"],
            ["accounts.id"],
            name="fk_storage_file_versions_created_by_account_id_accounts",
        ),
        sa.ForeignKeyConstraint(
            ["storage_object_id"],
            ["storage_objects.id"],
            name="fk_storage_file_versions_storage_object_id_storage_objects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("object_key", name="uq_storage_file_versions_object_key"),
        sa.UniqueConstraint(
            "operation_scope",
            "idempotency_key",
            name="uq_storage_file_versions_operation_idempotency",
        ),
        sa.UniqueConstraint(
            "storage_object_id",
            "version_no",
            name="uq_storage_file_versions_object_version",
        ),
    )
    _indexes(
        "storage_file_versions",
        "storage_object_id",
        "object_key",
        "sha256",
        "status",
        "operation_scope",
        "created_by_account_id",
        "created_at",
        "confirmed_at",
    )

    op.create_table(
        "storage_object_links",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("storage_object_id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("owner_type", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.Column("link_key", sa.String(length=128), nullable=False),
        sa.Column("link_kind", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["storage_object_id"],
            ["storage_objects.id"],
            name="fk_storage_object_links_storage_object_id_storage_objects",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["storage_file_versions.id"],
            name="fk_storage_object_links_version_id_storage_file_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_type",
            "owner_id",
            "role",
            "link_key",
            "link_kind",
            "version_id",
            name="uq_storage_object_links_identity_version",
        ),
    )
    _indexes(
        "storage_object_links",
        "storage_object_id",
        "version_id",
        "owner_type",
        "owner_id",
        "role",
        "link_kind",
        "created_at",
        "updated_at",
        "deleted_at",
    )

    op.create_table(
        "storage_file_replicas",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("replica_name", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("locator", sa.String(length=1024), nullable=False),
        sa.Column("expected_byte_size", sa.BigInteger(), nullable=False),
        sa.Column("expected_sha256", sa.String(length=64), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["storage_file_versions.id"],
            name="fk_storage_file_replicas_version_id_storage_file_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "version_id",
            "replica_name",
            name="uq_storage_file_replicas_version_name",
        ),
    )
    _indexes(
        "storage_file_replicas",
        "version_id",
        "replica_name",
        "state",
        "verified_at",
        "error_code",
        "updated_at",
    )

    op.create_table(
        "storage_file_inspections",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("inspection_kind", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("actual_byte_size", sa.BigInteger(), nullable=True),
        sa.Column("actual_sha256", sa.String(length=64), nullable=True),
        sa.Column("safe_error_code", sa.String(length=64), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["storage_file_versions.id"],
            name="fk_storage_file_inspections_version_id_storage_file_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "version_id",
            "inspection_kind",
            name="uq_storage_file_inspections_version_kind",
        ),
    )
    _indexes(
        "storage_file_inspections",
        "version_id",
        "inspection_kind",
        "status",
        "inspected_at",
    )

    op.create_table(
        "storage_upload_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("actor_account_id", sa.String(length=36), nullable=True),
        sa.Column("upload_kind", sa.String(length=32), nullable=False),
        sa.Column("owner_type", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("owner_role", sa.String(length=64), nullable=False),
        sa.Column("owner_link_key", sa.String(length=128), nullable=False),
        sa.Column("owner_link_kind", sa.String(length=32), nullable=False),
        sa.Column("client_upload_id", sa.String(length=191), nullable=False),
        sa.Column("max_bytes", sa.BigInteger(), nullable=False),
        sa.Column("target_replica", sa.String(length=16), nullable=False),
        sa.Column("transfer_kind", sa.String(length=32), nullable=False),
        sa.Column("provider_upload_id", sa.String(length=512), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("expected_byte_size", sa.BigInteger(), nullable=False),
        sa.Column("expected_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_md5", sa.String(length=32), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_account_id"],
            ["accounts.id"],
            name="fk_storage_upload_sessions_actor_account_id_accounts",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["storage_file_versions.id"],
            name="fk_storage_upload_sessions_version_id_storage_file_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "actor_account_id",
            "client_upload_id",
            name="uq_storage_upload_sessions_actor_client",
        ),
        sa.UniqueConstraint("version_id", name="uq_storage_upload_sessions_version_id"),
    )
    _indexes(
        "storage_upload_sessions",
        "version_id",
        "actor_account_id",
        "upload_kind",
        "owner_type",
        "owner_id",
        "client_upload_id",
        "target_replica",
        "transfer_kind",
        "state",
        "expires_at",
        "created_at",
        "updated_at",
    )

    op.create_table(
        "storage_upload_parts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("upload_session_id", sa.String(length=36), nullable=False),
        sa.Column("part_number", sa.Integer(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=False),
        sa.Column("etag", sa.String(length=256), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["upload_session_id"],
            ["storage_upload_sessions.id"],
            name="fk_storage_upload_parts_session_upload_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "upload_session_id",
            "part_number",
            name="uq_storage_upload_parts_session_number",
        ),
    )
    _indexes("storage_upload_parts", "upload_session_id", "state", "updated_at")

    op.create_table(
        "storage_sync_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("source_replica", sa.String(length=16), nullable=True),
        sa.Column("destination_replica", sa.String(length=16), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["storage_file_versions.id"],
            name="fk_storage_sync_jobs_version_id_storage_file_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key", name="uq_storage_sync_jobs_dedupe_key"),
    )
    _indexes(
        "storage_sync_jobs",
        "version_id",
        "action",
        "state",
        "dedupe_key",
        "next_attempt_at",
        "lease_owner",
        "lease_expires_at",
        "last_error_code",
        "created_at",
        "updated_at",
        "completed_at",
    )

    op.create_table(
        "storage_replica_runtime",
        sa.Column("replica_name", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("replica_name"),
    )
    _indexes("storage_replica_runtime", "state", "updated_at")

    op.create_table(
        "storage_worker_heartbeats",
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("active_job_count", sa.Integer(), nullable=False),
        sa.Column("maintenance_paused", sa.Boolean(), nullable=False),
        sa.Column("nas_state", sa.String(length=32), nullable=False),
        sa.Column("r2_state", sa.String(length=32), nullable=False),
        sa.Column("oldest_pending_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("safe_error_code", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    _indexes("storage_worker_heartbeats", "heartbeat_at")


def downgrade() -> None:
    for table in (
        "storage_worker_heartbeats",
        "storage_replica_runtime",
        "storage_sync_jobs",
        "storage_upload_parts",
        "storage_upload_sessions",
        "storage_file_inspections",
        "storage_file_replicas",
        "storage_object_links",
        "storage_file_versions",
    ):
        op.drop_table(table)

    with op.batch_alter_table("storage_objects") as batch:
        batch.drop_index("ix_storage_objects_updated_at")
        batch.drop_index("ix_storage_objects_recovery_deadline_at")
        batch.drop_index("ix_storage_objects_lifecycle_state")
        batch.drop_index("ix_storage_objects_active_version_id")
        batch.drop_column("updated_at")
        batch.drop_column("recovery_deadline_at")
        batch.drop_column("lifecycle_state")
        batch.drop_column("active_version_id")
        batch.alter_column(
            "file_size",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=False,
        )


def _indexes(table: str, *columns: str) -> None:
    for column in columns:
        op.create_index(f"ix_{table}_{column}", table, [column], unique=False)
