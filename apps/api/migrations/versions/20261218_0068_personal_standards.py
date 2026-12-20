"""Personal category and product defaults, independent pinned image ownership."""

import os

from alembic import op
import sqlalchemy as sa

revision = "20261218_0068"
down_revision = "20261217_0067"
branch_labels = depends_on = None

CATEGORY = "contract_attachment_category_defaults"
PRODUCT = "product_attachment_defaults"


def upgrade():
    from mu_contract_api.modules.products.standard_migration import apply

    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        op.execute(
            "LOCK TABLE contract_attachment_category_defaults, product_attachment_defaults, accounts, business_ownership, storage_object_links IN SHARE ROW EXCLUSIVE MODE"
        )
    for name in (CATEGORY, PRODUCT):
        with op.batch_alter_table(name) as b:
            b.add_column(
                sa.Column("owner_account_id", sa.String(36), nullable=False, server_default="")
            )
            b.add_column(sa.Column("image_bindings", sa.JSON, nullable=False, server_default="{}"))
            if name == CATEGORY:
                b.add_column(sa.Column("audience", sa.JSON, nullable=False, server_default="{}"))
                b.drop_constraint(
                    "uq_contract_attachment_category_defaults_category", type_="unique"
                )
                b.create_unique_constraint(
                    "uq_standard_owner_category", ["owner_account_id", "category"]
                )
            else:
                b.drop_constraint("uq_product_attachment_defaults_product_customer", type_="unique")
                b.create_unique_constraint(
                    "uq_personal_product_customer",
                    ["product_id", "customer_key", "owner_account_id"],
                )
                b.create_index(
                    "uq_personal_product_no_customer",
                    ["owner_account_id", "product_id"],
                    unique=True,
                    postgresql_where=sa.text("customer_key IS NULL"),
                    sqlite_where=sa.text("customer_key IS NULL"),
                )
    if op.get_context().as_sql:
        op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM product_attachment_defaults) OR EXISTS (SELECT 1 FROM contract_attachment_category_defaults)
        OR EXISTS (SELECT 1 FROM audit_logs WHERE action='staff.ownership.migrated')
        THEN RAISE EXCEPTION '0068 requires online, reviewed migration'; END IF; END $$""")
        return
    apply(conn, os.getenv("MU_CONTRACT_STANDARDS_PREVIEW_DIGEST"))


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM audit_logs WHERE action='standards.migration.0068' LIMIT 1")
    ):
        raise RuntimeError(
            "Private standards enabled. Use the closed-window snapshot or fix forward."
        )
    for name in (CATEGORY, PRODUCT):
        with op.batch_alter_table(name) as b:
            if name == CATEGORY:
                b.drop_constraint("uq_standard_owner_category", type_="unique")
                b.create_unique_constraint(
                    "uq_contract_attachment_category_defaults_category", ["category"]
                )
                b.drop_column("audience")
            else:
                b.drop_index("uq_personal_product_no_customer")
                b.drop_constraint("uq_personal_product_customer", type_="unique")
                b.create_unique_constraint(
                    "uq_product_attachment_defaults_product_customer",
                    ["product_id", "customer_key"],
                )
            b.drop_column("image_bindings")
            b.drop_column("owner_account_id")
