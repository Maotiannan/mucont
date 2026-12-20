"""Separate immutable creator, transferable owner and live factory audience."""

import os

import sqlalchemy as sa
from alembic import op

revision = "20261217_0067"
down_revision = "20261215_0066"
branch_labels = depends_on = None


def upgrade():
    from mu_contract_api.modules.factories.migration import apply

    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        conn.execute(
            sa.text(
                "LOCK TABLE factory_profiles, purchase_order_lines, business_ownership, accounts, audit_logs IN SHARE ROW EXCLUSIVE MODE"
            )
        )
    with op.batch_alter_table("factory_profiles") as batch:
        batch.add_column(sa.Column("created_by_account_id", sa.String(36)))
        batch.create_foreign_key(
            "fk_factory_creator", "accounts", ["created_by_account_id"], ["id"]
        )
        batch.add_column(
            sa.Column("creator_backfilled", sa.Boolean, nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("share_scope", sa.String(16), nullable=False, server_default="OWNER_UP")
        )
    if op.get_context().as_sql:
        # Offline SQL is a schema deliverable for empty databases only. Never stamp
        # a populated installation without running the live, digest-bound backfill.
        op.execute("""
          DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM factory_profiles) OR EXISTS (SELECT 1 FROM purchase_order_lines)
            THEN RAISE EXCEPTION '0067 requires online preview and verified ownership migration';
            END IF;
          END $$""")
        return
    apply(conn, os.getenv("MU_CONTRACT_FACTORY_PREVIEW_DIGEST"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM factory_profiles LIMIT 1")):
        raise RuntimeError(
            "Factory privacy required. Restore the pre-cutover snapshot before reopening, or fix forward."
        )
    with op.batch_alter_table("factory_profiles") as batch:
        batch.drop_constraint("fk_factory_creator", type_="foreignkey")
        for name in ("created_by_account_id", "creator_backfilled", "share_scope"):
            batch.drop_column(name)
