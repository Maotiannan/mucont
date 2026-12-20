"""Persist PI line identity through purchase lines and attachment files."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260702_0040"
down_revision: str | None = "20260630_0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("purchase_order_lines") as batch_op:
        batch_op.add_column(sa.Column("source_pi_line_id", sa.String(length=128), nullable=True))
    op.create_index(
        "ix_purchase_order_lines_source_pi_line_id",
        "purchase_order_lines",
        ["source_pi_line_id"],
    )

    op.create_table(
        "contract_attachment_file_lines",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("file_id", sa.String(length=36), nullable=False),
        sa.Column("purchase_order_line_id", sa.String(length=36), nullable=False),
        sa.Column("source_pi_id", sa.String(length=128), nullable=False),
        sa.Column("source_pi_line_id", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["contract_attachment_files.id"]),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "file_id",
            "purchase_order_line_id",
            name="uq_attachment_file_purchase_line",
        ),
    )
    for column in [
        "file_id",
        "purchase_order_line_id",
        "source_pi_id",
        "source_pi_line_id",
    ]:
        op.create_index(
            f"ix_contract_attachment_file_lines_{column}",
            "contract_attachment_file_lines",
            [column],
        )


def downgrade() -> None:
    for column in [
        "source_pi_line_id",
        "source_pi_id",
        "purchase_order_line_id",
        "file_id",
    ]:
        op.drop_index(
            f"ix_contract_attachment_file_lines_{column}",
            table_name="contract_attachment_file_lines",
        )
    op.drop_table("contract_attachment_file_lines")

    op.drop_index(
        "ix_purchase_order_lines_source_pi_line_id",
        table_name="purchase_order_lines",
    )
    with op.batch_alter_table("purchase_order_lines") as batch_op:
        batch_op.drop_column("source_pi_line_id")
