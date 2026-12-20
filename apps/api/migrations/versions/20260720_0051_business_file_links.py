"""Link existing business file records to immutable ledger versions."""

from collections.abc import Sequence
import hashlib

import sqlalchemy as sa
from alembic import op


revision: str = "20260720_0051"
down_revision: str | Sequence[str] | None = "20260720_0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _identifier(prefix: str, *parts: str) -> str:
    value = "_".join((prefix, *parts))
    if len(value) <= 63:
        return value
    digest = hashlib.sha256(value.encode("ascii")).hexdigest()[:8]
    return f"{value[:54]}_{digest}"


def _add_file_link_columns(
    table_name: str,
    *,
    object_column: str = "storage_object_id",
    version_column: str = "version_id",
) -> None:
    with op.batch_alter_table(table_name) as batch:
        batch.add_column(sa.Column(object_column, sa.String(length=36), nullable=True))
        batch.add_column(sa.Column(version_column, sa.String(length=36), nullable=True))
        batch.create_index(_identifier("ix", table_name, object_column), [object_column])
        batch.create_index(_identifier("ix", table_name, version_column), [version_column])
        batch.create_foreign_key(
            _identifier("fk", table_name, object_column, "storage_objects"),
            "storage_objects",
            [object_column],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            _identifier("fk", table_name, version_column, "storage_file_versions"),
            "storage_file_versions",
            [version_column],
            ["id"],
            ondelete="SET NULL",
        )


def _drop_file_link_columns(
    table_name: str,
    *,
    object_column: str = "storage_object_id",
    version_column: str = "version_id",
) -> None:
    with op.batch_alter_table(table_name) as batch:
        batch.drop_constraint(
            _identifier("fk", table_name, version_column, "storage_file_versions"),
            type_="foreignkey",
        )
        batch.drop_constraint(
            _identifier("fk", table_name, object_column, "storage_objects"),
            type_="foreignkey",
        )
        batch.drop_index(_identifier("ix", table_name, version_column))
        batch.drop_index(_identifier("ix", table_name, object_column))
        batch.drop_column(version_column)
        batch.drop_column(object_column)


def upgrade() -> None:
    _add_file_link_columns("generated_files")
    _add_file_link_columns(
        "document_jobs",
        object_column="result_storage_object_id",
        version_column="result_version_id",
    )
    _add_file_link_columns("contract_attachment_files")
    _add_file_link_columns(
        "contract_attachment_files",
        object_column="docx_storage_object_id",
        version_column="docx_version_id",
    )
    _add_file_link_columns(
        "contract_attachment_batches",
        object_column="archive_storage_object_id",
        version_column="archive_version_id",
    )
    _add_file_link_columns("packing_detail_files")
    _add_file_link_columns("contract_files")
    _add_file_link_columns("inbound_order_document_results")
    _add_file_link_columns(
        "inbound_order_generation_batches",
        object_column="archive_storage_object_id",
        version_column="archive_version_id",
    )
    with op.batch_alter_table("inbound_order_generation_batches") as batch:
        batch.add_column(sa.Column("request_id", sa.String(length=128), nullable=True))
        batch.create_index(
            "ix_inbound_order_generation_batches_request_id",
            ["request_id"],
        )
    _add_file_link_columns(
        "business_pi_records",
        object_column="current_pdf_storage_object_id",
        version_column="current_pdf_version_id",
    )
    _add_file_link_columns(
        "business_pi_records",
        object_column="current_xlsx_storage_object_id",
        version_column="current_xlsx_version_id",
    )


def downgrade() -> None:
    _drop_file_link_columns(
        "business_pi_records",
        object_column="current_xlsx_storage_object_id",
        version_column="current_xlsx_version_id",
    )
    with op.batch_alter_table("inbound_order_generation_batches") as batch:
        batch.drop_index("ix_inbound_order_generation_batches_request_id")
        batch.drop_column("request_id")
    _drop_file_link_columns(
        "business_pi_records",
        object_column="current_pdf_storage_object_id",
        version_column="current_pdf_version_id",
    )
    _drop_file_link_columns(
        "inbound_order_generation_batches",
        object_column="archive_storage_object_id",
        version_column="archive_version_id",
    )
    _drop_file_link_columns("inbound_order_document_results")
    _drop_file_link_columns("contract_files")
    _drop_file_link_columns("packing_detail_files")
    _drop_file_link_columns(
        "contract_attachment_batches",
        object_column="archive_storage_object_id",
        version_column="archive_version_id",
    )
    _drop_file_link_columns(
        "contract_attachment_files",
        object_column="docx_storage_object_id",
        version_column="docx_version_id",
    )
    _drop_file_link_columns("contract_attachment_files")
    _drop_file_link_columns(
        "document_jobs",
        object_column="result_storage_object_id",
        version_column="result_version_id",
    )
    _drop_file_link_columns("generated_files")
