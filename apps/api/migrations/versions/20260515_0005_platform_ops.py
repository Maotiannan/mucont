from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0005"
down_revision: str | None = "20260515_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_setting_definitions",
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("value_type", sa.String(length=32), nullable=False),
        sa.Column("default_value", sa.JSON(), nullable=True),
        sa.Column("group", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_secret", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("ix_platform_setting_definitions_value_type", "platform_setting_definitions", ["value_type"])
    op.create_index("ix_platform_setting_definitions_group", "platform_setting_definitions", ["group"])
    op.create_index("ix_platform_setting_definitions_is_secret", "platform_setting_definitions", ["is_secret"])

    op.create_table(
        "platform_setting_values",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_id", sa.String(length=64), nullable=True),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["key"], ["platform_setting_definitions.key"]),
        sa.ForeignKeyConstraint(["updated_by_account_id"], ["accounts.id"]),
    )
    op.create_index("ix_platform_setting_values_key", "platform_setting_values", ["key"])
    op.create_index("ix_platform_setting_values_scope_type", "platform_setting_values", ["scope_type"])
    op.create_index("ix_platform_setting_values_scope_id", "platform_setting_values", ["scope_id"])
    op.create_index("ix_platform_setting_values_updated_by_account_id", "platform_setting_values", ["updated_by_account_id"])
    op.create_index("ix_platform_setting_values_updated_at", "platform_setting_values", ["updated_at"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("actor_account_id", sa.String(length=36), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=64), nullable=False),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["actor_account_id"], ["accounts.id"]),
    )
    for column in [
        "actor_account_id",
        "action",
        "object_type",
        "object_id",
        "correlation_id",
        "created_at",
    ]:
        op.create_index(f"ix_audit_logs_{column}", "audit_logs", [column])

    op.create_table(
        "storage_objects",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("linked_object_type", sa.String(length=64), nullable=True),
        sa.Column("linked_object_id", sa.String(length=64), nullable=True),
        sa.Column("created_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("deleted_at", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["created_by_account_id"], ["accounts.id"]),
    )
    op.create_index("ix_storage_objects_storage_path", "storage_objects", ["storage_path"], unique=True)
    for column in [
        "file_hash",
        "linked_object_type",
        "linked_object_id",
        "created_by_account_id",
        "created_at",
        "deleted_at",
    ]:
        op.create_index(f"ix_storage_objects_{column}", "storage_objects", [column])

    op.create_table(
        "document_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload_snapshot", sa.JSON(), nullable=False),
        sa.Column("requested_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("result_file_path", sa.String(length=512), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["requested_by_account_id"], ["accounts.id"]),
    )
    for column in [
        "job_type",
        "object_type",
        "object_id",
        "status",
        "requested_by_account_id",
        "created_at",
        "updated_at",
    ]:
        op.create_index(f"ix_document_jobs_{column}", "document_jobs", [column])

    op.create_table(
        "notification_templates",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("subject_template", sa.Text(), nullable=True),
        sa.Column("body_template", sa.Text(), nullable=False),
        sa.Column("required_variables", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    for column in ["key", "channel", "language", "enabled"]:
        op.create_index(f"ix_notification_templates_{column}", "notification_templates", [column])
    op.create_index(
        "ux_notification_templates_key_channel_language",
        "notification_templates",
        ["key", "channel", "language"],
        unique=True,
    )

    op.create_table(
        "notification_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("template_key", sa.String(length=128), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("recipient_account_id", sa.String(length=36), nullable=True),
        sa.Column("object_type", sa.String(length=64), nullable=True),
        sa.Column("object_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("skip_reason", sa.Text(), nullable=True),
        sa.Column("payload_snapshot", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("sent_at", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["recipient_account_id"], ["accounts.id"]),
    )
    for column in [
        "template_key",
        "channel",
        "language",
        "recipient_account_id",
        "object_type",
        "object_id",
        "status",
        "created_at",
        "sent_at",
    ]:
        op.create_index(f"ix_notification_events_{column}", "notification_events", [column])


def downgrade() -> None:
    for column in [
        "sent_at",
        "created_at",
        "status",
        "object_id",
        "object_type",
        "recipient_account_id",
        "language",
        "channel",
        "template_key",
    ]:
        op.drop_index(f"ix_notification_events_{column}", table_name="notification_events")
    op.drop_table("notification_events")

    op.drop_index("ux_notification_templates_key_channel_language", table_name="notification_templates")
    for column in ["enabled", "language", "channel", "key"]:
        op.drop_index(f"ix_notification_templates_{column}", table_name="notification_templates")
    op.drop_table("notification_templates")

    for column in [
        "updated_at",
        "created_at",
        "requested_by_account_id",
        "status",
        "object_id",
        "object_type",
        "job_type",
    ]:
        op.drop_index(f"ix_document_jobs_{column}", table_name="document_jobs")
    op.drop_table("document_jobs")

    for column in [
        "deleted_at",
        "created_at",
        "created_by_account_id",
        "linked_object_id",
        "linked_object_type",
        "file_hash",
    ]:
        op.drop_index(f"ix_storage_objects_{column}", table_name="storage_objects")
    op.drop_index("ix_storage_objects_storage_path", table_name="storage_objects")
    op.drop_table("storage_objects")

    for column in [
        "created_at",
        "correlation_id",
        "object_id",
        "object_type",
        "action",
        "actor_account_id",
    ]:
        op.drop_index(f"ix_audit_logs_{column}", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("ix_platform_setting_values_updated_at", table_name="platform_setting_values")
    op.drop_index("ix_platform_setting_values_updated_by_account_id", table_name="platform_setting_values")
    op.drop_index("ix_platform_setting_values_scope_id", table_name="platform_setting_values")
    op.drop_index("ix_platform_setting_values_scope_type", table_name="platform_setting_values")
    op.drop_index("ix_platform_setting_values_key", table_name="platform_setting_values")
    op.drop_table("platform_setting_values")

    op.drop_index("ix_platform_setting_definitions_is_secret", table_name="platform_setting_definitions")
    op.drop_index("ix_platform_setting_definitions_group", table_name="platform_setting_definitions")
    op.drop_index("ix_platform_setting_definitions_value_type", table_name="platform_setting_definitions")
    op.drop_table("platform_setting_definitions")
