"""Add product attachment inheritance and PI large-image preferences."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260714_0047"
down_revision: str | None = "20260707_0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("product_attachment_defaults") as batch_op:
        batch_op.add_column(
            sa.Column("override_fields", sa.JSON(), nullable=False, server_default="[]")
        )
    with op.batch_alter_table("product_overrides") as batch_op:
        batch_op.add_column(sa.Column("pi_large_image_override", sa.Boolean(), nullable=True))
    with op.batch_alter_table("contract_attachment_category_defaults") as batch_op:
        batch_op.add_column(sa.Column("delivery_place", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("color_quantity_note", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "show_color_quantity_note",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(
            sa.Column("packing_image_paths", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(sa.Column("side_mark_image_path", sa.Text(), nullable=True))
    op.create_table(
        "product_category_display_preferences",
        sa.Column("category", sa.String(length=255), nullable=False),
        sa.Column(
            "pi_large_image_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("category"),
    )
    _normalize_product_specification_and_packing()


def downgrade() -> None:
    op.drop_table("product_category_display_preferences")
    with op.batch_alter_table("contract_attachment_category_defaults") as batch_op:
        batch_op.drop_column("side_mark_image_path")
        batch_op.drop_column("packing_image_paths")
        batch_op.drop_column("show_color_quantity_note")
        batch_op.drop_column("color_quantity_note")
        batch_op.drop_column("delivery_place")
    with op.batch_alter_table("product_overrides") as batch_op:
        batch_op.drop_column("pi_large_image_override")
    with op.batch_alter_table("product_attachment_defaults") as batch_op:
        batch_op.drop_column("override_fields")


def _normalize_product_specification_and_packing() -> None:
    overrides = sa.table(
        "product_overrides",
        sa.column("display_specification", sa.Text()),
        sa.column("english_specification", sa.Text()),
        sa.column("chinese_specification", sa.Text()),
        sa.column("packing", sa.Text()),
        sa.column("english_packing", sa.Text()),
        sa.column("chinese_packing", sa.Text()),
    )
    legacy_specification = _normalized_text(overrides.c.display_specification)
    chinese_specification = _normalized_text(overrides.c.chinese_specification)
    legacy_packing = _normalized_text(overrides.c.packing)
    chinese_packing = _normalized_text(overrides.c.chinese_packing)
    op.execute(
        overrides.update().values(
            display_specification=None,
            chinese_specification=sa.func.coalesce(legacy_specification, chinese_specification),
            packing=None,
            chinese_packing=sa.func.coalesce(legacy_packing, chinese_packing),
        )
    )


def _normalized_text(column: sa.ColumnElement[str]) -> sa.ColumnElement[str | None]:
    trimmed = sa.func.trim(column, " \t\n\r")
    return sa.case(
        (sa.or_(trimmed == "", sa.func.lower(trimmed) == "null"), sa.null()),
        else_=trimmed,
    )
