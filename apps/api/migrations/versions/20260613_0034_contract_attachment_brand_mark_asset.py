"""Add first-class contract attachment brand mark binding."""

import sqlalchemy as sa
from alembic import op

revision: str = "20260613_0034"
down_revision: str | None = "20260609_0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "contract_attachment_templates",
        sa.Column("brand_mark_asset_id", sa.String(length=36), nullable=True),
    )
    op.create_index(
        "ix_contract_attachment_templates_brand_mark_asset_id",
        "contract_attachment_templates",
        ["brand_mark_asset_id"],
    )
    op.create_foreign_key(
        "fk_contract_attachment_templates_brand_mark_asset_id",
        "contract_attachment_templates",
        "contract_graphic_assets",
        ["brand_mark_asset_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_contract_attachment_templates_brand_mark_asset_id",
        "contract_attachment_templates",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_contract_attachment_templates_brand_mark_asset_id",
        table_name="contract_attachment_templates",
    )
    op.drop_column("contract_attachment_templates", "brand_mark_asset_id")
