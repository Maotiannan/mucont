"""Replace the global workspace draft with shipment-scoped editing records."""

import sqlalchemy as sa
from alembic import op

revision: str = "20260609_0033"
down_revision: str | None = "20260607_0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("shipment_editing_payload", sa.JSON(), nullable=True))
    op.add_column("shipments", sa.Column("shipment_editing_updated_at", sa.String(length=64), nullable=True))
    op.add_column("shipments", sa.Column("invoice_editing_payload", sa.JSON(), nullable=True))
    op.add_column("shipments", sa.Column("invoice_editing_updated_at", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_shipments_shipment_editing_updated_at",
        "shipments",
        ["shipment_editing_updated_at"],
    )
    op.create_index(
        "ix_shipments_invoice_editing_updated_at",
        "shipments",
        ["invoice_editing_updated_at"],
    )

    op.execute(
        """
        INSERT INTO shipments (
            id,
            shipment_no,
            invoice_no,
            container_no,
            total_freight,
            freight_currency,
            consignee,
            status,
            shipped_at,
            remarks,
            shipment_editing_payload,
            shipment_editing_updated_at
        )
        SELECT
            COALESCE(
                draft_store -> 'shipmentDraft' ->> 'shipmentId',
                draft_store -> 'shipmentDraft' ->> 'shipment_id'
            ),
            COALESCE(
                draft_store -> 'shipmentDraft' ->> 'shipmentNo',
                draft_store -> 'shipmentDraft' ->> 'shipment_no'
            ),
            NULL,
            NULL,
            NULL,
            NULL,
            NULL,
            'editing',
            NULL,
            NULL,
            draft_store -> 'shipmentDraft',
            updated_at
        FROM business_workspace_drafts
        WHERE draft_store -> 'shipmentDraft' IS NOT NULL
          AND COALESCE(
                draft_store -> 'shipmentDraft' ->> 'shipmentId',
                draft_store -> 'shipmentDraft' ->> 'shipment_id',
                ''
              ) <> ''
          AND COALESCE(
                draft_store -> 'shipmentDraft' ->> 'shipmentNo',
                draft_store -> 'shipmentDraft' ->> 'shipment_no',
                ''
              ) <> ''
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO shipments (
            id,
            shipment_no,
            invoice_no,
            container_no,
            total_freight,
            freight_currency,
            consignee,
            status,
            shipped_at,
            remarks,
            invoice_editing_payload,
            invoice_editing_updated_at
        )
        SELECT
            COALESCE(
                draft_store -> 'commercialInvoiceDraft' ->> 'shipmentId',
                draft_store -> 'commercialInvoiceDraft' ->> 'shipment_id'
            ),
            COALESCE(
                draft_store -> 'commercialInvoiceDraft' ->> 'shipmentNo',
                draft_store -> 'commercialInvoiceDraft' ->> 'shipment_no'
            ),
            NULL,
            NULL,
            NULL,
            NULL,
            NULL,
            'editing',
            NULL,
            NULL,
            draft_store -> 'commercialInvoiceDraft',
            updated_at
        FROM business_workspace_drafts
        WHERE draft_store -> 'commercialInvoiceDraft' IS NOT NULL
          AND COALESCE(
                draft_store -> 'commercialInvoiceDraft' ->> 'shipmentId',
                draft_store -> 'commercialInvoiceDraft' ->> 'shipment_id',
                ''
              ) <> ''
          AND COALESCE(
                draft_store -> 'commercialInvoiceDraft' ->> 'shipmentNo',
                draft_store -> 'commercialInvoiceDraft' ->> 'shipment_no',
                ''
              ) <> ''
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE shipments AS shipment
        SET shipment_editing_payload = workspace.draft_store -> 'shipmentDraft',
            shipment_editing_updated_at = workspace.updated_at
        FROM business_workspace_drafts AS workspace
        WHERE workspace.draft_store -> 'shipmentDraft' IS NOT NULL
          AND (
                shipment.id = COALESCE(
                    workspace.draft_store -> 'shipmentDraft' ->> 'shipmentId',
                    workspace.draft_store -> 'shipmentDraft' ->> 'shipment_id'
                )
                OR shipment.shipment_no = COALESCE(
                    workspace.draft_store -> 'shipmentDraft' ->> 'shipmentNo',
                    workspace.draft_store -> 'shipmentDraft' ->> 'shipment_no'
                )
              )
        """
    )
    op.execute(
        """
        UPDATE shipments AS shipment
        SET invoice_editing_payload = workspace.draft_store -> 'commercialInvoiceDraft',
            invoice_editing_updated_at = workspace.updated_at
        FROM business_workspace_drafts AS workspace
        WHERE workspace.draft_store -> 'commercialInvoiceDraft' IS NOT NULL
          AND (
                shipment.id = COALESCE(
                    workspace.draft_store -> 'commercialInvoiceDraft' ->> 'shipmentId',
                    workspace.draft_store -> 'commercialInvoiceDraft' ->> 'shipment_id'
                )
                OR shipment.shipment_no = COALESCE(
                    workspace.draft_store -> 'commercialInvoiceDraft' ->> 'shipmentNo',
                    workspace.draft_store -> 'commercialInvoiceDraft' ->> 'shipment_no'
                )
              )
        """
    )

    op.drop_index(
        "ix_business_workspace_drafts_updated_at",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_created_at",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_updated_by_account_id",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_status",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_active_step",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_scope_key",
        table_name="business_workspace_drafts",
    )
    op.drop_index(
        "ix_business_workspace_drafts_name",
        table_name="business_workspace_drafts",
    )
    op.drop_table("business_workspace_drafts")


def downgrade() -> None:
    op.create_table(
        "business_workspace_drafts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("active_step", sa.String(length=64), nullable=False),
        sa.Column("draft_store", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["updated_by_account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_business_workspace_drafts_name", "business_workspace_drafts", ["name"])
    op.create_index(
        "ix_business_workspace_drafts_scope_key",
        "business_workspace_drafts",
        ["scope_key"],
        unique=True,
    )
    op.create_index(
        "ix_business_workspace_drafts_active_step",
        "business_workspace_drafts",
        ["active_step"],
    )
    op.create_index(
        "ix_business_workspace_drafts_status",
        "business_workspace_drafts",
        ["status"],
    )
    op.create_index(
        "ix_business_workspace_drafts_updated_by_account_id",
        "business_workspace_drafts",
        ["updated_by_account_id"],
    )
    op.create_index(
        "ix_business_workspace_drafts_created_at",
        "business_workspace_drafts",
        ["created_at"],
    )
    op.create_index(
        "ix_business_workspace_drafts_updated_at",
        "business_workspace_drafts",
        ["updated_at"],
    )
    op.execute(
        """
        INSERT INTO business_workspace_drafts (
            id,
            name,
            scope_key,
            active_step,
            draft_store,
            status,
            updated_by_account_id,
            created_at,
            updated_at
        )
        SELECT
            'business-workspace-current',
            'current',
            'current',
            CASE
                WHEN latest_invoice.payload IS NOT NULL THEN 'commercial-invoice'
                ELSE 'shipment'
            END,
            json_strip_nulls(
                json_build_object(
                    'shipmentDraft', latest_shipment.payload,
                    'commercialInvoiceDraft', latest_invoice.payload
                )
            ),
            'active',
            NULL,
            COALESCE(latest_invoice.updated_at, latest_shipment.updated_at),
            COALESCE(latest_invoice.updated_at, latest_shipment.updated_at)
        FROM (
            SELECT shipment_editing_payload AS payload, shipment_editing_updated_at AS updated_at
            FROM shipments
            WHERE shipment_editing_payload IS NOT NULL
              AND shipment_editing_updated_at IS NOT NULL
            ORDER BY shipment_editing_updated_at DESC
            LIMIT 1
        ) AS latest_shipment
        FULL OUTER JOIN (
            SELECT invoice_editing_payload AS payload, invoice_editing_updated_at AS updated_at
            FROM shipments
            WHERE invoice_editing_payload IS NOT NULL
              AND invoice_editing_updated_at IS NOT NULL
            ORDER BY invoice_editing_updated_at DESC
            LIMIT 1
        ) AS latest_invoice ON TRUE
        WHERE latest_shipment.payload IS NOT NULL
           OR latest_invoice.payload IS NOT NULL
        """
    )

    op.drop_index("ix_shipments_invoice_editing_updated_at", table_name="shipments")
    op.drop_index("ix_shipments_shipment_editing_updated_at", table_name="shipments")
    op.drop_column("shipments", "invoice_editing_updated_at")
    op.drop_column("shipments", "invoice_editing_payload")
    op.drop_column("shipments", "shipment_editing_updated_at")
    op.drop_column("shipments", "shipment_editing_payload")
