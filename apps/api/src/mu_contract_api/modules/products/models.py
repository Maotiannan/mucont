from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import text, Boolean, DateTime, Enum, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, query_expression

from mu_contract_api.core.database import Base


class ProductImportStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


class ProductImportRun(Base):
    __tablename__ = "product_import_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_name: Mapped[str] = mapped_column(String(255))
    status: Mapped[ProductImportStatus] = mapped_column(Enum(ProductImportStatus), index=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    added_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_record_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    item_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer_item_no: Mapped[str | None] = mapped_column(String(128), index=True)
    customer_no: Mapped[str | None] = mapped_column(String(64), index=True)
    customer_short_name: Mapped[str | None] = mapped_column(String(128), index=True)
    english_name: Mapped[str] = mapped_column(String(255))
    chinese_name: Mapped[str | None] = mapped_column(String(255))
    product_type: Mapped[str] = mapped_column(String(128), default="unclassified", index=True)
    packing: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(32))
    outer_capacity: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    outer_length: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    outer_width: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    outer_height: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    outer_volume: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    outer_gross_weight: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    outer_net_weight: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    raw_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ProductDeletionMarker(Base):
    __tablename__ = "product_deletion_markers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(36), index=True)
    source_record_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    deleted_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    deleted_at: Mapped[str] = mapped_column(String(64), index=True)


class ProductImportRecord(Base):
    __tablename__ = "product_import_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    import_run_id: Mapped[str] = mapped_column(ForeignKey("product_import_runs.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"), index=True)
    source_record_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    message: Mapped[str | None] = mapped_column(Text)
    raw_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class PiProductFieldMemory(Base):
    """按产品记忆 PI 里编辑的规格/单位/英文包装；供新 PI 导入同一产品时带入。

    与 product_overrides（「同步回产品库」写入、会影响产品卡片/其它场景）分开，
    这里只服务 PI 导入默认值，不回写产品库。
    """

    __tablename__ = "pi_product_field_memory"

    product_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    specification: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(64))
    english_packing: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(String(64))


class ProductOverride(Base):
    __tablename__ = "product_overrides"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    display_specification: Mapped[str | None] = mapped_column(Text)
    english_specification: Mapped[str | None] = mapped_column(Text)
    material: Mapped[str | None] = mapped_column(String(255))
    packing: Mapped[str | None] = mapped_column(Text)
    outer_capacity: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    outer_length: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    outer_width: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    outer_height: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    outer_volume: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    outer_gross_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    outer_net_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    visible_by_default: Mapped[bool | None] = mapped_column(Boolean)
    category: Mapped[str | None] = mapped_column(String(128))
    default_factory: Mapped[str | None] = mapped_column(String(255))
    default_purchase_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    purchase_unit: Mapped[str | None] = mapped_column(String(32))
    english_unit: Mapped[str | None] = mapped_column(String(32))
    purchase_currency: Mapped[str | None] = mapped_column(String(8))
    default_quote_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    english_packing: Mapped[str | None] = mapped_column(Text)
    pending_english_packing: Mapped[str | None] = mapped_column(Text)
    english_packing_confirmed: Mapped[bool | None] = mapped_column(Boolean)
    chinese_name: Mapped[str | None] = mapped_column(String(255))
    chinese_specification: Mapped[str | None] = mapped_column(Text)
    chinese_packing: Mapped[str | None] = mapped_column(Text)
    moq_remark: Mapped[str | None] = mapped_column(Text)
    maintenance_status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    maintenance_note: Mapped[str | None] = mapped_column(Text)
    maintenance_updated_at: Mapped[str | None] = mapped_column(String(64), index=True)
    maintenance_reviewed_at: Mapped[str | None] = mapped_column(String(64), index=True)
    maintenance_reviewed_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    pi_large_image_override: Mapped[bool | None] = mapped_column(Boolean)


class ProductAttachmentDefault(Base):
    __tablename__ = "product_attachment_defaults"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "customer_key", "owner_account_id",
            name="uq_personal_product_customer",
        ),
        Index("uq_personal_product_no_customer", "owner_account_id", "product_id", unique=True,
              postgresql_where=text("customer_key IS NULL"), sqlite_where=text("customer_key IS NULL")),
    )
    owner_account_id: Mapped[str] = mapped_column(String(36), default="", nullable=False)
    image_bindings: Mapped[dict] = mapped_column(JSON, default=dict)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    customer_key: Mapped[str | None] = mapped_column(String(255), index=True)
    override_fields: Mapped[list[str]] = mapped_column(JSON, default=list)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    color_quantity_note: Mapped[str | None] = mapped_column(Text)
    show_color_quantity_note: Mapped[bool] = mapped_column(Boolean, default=True)
    product_image_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    packing_text: Mapped[str | None] = mapped_column(Text)
    packing_image_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    quality_text: Mapped[str | None] = mapped_column(Text)
    product_requirements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    other_requirements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    mark_text: Mapped[str | None] = mapped_column(Text)
    mark_image_path: Mapped[str | None] = mapped_column(Text)
    side_mark_image_path: Mapped[str | None] = mapped_column(Text)
    side_mark_text: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ProductCategoryDisplayPreference(Base):
    __tablename__ = "product_category_display_preferences"

    category: Mapped[str] = mapped_column(String(255), primary_key=True)
    pi_large_image_default: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by_account_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[str] = mapped_column(String(64))


class ContractGraphicAsset(Base):
    __tablename__ = "contract_graphic_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    reference_name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    asset_type: Mapped[str] = mapped_column(String(32), index=True)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    product_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    item_nos: Mapped[list[str]] = mapped_column(JSON, default=list)
    customer_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    active_version_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ContractGraphicAssetVersion(Base):
    __tablename__ = "contract_graphic_asset_versions"
    __table_args__ = (
        UniqueConstraint("asset_id", "version_no", name="uq_contract_graphic_asset_versions_asset_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("contract_graphic_assets.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    original_storage_path: Mapped[str] = mapped_column(String(512))
    preview_storage_path: Mapped[str] = mapped_column(String(512))
    file_size: Mapped[int] = mapped_column(Integer)
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    conversion_status: Mapped[str] = mapped_column(String(32), default="converted", index=True)
    created_at: Mapped[str] = mapped_column(String(64), index=True)


class ContractAttachmentTemplate(Base):
    __tablename__ = "contract_attachment_templates"
    __table_args__ = (
        UniqueConstraint(
            "scope",
            "customer_key",
            "product_id",
            "category",
            name="uq_contract_attachment_templates_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope: Mapped[str] = mapped_column(String(32), index=True)
    customer_key: Mapped[str | None] = mapped_column(String(255), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"), index=True)
    category: Mapped[str] = mapped_column(String(128), index=True)
    delivery_place: Mapped[str | None] = mapped_column(Text)
    color_quantity_note: Mapped[str | None] = mapped_column(Text)
    show_color_quantity_note: Mapped[bool] = mapped_column(Boolean, default=True)
    packing_text: Mapped[str | None] = mapped_column(Text)
    quality_text: Mapped[str | None] = mapped_column(Text)
    other_requirements_text: Mapped[str | None] = mapped_column(Text)
    side_mark_text: Mapped[str | None] = mapped_column(Text)
    brand_mark_asset_id: Mapped[str | None] = mapped_column(ForeignKey("contract_graphic_assets.id"), index=True)
    customer_exclusive: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ProductCustomerQuotePrice(Base):
    __tablename__ = "product_customer_quote_prices"
    __table_args__ = (
        UniqueConstraint("pi_line_id", name="uq_product_customer_quote_prices_pi_line_id"),
        Index("ix_product_customer_quote_prices_product_customer", "product_id", "customer_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    customer_key: Mapped[str] = mapped_column(String(255), index=True)
    pi_line_id: Mapped[str | None] = mapped_column(String(128), index=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class ProductPhoto(Base):
    # Read projection only, never persisted on product_photos.
    content_sha256: Mapped[str | None] = query_expression()
    __tablename__ = "product_photos"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    deleted_product_id: Mapped[str | None] = mapped_column(String(36), index=True)
    source_record_id: Mapped[str] = mapped_column(String(64), index=True)
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(512))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class TemplateProfile(Base):
    __tablename__ = "template_profiles"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    document_kind: Mapped[str] = mapped_column(String(64), index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    source_family: Mapped[str] = mapped_column(String(64), index=True)
    reference_paths: Mapped[list[str]] = mapped_column(JSON)
    manual_gate_id: Mapped[str | None] = mapped_column(String(128), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class ProductTemplateRule(Base):
    __tablename__ = "product_template_rules"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    document_kind: Mapped[str] = mapped_column(String(64), index=True)
    product_type: Mapped[str | None] = mapped_column(String(128), index=True)
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"), index=True)
    template_profile_id: Mapped[str] = mapped_column(ForeignKey("template_profiles.id"), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
