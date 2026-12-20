from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0003"
down_revision: str | None = "20260515_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("muledger_customer_id", sa.String(length=64), nullable=False),
        sa.Column("customer_code", sa.String(length=64), nullable=True),
        sa.Column("short_name", sa.String(length=128), nullable=True),
        sa.Column("legal_name", sa.String(length=255), nullable=False),
        sa.Column("default_language", sa.String(length=16), nullable=False, server_default=sa.text("'zh'")),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("billing_address", sa.Text(), nullable=True),
        sa.Column("shipping_address", sa.Text(), nullable=True),
        sa.Column("tax_id", sa.String(length=128), nullable=True),
        sa.Column("source_updated_at", sa.String(length=64), nullable=True),
        sa.Column("source_payload", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_customers_muledger_customer_id", "customers", ["muledger_customer_id"], unique=True)
    op.create_index("ix_customers_customer_code", "customers", ["customer_code"])
    op.create_index("ix_customers_short_name", "customers", ["short_name"])
    op.create_index("ix_customers_source_updated_at", "customers", ["source_updated_at"])
    op.create_index("ix_customers_is_active", "customers", ["is_active"])

    op.create_table(
        "customer_contacts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("role_label", sa.String(length=128), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_customer_contacts_customer_id", "customer_contacts", ["customer_id"])

    op.create_table(
        "customer_addresses",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("address_type", sa.String(length=32), nullable=False),
        sa.Column("recipient_name", sa.String(length=255), nullable=True),
        sa.Column("address_text", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_customer_addresses_customer_id", "customer_addresses", ["customer_id"])
    op.create_index("ix_customer_addresses_address_type", "customer_addresses", ["address_type"])

    op.create_table(
        "customer_marks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("mark_code", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("asset_path", sa.String(length=512), nullable=True),
        sa.Column("text_payload", sa.JSON(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_customer_marks_customer_id", "customer_marks", ["customer_id"])
    op.create_index("ix_customer_marks_mark_code", "customer_marks", ["mark_code"])

    op.create_table(
        "product_visibility_rules",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=True),
        sa.Column("customer_group_id", sa.String(length=64), nullable=True),
        sa.Column("category_tag", sa.String(length=128), nullable=True),
        sa.Column("product_id", sa.String(length=36), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("100")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_product_visibility_rules_mode", "product_visibility_rules", ["mode"])
    op.create_index("ix_product_visibility_rules_customer_id", "product_visibility_rules", ["customer_id"])
    op.create_index("ix_product_visibility_rules_customer_group_id", "product_visibility_rules", ["customer_group_id"])
    op.create_index("ix_product_visibility_rules_category_tag", "product_visibility_rules", ["category_tag"])
    op.create_index("ix_product_visibility_rules_product_id", "product_visibility_rules", ["product_id"])
    op.create_index("ix_product_visibility_rules_is_active", "product_visibility_rules", ["is_active"])

    op.create_table(
        "inquiries",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["created_by_account_id"], ["accounts.id"]),
    )
    op.create_index("ix_inquiries_customer_id", "inquiries", ["customer_id"])
    op.create_index("ix_inquiries_created_by_account_id", "inquiries", ["created_by_account_id"])
    op.create_index("ix_inquiries_status", "inquiries", ["status"])
    op.create_index("ix_inquiries_submitted_at", "inquiries", ["submitted_at"])

    op.create_table(
        "inquiry_items",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("inquiry_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["inquiry_id"], ["inquiries.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_inquiry_items_inquiry_id", "inquiry_items", ["inquiry_id"])
    op.create_index("ix_inquiry_items_product_id", "inquiry_items", ["product_id"])
    op.create_index("ix_inquiry_items_item_no", "inquiry_items", ["item_no"])

    op.create_table(
        "quote_versions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("inquiry_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("sent_at", sa.String(length=64), nullable=True),
        sa.Column("customer_comment", sa.Text(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["inquiry_id"], ["inquiries.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_quote_versions_inquiry_id", "quote_versions", ["inquiry_id"])
    op.create_index("ix_quote_versions_customer_id", "quote_versions", ["customer_id"])
    op.create_index("ix_quote_versions_status", "quote_versions", ["status"])
    op.create_index("ix_quote_versions_sent_at", "quote_versions", ["sent_at"])

    op.create_table(
        "quote_items",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("quote_version_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("packing", sa.Text(), nullable=True),
        sa.Column("delivery_note", sa.Text(), nullable=True),
        sa.Column("visible_remark", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["quote_version_id"], ["quote_versions.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_quote_items_quote_version_id", "quote_items", ["quote_version_id"])
    op.create_index("ix_quote_items_product_id", "quote_items", ["product_id"])
    op.create_index("ix_quote_items_item_no", "quote_items", ["item_no"])

    op.create_table(
        "quote_comments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("quote_version_id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("visible_to_customer", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["quote_version_id"], ["quote_versions.id"]),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
    )
    op.create_index("ix_quote_comments_quote_version_id", "quote_comments", ["quote_version_id"])
    op.create_index("ix_quote_comments_account_id", "quote_comments", ["account_id"])
    op.create_index("ix_quote_comments_created_at", "quote_comments", ["created_at"])

    op.create_table(
        "contracts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("quote_version_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("delivery_date", sa.String(length=32), nullable=False),
        sa.Column("payment_terms", sa.String(length=255), nullable=False),
        sa.Column("trade_terms", sa.String(length=255), nullable=False),
        sa.Column("port", sa.String(length=255), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["quote_version_id"], ["quote_versions.id"]),
    )
    op.create_index("ix_contracts_customer_id", "contracts", ["customer_id"])
    op.create_index("ix_contracts_quote_version_id", "contracts", ["quote_version_id"])
    op.create_index("ix_contracts_status", "contracts", ["status"])
    op.create_index("ix_contracts_delivery_date", "contracts", ["delivery_date"])

    op.create_table(
        "contract_items",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_contract_items_contract_id", "contract_items", ["contract_id"])
    op.create_index("ix_contract_items_product_id", "contract_items", ["product_id"])
    op.create_index("ix_contract_items_item_no", "contract_items", ["item_no"])

    op.create_table(
        "contract_files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("file_kind", sa.String(length=32), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
    )
    op.create_index("ix_contract_files_contract_id", "contract_files", ["contract_id"])
    op.create_index("ix_contract_files_file_kind", "contract_files", ["file_kind"])
    op.create_index("ix_contract_files_file_hash", "contract_files", ["file_hash"])
    op.create_index("ix_contract_files_created_at", "contract_files", ["created_at"])

    op.create_table(
        "contract_signatures",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=False),
        sa.Column("signer_name", sa.String(length=255), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.Text(), nullable=False),
        sa.Column("original_contract_hash", sa.String(length=128), nullable=False),
        sa.Column("signed_file_hash", sa.String(length=128), nullable=False),
        sa.Column("signed_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
    )
    op.create_index("ix_contract_signatures_contract_id", "contract_signatures", ["contract_id"])
    op.create_index("ix_contract_signatures_method", "contract_signatures", ["method"])
    op.create_index("ix_contract_signatures_account_id", "contract_signatures", ["account_id"])
    op.create_index(
        "ix_contract_signatures_original_contract_hash",
        "contract_signatures",
        ["original_contract_hash"],
    )
    op.create_index("ix_contract_signatures_signed_file_hash", "contract_signatures", ["signed_file_hash"])
    op.create_index("ix_contract_signatures_signed_at", "contract_signatures", ["signed_at"])


def downgrade() -> None:
    op.drop_index("ix_contract_signatures_signed_at", table_name="contract_signatures")
    op.drop_index("ix_contract_signatures_signed_file_hash", table_name="contract_signatures")
    op.drop_index("ix_contract_signatures_original_contract_hash", table_name="contract_signatures")
    op.drop_index("ix_contract_signatures_account_id", table_name="contract_signatures")
    op.drop_index("ix_contract_signatures_method", table_name="contract_signatures")
    op.drop_index("ix_contract_signatures_contract_id", table_name="contract_signatures")
    op.drop_table("contract_signatures")

    op.drop_index("ix_contract_files_created_at", table_name="contract_files")
    op.drop_index("ix_contract_files_file_hash", table_name="contract_files")
    op.drop_index("ix_contract_files_file_kind", table_name="contract_files")
    op.drop_index("ix_contract_files_contract_id", table_name="contract_files")
    op.drop_table("contract_files")

    op.drop_index("ix_contract_items_item_no", table_name="contract_items")
    op.drop_index("ix_contract_items_product_id", table_name="contract_items")
    op.drop_index("ix_contract_items_contract_id", table_name="contract_items")
    op.drop_table("contract_items")

    op.drop_index("ix_contracts_delivery_date", table_name="contracts")
    op.drop_index("ix_contracts_status", table_name="contracts")
    op.drop_index("ix_contracts_quote_version_id", table_name="contracts")
    op.drop_index("ix_contracts_customer_id", table_name="contracts")
    op.drop_table("contracts")

    op.drop_index("ix_quote_comments_created_at", table_name="quote_comments")
    op.drop_index("ix_quote_comments_account_id", table_name="quote_comments")
    op.drop_index("ix_quote_comments_quote_version_id", table_name="quote_comments")
    op.drop_table("quote_comments")

    op.drop_index("ix_quote_items_item_no", table_name="quote_items")
    op.drop_index("ix_quote_items_product_id", table_name="quote_items")
    op.drop_index("ix_quote_items_quote_version_id", table_name="quote_items")
    op.drop_table("quote_items")

    op.drop_index("ix_quote_versions_sent_at", table_name="quote_versions")
    op.drop_index("ix_quote_versions_status", table_name="quote_versions")
    op.drop_index("ix_quote_versions_customer_id", table_name="quote_versions")
    op.drop_index("ix_quote_versions_inquiry_id", table_name="quote_versions")
    op.drop_table("quote_versions")

    op.drop_index("ix_inquiry_items_item_no", table_name="inquiry_items")
    op.drop_index("ix_inquiry_items_product_id", table_name="inquiry_items")
    op.drop_index("ix_inquiry_items_inquiry_id", table_name="inquiry_items")
    op.drop_table("inquiry_items")

    op.drop_index("ix_inquiries_submitted_at", table_name="inquiries")
    op.drop_index("ix_inquiries_status", table_name="inquiries")
    op.drop_index("ix_inquiries_created_by_account_id", table_name="inquiries")
    op.drop_index("ix_inquiries_customer_id", table_name="inquiries")
    op.drop_table("inquiries")

    op.drop_index("ix_product_visibility_rules_is_active", table_name="product_visibility_rules")
    op.drop_index("ix_product_visibility_rules_product_id", table_name="product_visibility_rules")
    op.drop_index("ix_product_visibility_rules_category_tag", table_name="product_visibility_rules")
    op.drop_index("ix_product_visibility_rules_customer_group_id", table_name="product_visibility_rules")
    op.drop_index("ix_product_visibility_rules_customer_id", table_name="product_visibility_rules")
    op.drop_index("ix_product_visibility_rules_mode", table_name="product_visibility_rules")
    op.drop_table("product_visibility_rules")

    op.drop_index("ix_customer_marks_mark_code", table_name="customer_marks")
    op.drop_index("ix_customer_marks_customer_id", table_name="customer_marks")
    op.drop_table("customer_marks")

    op.drop_index("ix_customer_addresses_address_type", table_name="customer_addresses")
    op.drop_index("ix_customer_addresses_customer_id", table_name="customer_addresses")
    op.drop_table("customer_addresses")

    op.drop_index("ix_customer_contacts_customer_id", table_name="customer_contacts")
    op.drop_table("customer_contacts")

    op.drop_index("ix_customers_is_active", table_name="customers")
    op.drop_index("ix_customers_source_updated_at", table_name="customers")
    op.drop_index("ix_customers_short_name", table_name="customers")
    op.drop_index("ix_customers_customer_code", table_name="customers")
    op.drop_index("ix_customers_muledger_customer_id", table_name="customers")
    op.drop_table("customers")
