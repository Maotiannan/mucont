import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, DateTime, String, and_, case, cast, desc, exists, func, or_, select, true
from sqlalchemy.orm import Session, aliased, sessionmaker, with_expression

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_reference,
    link_version,
)
from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord, StorageObjectLinkRecord
from mu_contract_api.modules.file_storage.schemas import FileOwner
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.products.attachment_inheritance import resolve_effective_attachment_defaults
from mu_contract_api.modules.products.category_attachment_defaults import (
    category_attachment_default_output,
    category_display_preference_output,
    normalize_requirement_rows,
    validate_attachment_storage_path,
    validate_attachment_storage_paths,
)
from mu_contract_api.modules.products.models import (
    Product,
    ProductAttachmentDefault,
    ProductCategoryDisplayPreference,
    ProductCustomerQuotePrice,
    ProductOverride,
    ProductPhoto,
)
from mu_contract_api.modules.products.normalizer import clean_text_preserving_format
from mu_contract_api.modules.products.schemas import (
    ProductAttachmentDefaultInput,
    ProductCategoryAttachmentDefaultOutput,
    ProductMaintenanceUpdateInput,
    ProductOverrideInput,
    ProductSourceDraft,
    SHARED_ATTACHMENT_FIELDS,
)
from mu_contract_api.modules.products.units import translate_unit_to_english_seed

DEFAULT_PURCHASE_CURRENCY = "CNY"
PENDING_ITEM_NO_PREFIX = "__PENDING_ITEM_NO__"
PRODUCT_CATALOG_SORT_PI_USAGE = "pi_usage"
PRODUCT_CATALOG_SORT_PI_ORDERS = "pi_orders"
PRODUCT_CATALOG_SORT_CREATED = "created_desc"
PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE = "picker_visible"


class EffectiveProduct(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    source: ProductSourceDraft
    display_name: str
    chinese_name: str | None
    display_specification: str | None
    english_specification: str | None
    chinese_specification: str | None
    material: str | None
    packing: str | None
    chinese_packing: str | None
    outer_capacity: Decimal
    outer_length: Decimal
    outer_width: Decimal
    outer_height: Decimal
    outer_volume: Decimal
    outer_gross_weight: Decimal
    outer_net_weight: Decimal
    visible_by_default: bool
    category: str | None = None
    default_factory: str | None = None
    default_purchase_unit_price: Decimal | None = None
    purchase_unit: str | None = None
    english_unit: str | None = None
    purchase_currency: str | None = None
    default_quote_unit_price: Decimal | None = None
    english_packing: str | None = None
    pending_english_packing: str | None = None
    english_packing_confirmed: bool = False
    moq_remark: str | None = None
    photos: list[str]


class CustomerCatalogItem(BaseModel):
    item_no: str
    customer_item_no: str | None
    display_name: str
    display_specification: str | None
    material: str | None
    unit: str | None
    packing: str | None
    carton_unit: str | None
    outer_capacity: Decimal
    outer_length: Decimal
    outer_width: Decimal
    outer_height: Decimal
    outer_volume: Decimal
    outer_gross_weight: Decimal
    outer_net_weight: Decimal
    photos: list[str]
    inquiry_enabled: bool


class ProductCatalogEntry(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    display_name: str
    chinese_name: str | None
    display_specification: str | None = None
    english_specification: str | None = None
    chinese_specification: str | None = None
    customer_item_no: str | None
    customer_short_name: str | None
    packing: str | None = None
    chinese_packing: str | None = None
    unit: str | None = None
    purchase_unit: str | None = None
    english_unit: str | None = None
    carton_unit: str | None = None
    outer_capacity: Decimal = Decimal("0")
    outer_length: Decimal = Decimal("0")
    outer_width: Decimal = Decimal("0")
    outer_height: Decimal = Decimal("0")
    outer_volume: Decimal = Decimal("0")
    outer_gross_weight: Decimal = Decimal("0")
    outer_net_weight: Decimal = Decimal("0")
    photos: list[str] = []
    photo_urls: list[str] = []
    category: str | None = None
    default_factory: str | None = None
    default_purchase_unit_price: Decimal | None = None
    purchase_currency: str | None = None
    default_quote_unit_price: Decimal | None = None
    customer_quote_unit_price: Decimal | None = None
    customer_quote_currency: str | None = None
    english_packing: str | None = None
    pending_english_packing: str | None = None
    english_packing_confirmed: bool = False
    moq_remark: str | None = None
    maintenance_status: str = "draft"
    maintenance_complete: bool = False
    maintenance_note: str | None = None
    attachment_default_side_mark_text: str | None = None
    attachment_default_mark_image_path: str | None = None
    has_customer_attachment_defaults: bool = False
    pi_large_image_override: bool | None = None
    pi_large_image_effective: bool = False
    is_active: bool


class ProductAttachmentCustomizationSummary(BaseModel):
    product_id: str
    customer_key: str
    customized_fields: list[str]
    updated_at: str


class ProductAttachmentCustomizationListResult(BaseModel):
    product_id: str
    customizations: list[ProductAttachmentCustomizationSummary]


class ProductAttachmentCustomizationDeleteResult(BaseModel):
    product_id: str
    customer_key: str
    deleted: bool


class ProductMaintenanceProduct(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    source_record_id: str
    english_name: str
    chinese_name: str | None = None
    customer_item_no: str | None = None
    customer_short_name: str | None = None
    is_active: bool
    photos: list[str] = []
    photo_urls: list[str] = []


class ProductMaintenanceReview(BaseModel):
    maintenance_status: str = "draft"
    maintenance_note: str | None = None
    maintenance_updated_at: str | None = None
    maintenance_reviewed_at: str | None = None
    maintenance_reviewed_by_account_id: str | None = None


class ProductMaintenanceDetail(BaseModel):
    product: ProductMaintenanceProduct
    business_defaults: ProductOverrideInput
    attachment_defaults: ProductAttachmentDefaultInput
    effective_attachment_defaults: dict[str, Any] = Field(default_factory=dict)
    attachment_field_sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    category_attachment_default: ProductCategoryAttachmentDefaultOutput
    pi_large_image_override: bool | None = None
    pi_large_image_effective: bool = False
    review: ProductMaintenanceReview


class ProductCopyResult(BaseModel):
    source_product_id: str | None
    new_product_id: str
    message: str
    product: ProductCatalogEntry


class ProductCatalogPage(BaseModel):
    query: str | None
    category: str | None = None
    maintenance_filter: str | None = None
    include_inactive: bool
    limit: int
    offset: int
    total: int
    products: list[ProductCatalogEntry]


class ProductCatalogListItem(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    display_name: str
    chinese_name: str | None = None
    display_specification: str | None = None
    english_specification: str | None = None
    chinese_specification: str | None = None
    customer_item_no: str | None = None
    customer_short_name: str | None = None
    packing: str | None = None
    chinese_packing: str | None = None
    unit: str | None = None
    purchase_unit: str | None = None
    english_unit: str | None = None
    carton_unit: str | None = None
    outer_capacity: Decimal = Decimal("0")
    outer_length: Decimal = Decimal("0")
    outer_width: Decimal = Decimal("0")
    outer_height: Decimal = Decimal("0")
    outer_volume: Decimal = Decimal("0")
    outer_gross_weight: Decimal = Decimal("0")
    outer_net_weight: Decimal = Decimal("0")
    photos: list[str] = []
    photo_urls: list[str] = []
    category: str | None = None
    default_factory: str | None = None
    default_purchase_unit_price: Decimal | None = None
    purchase_currency: str | None = None
    default_quote_unit_price: Decimal | None = None
    customer_quote_unit_price: Decimal | None = None
    customer_quote_currency: str | None = None
    english_packing: str | None = None
    pending_english_packing: str | None = None
    english_packing_confirmed: bool = False
    moq_remark: str | None = None
    maintenance_status: str = "draft"
    maintenance_complete: bool = False
    maintenance_note: str | None = None
    attachment_default_side_mark_text: str | None = None
    attachment_default_mark_image_path: str | None = None
    has_customer_attachment_defaults: bool = False
    pi_large_image_override: bool | None = None
    pi_large_image_effective: bool = False
    is_active: bool


class ProductCatalogSummary(BaseModel):
    total: int = 0
    maintenance_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    exception_count: int = 0


class ProductCatalogCursorPage(BaseModel):
    items: list[ProductCatalogListItem]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: ProductCatalogSummary


class ProductCatalogCategories(BaseModel):
    categories: list[str]


def compose_effective_product(
    source: ProductSourceDraft,
    override: ProductOverrideInput | None = None,
    photos: list[str] | None = None,
) -> EffectiveProduct:
    override = override or ProductOverrideInput()
    chinese_specification = (
        _clean_optional_text(override.display_specification)
        or _clean_optional_text(override.chinese_specification)
        or _clean_optional_text(source.chinese_specification)
    )
    purchase_unit = _clean_optional_text(override.purchase_unit) or _clean_optional_text(source.unit)
    english_unit = _clean_optional_text(override.english_unit) or translate_unit_to_english_seed(purchase_unit)
    chinese_packing = (
        _clean_optional_text(override.packing)
        or _clean_optional_text(override.chinese_packing)
        or _clean_optional_text(source.packing)
    )
    return EffectiveProduct(
        source=source,
        display_name=_clean_optional_text(override.display_name) or _clean_optional_text(source.english_name) or "",
        chinese_name=_clean_optional_text(override.chinese_name) or _clean_optional_text(source.chinese_name),
        display_specification=chinese_specification,
        english_specification=_clean_optional_text(override.english_specification)
        or _clean_optional_text(source.english_specification),
        chinese_specification=chinese_specification,
        material=_clean_optional_text(override.material) or _clean_optional_text(source.material),
        packing=chinese_packing,
        chinese_packing=chinese_packing,
        outer_capacity=_decimal_or_zero(
            override.outer_capacity if override.outer_capacity is not None else source.outer_capacity
        ),
        outer_length=_decimal_or_zero(
            override.outer_length if override.outer_length is not None else source.outer_length
        ),
        outer_width=_decimal_or_zero(
            override.outer_width if override.outer_width is not None else source.outer_width
        ),
        outer_height=_decimal_or_zero(
            override.outer_height if override.outer_height is not None else source.outer_height
        ),
        outer_volume=_decimal_or_zero(
            override.outer_volume if override.outer_volume is not None else source.outer_volume,
            zero="0.000000",
        ),
        outer_gross_weight=_decimal_or_zero(
            override.outer_gross_weight
            if override.outer_gross_weight is not None
            else source.outer_gross_weight
        ),
        outer_net_weight=_decimal_or_zero(
            override.outer_net_weight if override.outer_net_weight is not None else source.outer_net_weight
        ),
        visible_by_default=True if override.visible_by_default is None else override.visible_by_default,
        category=_clean_optional_text(override.category),
        default_factory=_clean_optional_text(override.default_factory),
        default_purchase_unit_price=override.default_purchase_unit_price,
        purchase_unit=purchase_unit,
        english_unit=english_unit,
        purchase_currency=_clean_optional_text(override.purchase_currency) or DEFAULT_PURCHASE_CURRENCY,
        default_quote_unit_price=override.default_quote_unit_price,
        english_packing=_clean_optional_text(override.english_packing)
        or _translate_packing_to_english_seed(chinese_packing or ""),
        pending_english_packing=_clean_optional_text(override.pending_english_packing),
        english_packing_confirmed=bool(override.english_packing_confirmed),
        moq_remark=_clean_optional_text(override.moq_remark),
        photos=photos or [],
    )


def to_customer_catalog_item(product: EffectiveProduct) -> CustomerCatalogItem:
    return CustomerCatalogItem(
        item_no=product.source.item_no,
        customer_item_no=product.source.customer_item_no,
        display_name=product.display_name,
        display_specification=product.display_specification,
        material=product.material,
        unit=product.english_unit,
        packing=product.packing,
        carton_unit=None,
        outer_capacity=product.outer_capacity,
        outer_length=product.outer_length,
        outer_width=product.outer_width,
        outer_height=product.outer_height,
        outer_volume=product.outer_volume,
        outer_gross_weight=product.outer_gross_weight,
        outer_net_weight=product.outer_net_weight,
        photos=product.photos,
        inquiry_enabled=product.visible_by_default,
    )


def _catalog_customer_key(factory, key: str | None) -> str | None:
    key = _clean_optional_text(key)
    info = factory.kw.get("info", {})
    if not key or not info.get("staff"):
        return key
    directory = info.get("quote_scope")
    return key if directory and key in directory.ids else None


def list_product_catalog(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    category: str | None = None,
    customer_key: str | None = None,
    maintenance_filter: str | None = None,
    include_inactive: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> ProductCatalogPage:
    normalized_query = query.strip() if query else ""
    normalized_category = _clean_optional_text(category) or ""
    normalized_customer_key = _catalog_customer_key(session_factory, customer_key)
    normalized_maintenance_filter = _normalize_maintenance_filter(maintenance_filter)
    normalized_limit = max(1, min(int(limit), 500))
    normalized_offset = max(0, int(offset))

    with session_factory() as session:
        entries = _filtered_product_catalog_entries(
            session,
            normalized_query=normalized_query,
            normalized_category=normalized_category,
            normalized_customer_key=normalized_customer_key,
            normalized_maintenance_filter=normalized_maintenance_filter,
            include_inactive=include_inactive,
        )
        total = len(entries)
        page_entries = entries[normalized_offset : normalized_offset + normalized_limit]
        return ProductCatalogPage(
            query=normalized_query or None,
            category=normalized_category or None,
            maintenance_filter=normalized_maintenance_filter or None,
            include_inactive=include_inactive,
            limit=normalized_limit,
            offset=normalized_offset,
            total=total,
            products=page_entries,
        )


def list_product_catalog_cursor_page(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    category: str | None = None,
    customer_key: str | None = None,
    maintenance_filter: str | None = None,
    sort: str | None = None,
    search_scope: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> ProductCatalogCursorPage:
    normalized_query = query.strip() if query else ""
    normalized_category = _clean_optional_text(category) or ""
    normalized_customer_key = _catalog_customer_key(session_factory, customer_key)
    normalized_maintenance_filter = _normalize_maintenance_filter(maintenance_filter)
    normalized_sort = _normalize_catalog_sort(sort)
    normalized_search_scope = _normalize_catalog_search_scope(search_scope)
    normalized_limit = max(1, min(int(limit), 100))
    with session_factory() as session:
        if _product_catalog_ranked_database_page_is_safe(
            normalized_query=normalized_query,
            normalized_maintenance_filter=normalized_maintenance_filter,
            normalized_sort=normalized_sort,
            normalized_search_scope=normalized_search_scope,
        ):
            return _list_product_catalog_ranked_database_page(
                session,
                normalized_query=normalized_query,
                normalized_category=normalized_category,
                normalized_customer_key=normalized_customer_key,
                normalized_maintenance_filter=normalized_maintenance_filter,
                normalized_search_scope=normalized_search_scope,
                normalized_sort=normalized_sort,
                normalized_limit=normalized_limit,
                cursor=cursor,
            )
        if _product_catalog_cursor_database_page_is_safe(
            normalized_query=normalized_query,
            normalized_maintenance_filter=normalized_maintenance_filter,
            normalized_sort=normalized_sort,
            normalized_search_scope=normalized_search_scope,
        ):
            return _list_product_catalog_cursor_database_page(
                session,
                normalized_query=normalized_query,
                normalized_category=normalized_category,
                normalized_customer_key=normalized_customer_key,
                normalized_maintenance_filter=normalized_maintenance_filter,
                normalized_limit=normalized_limit,
                cursor=cursor,
            )
        candidate_rows = _product_catalog_candidate_rows(
            session,
            normalized_query=normalized_query,
            normalized_category=normalized_category,
            normalized_maintenance_filter=normalized_maintenance_filter,
            include_inactive=False,
        )

        candidate_ids = [product.id for product, _override in candidate_rows]
        filter_attachment_defaults: dict[str, ProductAttachmentDefault] = {}
        filter_photos: dict[str, list[ProductPhoto]] = {}
        if normalized_maintenance_filter in {"needs_maintenance", "missing_attachment_defaults"}:
            filter_attachment_defaults = _attachment_defaults_by_product_id(
                session,
                product_ids=candidate_ids,
                customer_key=normalized_customer_key,
            )
            filter_photos = _photos_by_product_id(session, candidate_ids)
        candidate_rows = [
            (product, override)
            for product, override in candidate_rows
            if _matches_catalog_projection_maintenance_filter(
                product,
                override,
                filter_attachment_defaults.get(product.id),
                filter_photos.get(product.id, []),
                normalized_maintenance_filter,
            )
        ]
        candidate_ids = [product.id for product, _override in candidate_rows]

        # Picker-visible search depends on effective values and customer quote
        # prices.  Materialize only the small scalar projection needed to
        # decide which candidate identities survive; photos and attachment
        # blobs remain page-only.
        candidate_quote_prices = (
            _customer_quote_prices_by_product_id(session, candidate_ids, normalized_customer_key)
            if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE
            else {}
        )
        projection_entries = [
            _catalog_entry(
                product,
                override,
                [],
                candidate_quote_prices.get(product.id),
                filter_attachment_defaults.get(product.id),
                False,
            )
            for product, override in candidate_rows
        ]
        if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE:
            projection_entries = [
                entry
                for entry in projection_entries
                if _matches_catalog_picker_visible_query(entry, normalized_query)
            ]
        elif normalized_query:
            projection_entries = [
                entry
                for entry, (product, override) in zip(projection_entries, candidate_rows)
                if _matches_catalog_query(product, override, normalized_query)
            ]
        candidate_by_id = {entry.product_id: entry for entry in projection_entries}
        candidate_rows = [
            row for row in candidate_rows if row[0].id in candidate_by_id
        ]
        projection_entries = [candidate_by_id[product.id] for product, _override in candidate_rows]

        if normalized_sort == PRODUCT_CATALOG_SORT_PI_USAGE:
            usage_counts = _pi_usage_counts_by_product_id(session, projection_entries)
            ordered_entries = sorted(
                projection_entries,
                key=lambda entry: (-usage_counts.get(entry.product_id, 0), _catalog_sort_key(entry)),
            )
        elif normalized_sort == PRODUCT_CATALOG_SORT_PI_ORDERS:
            usage = _product_catalog_pi_usage_subquery(session, distinct_pi=True)
            counts = dict(session.execute(select(usage.c.product_id, usage.c.usage_count)).all())
            ordered_entries = sorted(projection_entries,
                key=lambda entry: (-counts.get(entry.product_id, 0), _catalog_sort_key(entry)))
        elif normalized_sort == PRODUCT_CATALOG_SORT_CREATED:
            dates = dict(session.execute(select(Product.id, _catalog_created_expression(session))).all())
            ordered_entries = sorted(sorted(projection_entries, key=_catalog_sort_key),
                key=lambda entry: dates[entry.product_id], reverse=True)
        else:
            ordered_entries = sorted(projection_entries, key=_catalog_sort_key, reverse=True)
        start_index = _product_cursor_start_index(ordered_entries, cursor)
        page_entries, next_cursor, has_more = cursor_page(
            ordered_entries[start_index : start_index + normalized_limit + 1],
            page_size=normalized_limit,
            cursor_factory=lambda entry: {
                "product_id": entry.product_id,
                "item_no": entry.item_no,
            },
        )
        page_product_ids = [entry.product_id for entry in page_entries]
        page_products_by_id = {
            product.id: product
            for product, _override in candidate_rows
            if product.id in page_product_ids
        }
        page_overrides_by_id = {
            product.id: override
            for product, override in candidate_rows
            if product.id in page_product_ids
        }
        page_photos = _photos_by_product_id(session, page_product_ids)
        page_attachment_defaults = _attachment_defaults_by_product_id(
            session,
            product_ids=page_product_ids,
            customer_key=normalized_customer_key,
        )
        page_customized_ids = _product_ids_with_customer_attachment_defaults(session, page_product_ids)
        page_quote_prices = _customer_quote_prices_by_product_id(
            session,
            page_product_ids,
            normalized_customer_key,
        )
        category_large_image_defaults = {
            row.category: bool(row.pi_large_image_default)
            for row in session.scalars(select(ProductCategoryDisplayPreference)).all()
        }
        page_items = [
            _catalog_list_item(
                _catalog_entry(
                    page_products_by_id[entry.product_id],
                    page_overrides_by_id.get(entry.product_id),
                    page_photos.get(entry.product_id, []),
                    page_quote_prices.get(entry.product_id),
                    page_attachment_defaults.get(entry.product_id),
                    entry.product_id in page_customized_ids,
                    category_large_image_default=category_large_image_defaults.get(
                        _catalog_category_label(
                            page_products_by_id[entry.product_id],
                            page_overrides_by_id.get(entry.product_id),
                        ),
                        False,
                    ),
                )
            )
            for entry in page_entries
        ]
        return ProductCatalogCursorPage(
            items=page_items,
            nextCursor=next_cursor,
            hasMore=has_more,
            summary=_product_catalog_projection_summary(
                session,
                candidate_rows,
                customer_key=normalized_customer_key,
                attachment_defaults=filter_attachment_defaults,
                photos=filter_photos,
            ),
        )


def _product_catalog_cursor_database_page_is_safe(
    *,
    normalized_query: str,
    normalized_maintenance_filter: str,
    normalized_sort: str,
    normalized_search_scope: str,
) -> bool:
    """Identify filters that can be expressed exactly in the SQL projection.

    Picker-visible search, PI-usage ordering and relation-backed maintenance
    checks still use the compatibility projection path below.  The ordinary
    catalog path is the hot path and now uses a database keyset window.
    """

    if normalized_sort or normalized_search_scope:
        return False
    if normalized_maintenance_filter not in {
        "",
        "draft",
        "approved",
        "missing_category",
        "missing_factory",
        "customized",
    }:
        return False
    if not normalized_query:
        return True
    # Numeric searches intentionally retain Python Decimal matching because
    # numeric-to-text rendering differs between SQLite and PostgreSQL.
    return not all(character.isdigit() or character in ".-+" for character in normalized_query)


def _product_catalog_visible_item_no_expression():
    return func.lower(
        case(
            (Product.item_no.like(f"{PENDING_ITEM_NO_PREFIX}%"), ""),
            else_=func.coalesce(Product.item_no, ""),
        )
    )


def _product_catalog_cursor_rows(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_maintenance_filter: str,
    normalized_limit: int,
    cursor: str | None,
) -> list[tuple[Product, ProductOverride | None]]:
    statement = _product_catalog_candidate_statement(
        staff=session.info.get("staff"),
        normalized_query=normalized_query,
        normalized_category=normalized_category,
        normalized_maintenance_filter=normalized_maintenance_filter,
        include_inactive=False,
    )
    item_no_expression = _product_catalog_visible_item_no_expression()
    marker = decode_cursor(cursor)
    marker_item_no = marker.get("item_no", "").casefold()
    marker_product_id = marker.get("product_id", "")
    if marker_product_id and "item_no" not in marker:
        # Cursors issued before the SQL keyset rollout only carried the
        # product identity.  Recover its current visible sort value so an old
        # browser tab can continue without skipping the remainder of the list.
        legacy_product = session.get(Product, marker_product_id)
        if legacy_product is None:
            marker_product_id = ""
        else:
            marker_item_no = _visible_item_no(legacy_product).casefold()
    if marker_product_id:
        statement = statement.where(
            or_(
                item_no_expression < marker_item_no,
                and_(item_no_expression == marker_item_no, Product.id < marker_product_id),
            )
        )
    statement = statement.order_by(item_no_expression.desc(), Product.id.desc())
    window_size = max(normalized_limit + 1, 100)
    matching_rows: list[tuple[Product, ProductOverride | None]] = []
    while True:
        rows = session.execute(statement.limit(window_size)).all()
        if not rows:
            break
        matching_rows.extend(
            (product, override)
            for product, override in rows
            if _matches_catalog_query(product, override, normalized_query)
        )
        if len(matching_rows) >= normalized_limit + 1 or len(rows) < window_size:
            break
        last_product = rows[-1][0]
        last_item_no = _visible_item_no(last_product).casefold()
        statement = statement.where(
            or_(
                item_no_expression < last_item_no,
                and_(item_no_expression == last_item_no, Product.id < last_product.id),
            )
        )
    return matching_rows[: normalized_limit + 1]


def _list_product_catalog_cursor_database_page(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_customer_key: str | None,
    normalized_maintenance_filter: str,
    normalized_limit: int,
    cursor: str | None,
) -> ProductCatalogCursorPage:
    rows = _product_catalog_cursor_rows(
        session,
        normalized_query=normalized_query,
        normalized_category=normalized_category,
        normalized_maintenance_filter=normalized_maintenance_filter,
        normalized_limit=normalized_limit,
        cursor=cursor,
    )
    summary_rows = [
        (product, override)
        for product, override in _product_catalog_candidate_rows(
            session,
            normalized_query=normalized_query,
            normalized_category=normalized_category,
            normalized_maintenance_filter=normalized_maintenance_filter,
            include_inactive=False,
        )
        if _matches_catalog_query(product, override, normalized_query)
    ]

    row_product_ids = [product.id for product, _override in rows]
    photos = _photos_by_product_id(session, row_product_ids)
    attachment_defaults = _attachment_defaults_by_product_id(
        session,
        product_ids=row_product_ids,
        customer_key=normalized_customer_key,
    )
    customized_ids = _product_ids_with_customer_attachment_defaults(session, row_product_ids)
    quote_prices = _customer_quote_prices_by_product_id(
        session,
        row_product_ids,
        normalized_customer_key,
    )
    category_large_image_defaults = {
        row.category: bool(row.pi_large_image_default)
        for row in session.scalars(select(ProductCategoryDisplayPreference)).all()
    }
    entries = [
        _catalog_entry(
            product,
            override,
            photos.get(product.id, []),
            quote_prices.get(product.id),
            attachment_defaults.get(product.id),
            product.id in customized_ids,
            category_large_image_default=category_large_image_defaults.get(
                _catalog_category_label(product, override),
                False,
            ),
        )
        for product, override in rows
    ]
    page_entries, next_cursor, has_more = cursor_page(
        entries,
        page_size=normalized_limit,
        cursor_factory=lambda entry: {
            "product_id": entry.product_id,
            "item_no": entry.item_no,
        },
    )
    return ProductCatalogCursorPage(
        items=[_catalog_list_item(entry) for entry in page_entries],
        nextCursor=next_cursor,
        hasMore=has_more,
        summary=_product_catalog_projection_summary(
            session,
            summary_rows,
            customer_key=normalized_customer_key,
        ),
    )


def _product_catalog_ranked_database_page_is_safe(
    *,
    normalized_query: str,
    normalized_maintenance_filter: str,
    normalized_sort: str,
    normalized_search_scope: str,
) -> bool:
    if normalized_sort not in {PRODUCT_CATALOG_SORT_PI_USAGE, PRODUCT_CATALOG_SORT_PI_ORDERS, PRODUCT_CATALOG_SORT_CREATED}:
        return False
    if normalized_maintenance_filter not in {
        "",
        "draft",
        "approved",
        "missing_category",
        "missing_factory",
        "customized",
    }:
        return False
    if normalized_query and all(character.isdigit() or character in ".-+" for character in normalized_query):
        return False
    # Picker-visible values include derived English packing and customer quote
    # fallbacks.  Keep that path on the compatibility projection until every
    # derived value has an exact dialect-neutral SQL expression; the ordinary
    # PI-usage path remains a database aggregate/keyset page.
    return normalized_search_scope == ""


def _product_catalog_pi_usage_subquery(session: Session, *, distinct_pi: bool = False):
    """Aggregate enabled PI lines in SQL without loading PI payloads in Python."""

    dialect_name = session.get_bind().dialect.name
    if dialect_name == "sqlite":
        safe_lines = case((func.json_type(BusinessPiRecord.pi_payload, "$.lines") == "array",
                           func.json_extract(BusinessPiRecord.pi_payload, "$.lines")), else_="[]")
        line_rows = func.json_each(safe_lines).table_valued("key", "value", "type").alias("pi_catalog_lines")
        line_value = case((line_rows.c.type == "object", line_rows.c.value), else_="{}")
        product_id_value = func.trim(func.json_extract(line_value, "$.product_id"))
        item_no_value = func.lower(func.trim(func.json_extract(line_value, "$.item_no")))
        enabled_filter = func.json_type(line_value, "$.enabled").is_distinct_from("false")
    else:
        # PostgreSQL stores SQLAlchemy JSON as json/jsonb depending on the
        # deployment.  Cast only for this read-only aggregate so the schema
        # remains unchanged.
        from sqlalchemy.dialects.postgresql import JSONB

        lines_value = cast(BusinessPiRecord.pi_payload, JSONB)["lines"]
        safe_lines = case((func.jsonb_typeof(lines_value) == "array", lines_value), else_=cast("[]", JSONB))
        line_rows = func.jsonb_array_elements(safe_lines).table_valued("value").alias("pi_catalog_lines")
        line_value = cast(line_rows.c.value, JSONB)
        product_id_value = func.trim(line_value["product_id"].as_string())
        item_no_value = func.lower(func.trim(line_value["item_no"].as_string()))
        enabled_filter = line_value["enabled"].is_distinct_from(cast("false", JSONB))

    known_product_id = aliased(Product)
    product_id_is_blank = or_(
        product_id_value.is_(None),
        func.trim(cast(product_id_value, String)) == "",
    )
    product_id_is_known = exists(
        select(known_product_id.id).where(known_product_id.id == product_id_value)
    )
    usage_join = or_(
        product_id_value == Product.id,
        and_(
            item_no_value == func.lower(func.trim(Product.item_no)),
            or_(product_id_is_blank, ~product_id_is_known),
        ),
    )
    return (
        select(Product.id.label("product_id"),
            (func.count(func.distinct(BusinessPiRecord.id)) if distinct_pi else func.count()).label("usage_count"))
        .select_from(BusinessPiRecord)
        .join(line_rows, true())
        .join(Product, usage_join)
        .where(enabled_filter)
        .group_by(Product.id)
        .subquery("product_catalog_pi_usage")
    )


def _product_catalog_picker_visible_query_predicate(
    *,
    query: str,
    customer_key: str | None,
    dialect_name: str,
):
    if not query:
        return None
    needle = query.casefold()
    display_name = func.coalesce(
        func.nullif(func.trim(ProductOverride.display_name), ""),
        Product.english_name,
    )
    chinese_name = func.coalesce(
        func.nullif(func.trim(ProductOverride.chinese_name), ""),
        Product.chinese_name,
    )
    raw_chinese_specification = (
        func.json_extract(Product.raw_snapshot, "$.CHNSpecification")
        if dialect_name == "sqlite"
        else Product.raw_snapshot["CHNSpecification"].as_string()
    )
    raw_english_specification = (
        func.json_extract(Product.raw_snapshot, "$.ENGSpecification")
        if dialect_name == "sqlite"
        else Product.raw_snapshot["ENGSpecification"].as_string()
    )
    chinese_specification = func.coalesce(
        func.nullif(func.trim(ProductOverride.chinese_specification), ""),
        func.nullif(func.trim(ProductOverride.display_specification), ""),
        raw_chinese_specification,
    )
    english_specification = func.coalesce(
        func.nullif(func.trim(ProductOverride.english_specification), ""),
        raw_english_specification,
    )
    chinese_packing = func.coalesce(
        func.nullif(func.trim(ProductOverride.chinese_packing), ""),
        func.nullif(func.trim(ProductOverride.packing), ""),
        Product.packing,
    )
    english_packing = ProductOverride.english_packing
    default_quote_price = ProductOverride.default_quote_unit_price
    customer_quote_price = (
        select(ProductCustomerQuotePrice.unit_price)
        .where(
            ProductCustomerQuotePrice.product_id == Product.id,
            ProductCustomerQuotePrice.customer_key == customer_key,
        )
        .order_by(
            ProductCustomerQuotePrice.updated_at.desc(),
            ProductCustomerQuotePrice.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
        if customer_key
        else None
    )
    fields = [
        Product.item_no,
        display_name,
        english_specification,
        english_packing,
        default_quote_price,
        customer_quote_price,
        ProductOverride.default_purchase_unit_price,
        chinese_name,
        chinese_specification,
        chinese_packing,
    ]
    return or_(*[func.lower(cast(field, String)).contains(needle) for field in fields])


def _catalog_rank_cursor_field(sort: str) -> str:
    if sort == PRODUCT_CATALOG_SORT_CREATED:
        return "created_at"
    return "order_count" if sort == PRODUCT_CATALOG_SORT_PI_ORDERS else "usage_count"


def _catalog_created_expression(session: Session):
    # Access source timestamps are local China time; new local products record
    # an explicit UTC offset. Compare instants, not differently zoned ISO text.
    # Old copies without their own creation fact stay unknown.
    source_created = case(
        (Product.raw_snapshot["copied_from_product_id"].as_string().is_not(None), ""),
        else_=Product.raw_snapshot["Created"].as_string(),
    )
    value = func.trim(
        func.coalesce(
            func.nullif(Product.raw_snapshot["catalog_created_at"].as_string(), ""),
            source_created,
            "",
        )
    )
    time_part = func.substr(value, 11)
    normalized = case(
        (func.length(value) == 10, value + "T00:00:00+08:00"),
        (
            or_(
                func.lower(value).endswith("z"),
                time_part.contains("+"),
                time_part.contains("-"),
            ),
            value,
        ),
        else_=value + "+08:00",
    )
    if session.get_bind().dialect.name == "sqlite":
        epoch_ms = func.round((func.julianday(normalized) - 2440587.5) * 86400000)
    else:
        # PostgreSQL 16 validates before casting, so malformed legacy metadata
        # cannot prevent the catalog from opening.
        valid_timestamp = case(
            (
                func.pg_input_is_valid(normalized, "timestamp with time zone"),
                cast(normalized, DateTime(timezone=True)),
            ),
            else_=None,
        )
        epoch_ms = func.extract("epoch", valid_timestamp) * 1000
    return func.coalesce(cast(epoch_ms, BigInteger), -9223372036854775808)


def _product_catalog_ranked_rows(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_customer_key: str | None,
    normalized_maintenance_filter: str,
    normalized_search_scope: str,
    normalized_limit: int,
    cursor: str | None,
    normalized_sort: str = PRODUCT_CATALOG_SORT_PI_USAGE,
) -> list[tuple[Product, ProductOverride | None, int]]:
    base_statement = _product_catalog_candidate_statement(
        staff=session.info.get("staff"),
        normalized_query=(normalized_query if normalized_search_scope != PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE else ""),
        normalized_category=normalized_category,
        normalized_maintenance_filter=normalized_maintenance_filter,
        include_inactive=False,
    )
    if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE:
        picker_predicate = _product_catalog_picker_visible_query_predicate(
            query=normalized_query,
            customer_key=normalized_customer_key,
            dialect_name=session.get_bind().dialect.name,
        )
        if picker_predicate is not None:
            base_statement = base_statement.where(picker_predicate)
    created_sort = normalized_sort == PRODUCT_CATALOG_SORT_CREATED
    usage = None if created_sort else _product_catalog_pi_usage_subquery(session,
        distinct_pi=normalized_sort == PRODUCT_CATALOG_SORT_PI_ORDERS)
    usage_count = _catalog_created_expression(session) if created_sort else func.coalesce(usage.c.usage_count, 0)
    statement = (
        select(Product, ProductOverride, usage_count.label("catalog_usage_count"))
        .outerjoin(ProductOverride, ProductOverride.product_id == Product.id)
    )
    if usage is not None:
        statement = statement.outerjoin(usage, usage.c.product_id == Product.id)
    # Apply the candidate statement's WHERE criteria without duplicating its
    # FROM clause.  The outer query still hydrates only the selected page.
    for criterion in getattr(base_statement, "_where_criteria", ()):
        statement = statement.where(criterion)

    item_no_expression = _product_catalog_visible_item_no_expression()
    marker = decode_cursor(cursor)
    if marker.get("sort") not in (None, normalized_sort):
        marker = {}
    marker_field = _catalog_rank_cursor_field(normalized_sort)
    try:
        marker_usage = int(marker.get(marker_field, "0") or 0)
    except ValueError:
        marker = {}
        marker_usage = 0
    marker_item_no = marker.get("item_no", "").casefold()
    marker_product_id = marker.get("product_id", "")
    if marker_product_id and marker_field not in marker:
        # Legacy PI-usage cursors carried only product_id.  Reconstruct both
        # tie-breakers from the same SQL aggregate used for the current page.
        legacy_product = session.get(Product, marker_product_id)
        if legacy_product is None:
            marker_product_id = ""
        else:
            marker_item_no = _visible_item_no(legacy_product).casefold()
            marker_usage = int(session.scalar(select(usage_count).where(Product.id == marker_product_id))) if created_sort else int(
                session.scalar(
                    select(usage_count).where(usage.c.product_id == marker_product_id)
                )
                or 0
            )
    if marker_product_id:
        statement = statement.where(
            or_(
                usage_count < marker_usage,
                and_(usage_count == marker_usage, item_no_expression > marker_item_no),
                and_(
                    usage_count == marker_usage,
                    item_no_expression == marker_item_no,
                    Product.id > marker_product_id,
                ),
            )
        )
    statement = statement.order_by(
        usage_count.desc(),
        item_no_expression.asc(),
        Product.id.asc(),
    )
    # The SQL candidate search includes import JSON. Apply the existing visible
    # field matcher before counting page results, and scan another bounded
    # window if hidden metadata filled the first one.
    if not normalized_query:
        return session.execute(statement.limit(normalized_limit + 1)).all()
    window_size = max(normalized_limit + 1, 100)
    matching_rows = []
    while True:
        window = session.execute(statement.limit(window_size)).all()
        matching_rows.extend(row for row in window if _matches_catalog_query(row[0], row[1], normalized_query))
        if len(matching_rows) >= normalized_limit + 1 or len(window) < window_size:
            break
        last_product, _override, last_rank = window[-1]
        last_item = _visible_item_no(last_product).casefold()
        statement = statement.where(or_(
            usage_count < last_rank,
            and_(usage_count == last_rank, item_no_expression > last_item),
            and_(usage_count == last_rank, item_no_expression == last_item, Product.id > last_product.id),
        ))
    return matching_rows[:normalized_limit + 1]


def _list_product_catalog_ranked_database_page(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_customer_key: str | None,
    normalized_maintenance_filter: str,
    normalized_search_scope: str,
    normalized_limit: int,
    cursor: str | None,
    normalized_sort: str,
) -> ProductCatalogCursorPage:
    rows = _product_catalog_ranked_rows(
        session,
        normalized_query=normalized_query,
        normalized_category=normalized_category,
        normalized_customer_key=normalized_customer_key,
        normalized_maintenance_filter=normalized_maintenance_filter,
        normalized_search_scope=normalized_search_scope,
        normalized_limit=normalized_limit,
        cursor=cursor,
        normalized_sort=normalized_sort,
    )
    candidate_rows = _product_catalog_candidate_rows(
        session,
        normalized_query="" if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE else normalized_query,
        normalized_category=normalized_category,
        normalized_maintenance_filter=normalized_maintenance_filter,
        include_inactive=False,
    )
    candidate_quote_prices = _customer_quote_prices_by_product_id(
        session,
        [product.id for product, _override in candidate_rows],
        normalized_customer_key,
    )
    projection_pairs = [
        (
            (product, override),
            _catalog_entry(
                product,
                override,
                [],
                candidate_quote_prices.get(product.id),
                None,
                False,
            ),
        )
        for product, override in candidate_rows
    ]
    if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE:
        projection_pairs = [
            (row, entry)
            for row, entry in projection_pairs
            if _matches_catalog_picker_visible_query(entry, normalized_query)
        ]
        candidate_rows = [row for row, _entry in projection_pairs]
    else:
        candidate_rows = [row for row, _entry in projection_pairs
                          if _matches_catalog_query(row[0], row[1], normalized_query)]
    row_product_ids = [product.id for product, _override, _usage_count in rows]
    photos = _photos_by_product_id(session, row_product_ids)
    attachment_defaults = _attachment_defaults_by_product_id(
        session,
        product_ids=row_product_ids,
        customer_key=normalized_customer_key,
    )
    customized_ids = _product_ids_with_customer_attachment_defaults(session, row_product_ids)
    quote_prices = _customer_quote_prices_by_product_id(session, row_product_ids, normalized_customer_key)
    category_large_image_defaults = {
        row.category: bool(row.pi_large_image_default)
        for row in session.scalars(select(ProductCategoryDisplayPreference)).all()
    }
    entries = [
        _catalog_entry(
            product,
            override,
            photos.get(product.id, []),
            quote_prices.get(product.id),
            attachment_defaults.get(product.id),
            product.id in customized_ids,
            category_large_image_default=category_large_image_defaults.get(
                _catalog_category_label(product, override),
                False,
            ),
        )
        for product, override, _usage_count in rows
    ]
    page_entries, next_cursor, has_more = cursor_page(
        entries,
        page_size=normalized_limit,
        cursor_factory=lambda entry: {
            "product_id": entry.product_id,
            "item_no": entry.item_no,
            "sort": normalized_sort,
            _catalog_rank_cursor_field(normalized_sort): next(
                usage_count
                for product, _override, usage_count in rows
                if product.id == entry.product_id
            ),
        },
    )
    return ProductCatalogCursorPage(
        items=[_catalog_list_item(entry) for entry in page_entries],
        nextCursor=next_cursor,
        hasMore=has_more,
        summary=_product_catalog_projection_summary(
            session,
            candidate_rows,
            customer_key=normalized_customer_key,
        ),
    )


def list_product_catalog_summary(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    category: str | None = None,
    customer_key: str | None = None,
    maintenance_filter: str | None = None,
) -> ProductCatalogSummary:
    normalized_query = query.strip() if query else ""
    normalized_category = _clean_optional_text(category) or ""
    normalized_customer_key = _catalog_customer_key(session_factory, customer_key)
    normalized_maintenance_filter = _normalize_maintenance_filter(maintenance_filter)
    with session_factory() as session:
        entries = _filtered_product_catalog_entries(
            session,
            normalized_query=normalized_query,
            normalized_category=normalized_category,
            normalized_customer_key=normalized_customer_key,
            normalized_maintenance_filter=normalized_maintenance_filter,
            include_inactive=False,
        )
        return _product_catalog_summary(entries)


def _product_catalog_candidate_rows(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_maintenance_filter: str,
    include_inactive: bool,
) -> list[tuple[Product, ProductOverride | None]]:
    """Return the scalar product projection used to choose a cursor page.

    This query deliberately excludes photos, customer attachment JSON, quote
    rows and PI payloads.  Those relations are fetched only after the cursor
    page has selected product identities.
    """
    return session.execute(
        _product_catalog_candidate_statement(
            staff=session.info.get("staff"),
            normalized_query=normalized_query,
            normalized_category=normalized_category,
            normalized_maintenance_filter=normalized_maintenance_filter,
            include_inactive=include_inactive,
        )
    ).all()


def _product_catalog_candidate_statement(
    *,
    staff=None,
    normalized_query: str,
    normalized_category: str,
    normalized_maintenance_filter: str,
    include_inactive: bool,
):
    statement = (
        select(Product, ProductOverride)
        .outerjoin(ProductOverride, ProductOverride.product_id == Product.id)
    )
    if not include_inactive:
        statement = statement.where(Product.is_active.is_(True))

    if normalized_category and normalized_category != "all":
        category_value = func.trim(ProductOverride.category)
        if normalized_category == "未分类":
            statement = statement.where(or_(ProductOverride.category.is_(None), category_value == ""))
        else:
            statement = statement.where(category_value == normalized_category)

    # Numeric searches also target Decimal business fields.  SQLite and
    # PostgreSQL render trailing zeroes differently when casting numerics to
    # text, so keep those candidates in the scalar projection and apply the
    # exact Python matcher below instead of silently dropping a valid product.
    numeric_query = bool(normalized_query) and all(
        character.isdigit() or character in ".-+" for character in normalized_query
    )
    if normalized_query and not numeric_query:
        needle = normalized_query.casefold()
        customer_fields = [Product.customer_item_no, Product.customer_short_name]
        if staff and not staff.root_admin:
            from sqlalchemy import case
            from ..accounts.scope import readable_ids
            own = Product.id.in_(readable_ids("products", staff, grants=False))
            customer_fields = [case((own, field)) for field in customer_fields]
        query_fields = [
            Product.item_no,
            *customer_fields,
            Product.product_type,
            Product.english_name,
            Product.chinese_name,
            Product.packing,
            Product.unit,
            Product.outer_capacity,
            Product.outer_length,
            Product.outer_width,
            Product.outer_height,
            Product.outer_volume,
            Product.outer_gross_weight,
            Product.outer_net_weight,
            ProductOverride.display_name,
            ProductOverride.display_specification,
            ProductOverride.english_specification,
            ProductOverride.chinese_name,
            ProductOverride.chinese_specification,
            ProductOverride.chinese_packing,
            ProductOverride.packing,
            ProductOverride.category,
            ProductOverride.default_factory,
            ProductOverride.purchase_unit,
            ProductOverride.english_unit,
            ProductOverride.purchase_currency,
            ProductOverride.english_packing,
            ProductOverride.pending_english_packing,
            ProductOverride.moq_remark,
            ProductOverride.outer_capacity,
            ProductOverride.outer_length,
            ProductOverride.outer_width,
            ProductOverride.outer_height,
            ProductOverride.outer_volume,
            ProductOverride.outer_gross_weight,
            ProductOverride.outer_net_weight,
            Product.raw_snapshot["CHNSpecification"].as_string(),
            Product.raw_snapshot["ENGSpecification"].as_string(),
            # Source specifications and material live in the import snapshot.
            # Keeping the JSON cast in the candidate predicate preserves the
            # old broad search without materializing product relations.
            cast(Product.raw_snapshot, String),
        ]
        statement = statement.where(
            or_(*[
                func.lower(cast(field, String)).contains(needle)
                for field in query_fields
            ])
        )

    if normalized_maintenance_filter == "draft":
        statement = statement.where(
            or_(
                ProductOverride.maintenance_status.is_(None),
                func.trim(ProductOverride.maintenance_status) != "approved",
            )
        )
    elif normalized_maintenance_filter == "approved":
        statement = statement.where(ProductOverride.maintenance_status == "approved")
    elif normalized_maintenance_filter == "missing_category":
        statement = statement.where(
            or_(ProductOverride.category.is_(None), func.trim(ProductOverride.category) == "")
        )
    elif normalized_maintenance_filter == "missing_factory":
        statement = statement.where(
            or_(ProductOverride.default_factory.is_(None), func.trim(ProductOverride.default_factory) == "")
        )
    elif normalized_maintenance_filter == "customized":
        statement = statement.where(
            exists(
                select(ProductAttachmentDefault.id).where(
                    ProductAttachmentDefault.product_id == Product.id,
                    ProductAttachmentDefault.customer_key.is_not(None),
                    ProductAttachmentDefault.customer_key != "",
                )
            )
        )

    return statement


def _matches_catalog_projection_maintenance_filter(
    product: Product,
    override: ProductOverride | None,
    attachment_default: ProductAttachmentDefault | None,
    photos: list[ProductPhoto],
    maintenance_filter: str,
) -> bool:
    if not maintenance_filter or maintenance_filter in {
        "draft",
        "approved",
        "missing_category",
        "missing_factory",
        "customized",
    }:
        return True
    if maintenance_filter == "missing_attachment_defaults":
        return not _unique_texts([photo.storage_path for photo in photos])
    if maintenance_filter == "needs_maintenance":
        effective = _effective_product_business_defaults_input(product, override)
        return not _product_maintenance_complete(
            item_no=_visible_item_no(product),
            display_name=effective.display_name,
            chinese_name=effective.chinese_name,
            display_specification=effective.display_specification,
            english_specification=effective.english_specification,
            chinese_specification=effective.chinese_specification,
            category=effective.category,
            default_factory=effective.default_factory,
            default_purchase_unit_price=effective.default_purchase_unit_price,
            purchase_unit=effective.purchase_unit,
            english_unit=effective.english_unit,
            purchase_currency=effective.purchase_currency,
            packing=effective.packing,
            chinese_packing=effective.chinese_packing,
            english_packing=effective.english_packing,
            outer_capacity=effective.outer_capacity,
            photos=[photo.storage_path for photo in photos],
            side_mark_text=_completion_mark(attachment_default),
        )
    if maintenance_filter == "missing_chinese_fields":
        effective = _effective_product_business_defaults_input(product, override)
        return not (
            _clean_optional_text(effective.chinese_name)
            and _clean_optional_text(effective.chinese_specification)
            and _clean_optional_text(effective.chinese_packing)
        )
    return True


def _product_catalog_projection_summary(
    session: Session,
    rows: list[tuple[Product, ProductOverride | None]],
    *,
    customer_key: str | None,
    attachment_defaults: dict[str, ProductAttachmentDefault] | None = None,
    photos: dict[str, list[ProductPhoto]] | None = None,
) -> ProductCatalogSummary:
    product_ids = [product.id for product, _override in rows]
    attachment_defaults = attachment_defaults or _attachment_defaults_by_product_id(
        session,
        product_ids=product_ids,
        customer_key=customer_key,
    )
    photos = photos or _photos_by_product_id(session, product_ids)
    customized_ids = _product_ids_with_customer_attachment_defaults(session, product_ids)
    category_counts: Counter[str] = Counter()
    maintenance_counts = {
        "needs_maintenance": 0,
        "draft": 0,
        "approved": 0,
        "missing_category": 0,
        "missing_factory": 0,
        "missing_chinese_fields": 0,
        "missing_attachment_defaults": 0,
        "customized": len(customized_ids),
    }
    for product, override in rows:
        effective = _effective_product_business_defaults_input(product, override)
        category = _clean_optional_text(effective.category) or "未分类"
        category_counts[category] += 1
        if _maintenance_status(override) == "approved":
            maintenance_counts["approved"] += 1
        else:
            maintenance_counts["draft"] += 1
        if not _clean_optional_text(effective.category):
            maintenance_counts["missing_category"] += 1
        if not _clean_optional_text(effective.default_factory):
            maintenance_counts["missing_factory"] += 1
        if not (
            _clean_optional_text(effective.chinese_name)
            and _clean_optional_text(effective.chinese_specification)
            and _clean_optional_text(effective.chinese_packing)
        ):
            maintenance_counts["missing_chinese_fields"] += 1
        if not _unique_texts([photo.storage_path for photo in photos.get(product.id, [])]):
            maintenance_counts["missing_attachment_defaults"] += 1
        if not _product_maintenance_complete(
            item_no=_visible_item_no(product),
            display_name=effective.display_name,
            chinese_name=effective.chinese_name,
            display_specification=effective.display_specification,
            english_specification=effective.english_specification,
            chinese_specification=effective.chinese_specification,
            category=effective.category,
            default_factory=effective.default_factory,
            default_purchase_unit_price=effective.default_purchase_unit_price,
            purchase_unit=effective.purchase_unit,
            english_unit=effective.english_unit,
            purchase_currency=effective.purchase_currency,
            packing=effective.packing,
            chinese_packing=effective.chinese_packing,
            english_packing=effective.english_packing,
            outer_capacity=effective.outer_capacity,
            photos=[photo.storage_path for photo in photos.get(product.id, [])],
            side_mark_text=_completion_mark(attachment_defaults.get(product.id)),
        ):
            maintenance_counts["needs_maintenance"] += 1
    return ProductCatalogSummary(
        total=len(rows),
        maintenance_counts=maintenance_counts,
        category_counts=dict(category_counts),
        exception_count=maintenance_counts["needs_maintenance"],
    )


def _filtered_product_catalog_entries(
    session: Session,
    *,
    normalized_query: str,
    normalized_category: str,
    normalized_customer_key: str | None,
    normalized_maintenance_filter: str,
    include_inactive: bool,
    normalized_search_scope: str = "",
) -> list[ProductCatalogEntry]:
    statement = select(Product)
    if not include_inactive:
        statement = statement.where(Product.is_active.is_(True))
    products = session.scalars(statement.order_by(Product.item_no.asc(), Product.id.asc())).all()
    product_ids = [product.id for product in products]
    photos_by_product_id = _photos_by_product_id(session, product_ids)
    overrides_by_product_id = _overrides_by_product_id(session, product_ids)
    attachment_defaults_by_product_id = _attachment_defaults_by_product_id(
        session,
        product_ids=product_ids,
        customer_key=normalized_customer_key,
    )
    customized_product_ids = _product_ids_with_customer_attachment_defaults(session, product_ids)
    customer_prices_by_product_id = _customer_quote_prices_by_product_id(
        session,
        product_ids,
        normalized_customer_key,
    )
    category_large_image_defaults = {
        row.category: bool(row.pi_large_image_default)
        for row in session.scalars(select(ProductCategoryDisplayPreference)).all()
    }

    entries: list[ProductCatalogEntry] = []
    for product in products:
        override = overrides_by_product_id.get(product.id)
        attachment_default = attachment_defaults_by_product_id.get(product.id)
        entry = _catalog_entry(
            product,
            override,
            photos_by_product_id.get(product.id, []),
            customer_prices_by_product_id.get(product.id),
            attachment_default,
            product.id in customized_product_ids,
            category_large_image_default=category_large_image_defaults.get(
                _catalog_category_label(product, override),
                False,
            ),
        )
        if normalized_search_scope == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE:
            if not _matches_catalog_picker_visible_query(entry, normalized_query):
                continue
        elif not _matches_catalog_query(product, override, normalized_query):
            continue
        if not _matches_catalog_category(entry, normalized_category):
            continue
        if _matches_maintenance_filter(entry, attachment_default, normalized_maintenance_filter):
            entries.append(entry)

    entries.sort(key=_catalog_sort_key, reverse=True)
    return entries


def list_product_catalog_categories(*, session_factory: sessionmaker[Session]) -> ProductCatalogCategories:
    with session_factory() as session:
        if staff := session.info.get("staff"):
            # Only category names cross ownership boundaries, never rows or counts.
            if not staff.allows("product"):
                return ProductCatalogCategories(categories=[])
            products_table, overrides = Product.__table__, ProductOverride.__table__
            names = session.connection().scalars(
                select(func.trim(overrides.c.category)).distinct()
                .select_from(products_table.join(overrides, overrides.c.product_id == products_table.c.id))
                .where(products_table.c.is_active.is_(True), overrides.c.category.is_not(None))
            )
            categories = {name.strip() for name in names if name.strip()}
        else:
            products = session.scalars(select(Product).where(Product.is_active.is_(True))).all()
            overrides_by_product_id = _overrides_by_product_id(session, [product.id for product in products])
            categories = {_catalog_category_label(product, overrides_by_product_id.get(product.id)) for product in products}
        return ProductCatalogCategories(categories=sorted(categories, key=lambda value: value.casefold()))


def get_current_product_catalog_entry(*, session: Session, product_id: str) -> ProductCatalogEntry:
    product = session.get(Product, product_id)
    if product is None:
        raise LookupError(f"产品库中不存在该产品：{product_id}")
    if not product.is_active:
        raise ValueError(f"产品库产品已停用，不能刷新 PI 行：{product.item_no or product_id}")
    override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
    photos = _photos_by_product_id(session, [product_id]).get(product_id, [])
    return _catalog_entry(
        product,
        override,
        photos,
        attachment_default=_attachment_defaults_by_product_id(session, product_ids=[product_id],customer_key=None).get(product_id),
        category_large_image_default=_category_large_image_default(session, product, override),
    )


def apply_product_business_defaults(
    session: Session, updates: dict[str, ProductOverrideInput]
) -> dict[str, ProductOverride]:
    if not updates:
        return {}
    # Lock the parent even when a product does not have an override yet.
    product_ids = session.scalars(
        select(Product.id).where(Product.id.in_(updates)).order_by(Product.id).with_for_update(key_share=True)
    ).all()
    missing = updates.keys() - set(product_ids)
    if missing:
        raise LookupError(f"Product {min(missing)} was not found")
    overrides = {row.product_id: row for row in session.scalars(
        select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))
        .order_by(ProductOverride.product_id).with_for_update().execution_options(populate_existing=True)
    )}
    for product_id in product_ids:
        override = overrides.get(product_id)
        if override is None:
            override = ProductOverride(id=new_compact_id("product-override"), product_id=product_id)
            session.add(override)
            overrides[product_id] = override
        _apply_business_defaults(override, updates[product_id])
    return overrides


def upsert_product_business_defaults(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
    payload: ProductOverrideInput,
) -> ProductCatalogEntry:
    with session_scope(session_factory) as session:
        override = apply_product_business_defaults(session, {product_id: payload})[product_id]
        product = session.get(Product, product_id)
        session.flush()
        photos = _photos_by_product_id(session, [product.id]).get(product.id, [])
        return _catalog_entry(
            product,
            override,
            photos,
            category_large_image_default=_category_large_image_default(session, product, override),
        )


def get_product_maintenance_detail(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
    customer_key: str | None = None,
) -> ProductMaintenanceDetail:
    with session_factory() as session:
        product = session.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product {product_id} was not found")
        override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
        attachment_default = _attachment_default_for_product(
            session,
            override=override,
            product_id=product_id,
            customer_key=customer_key,
        )
        photos = _photos_by_product_id(session, [product_id]).get(product_id, [])
        return _maintenance_detail(
            session,
            product,
            override,
            attachment_default,
            photos,
            customer_key=customer_key,
        )


def update_product_maintenance(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
    payload: ProductMaintenanceUpdateInput,
) -> ProductMaintenanceDetail:
    updated_at = _clean_optional_text(payload.updated_at) or datetime.now().isoformat()
    with session_scope(session_factory) as session:
        product = session.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product {product_id} was not found")
        if staff := session.info.get("staff"):
            from ..accounts.files import check_product_path
            from ..accounts.models import BusinessOwnership,Account
            from fastapi import HTTPException
            for key in sorted({product_id,*payload.bulk_target_product_ids}):
                link=session.get(BusinessOwnership,("products",key),with_for_update=True)
                uid=session.get(Account,link.owner_id).muledger_user_id if link else None
                if not staff.manages(uid) or not staff.visible("product",uid):
                    raise HTTPException(403,"无权修改该产品")
            defaults=payload.attachment_defaults
            current=_attachment_default_for_product(session,override=session.scalar(select(ProductOverride).where(
                ProductOverride.product_id==product_id)),product_id=product_id,customer_key=defaults.customer_key)
            prior=_maintenance_attachment_default_input(current,_photos_by_product_id(session,[product_id]).get(product_id,[]))
            def paths(data):
                return set(data.product_image_paths+data.packing_image_paths+[data.mark_image_path,data.side_mark_image_path])-{None,""}
            for path in paths(defaults)-paths(prior)-{ref.logical_path for ref in defaults.durable_file_refs}:
                check_product_path(session,staff,path)
            payload.review.maintenance_reviewed_by_account_id=session.info["actor_id"]
        _apply_product_item_no(session, product, payload.item_no)
        override = _get_or_create_override(session, product_id)
        incoming = payload.business_defaults
        personal = (product.raw_snapshot or {}).get("_kaiyue_personal")
        if personal:
            # The form posts every displayed default. Only edits become permanent overrides.
            shown = _effective_product_business_defaults_input(product, override)
            incoming = ProductOverrideInput(**{
                key: value for key, value in incoming.model_dump(exclude_unset=True).items()
                if value != getattr(shown, key)
            })
        _apply_business_defaults(override, incoming)
        _apply_maintenance_review(override, payload.review, updated_at=updated_at)
        target_product_ids = _maintenance_target_product_ids(
            session,
            product_id=product_id,
            explicit_target_product_ids=payload.bulk_target_product_ids,
        )
        _claim_product_maintenance_uploads(
            session,
            product_id=product_id,
            target_product_ids=target_product_ids,
            payload=payload.attachment_defaults,
        )
        attachment_default = _get_or_create_attachment_default(
            session,
            product_id=product_id,
            customer_key=payload.attachment_defaults.customer_key,
            updated_at=updated_at,
        )
        _apply_attachment_defaults(
            attachment_default,
            payload.attachment_defaults,
            updated_at=updated_at,
            include_product_requirements=True,
            include_shared_fields=product_id in target_product_ids,
        )
        related_defaults = []
        for target_product_id in sorted(target_product_ids):
            if target_product_id == product_id:
                continue
            current_default = _get_or_create_attachment_default(
                session,
                product_id=target_product_id,
                customer_key=payload.attachment_defaults.customer_key,
                updated_at=updated_at,
            )
            related_defaults.append(current_default)
            _apply_attachment_defaults(
                current_default,
                payload.attachment_defaults,
                updated_at=updated_at,
                include_product_requirements=False,
                include_shared_fields=True,
            )
        if session.info.get("staff"):
            from .standard_images import bind
            from .standards import current as current_standard
            bind(session, attachment_default, payload.attachment_defaults.durable_file_refs,
                [current_standard(session,override.category)])
            for other in related_defaults:
                bind(session, other, payload.attachment_defaults.durable_file_refs, [attachment_default])
        requested_images = validate_attachment_storage_paths(payload.attachment_defaults.product_image_paths)
        if not personal or requested_images != [
            photo.storage_path for photo in _photos_by_product_id(session, [product_id]).get(product_id, [])
        ]:
            if personal:
                product.raw_snapshot = {**product.raw_snapshot, "_kaiyue_manual_image": True}
            _replace_catalog_product_photo(session, product, requested_images)
        session.flush()
        photos = _photos_by_product_id(session, [product_id]).get(product_id, [])
        if session.info.get("staff"):
            from .standards import public_marks
            attachment_default.public_side_mark = override.category in public_marks(session,{override.category})
        if product_maintenance_complete(
            product=product,
            override=override,
            photos=photos,
            attachment_default=attachment_default,
        ):
            override.maintenance_status = "approved"
            override.maintenance_reviewed_at = override.maintenance_reviewed_at or updated_at
            override.maintenance_reviewed_by_account_id = (
                override.maintenance_reviewed_by_account_id or "system-auto-completeness"
            )
        return _maintenance_detail(
            session,
            product,
            override,
            attachment_default,
            photos,
            customer_key=payload.attachment_defaults.customer_key,
        )


def _claim_product_maintenance_uploads(
    session: Session,
    *,
    product_id: str,
    target_product_ids: list[str],
    payload: ProductAttachmentDefaultInput,
) -> None:
    if session.info.get("staff"):
        session.info["attachment_image_versions"] = {ref.version_id for ref in payload.durable_file_refs}
    product_paths = set(payload.product_image_paths)
    shared_paths = set(payload.packing_image_paths)
    if payload.side_mark_image_path:
        shared_paths.add(payload.side_mark_image_path)
    allowed_paths = product_paths | shared_paths
    for reference in payload.durable_file_refs:
        if reference.logical_path not in allowed_paths:
            raise ValueError("durable file reference is not present in product image paths")
        claimed = claim_confirmed_upload_reference(
            session,
            reference=reference,
            actor_account_id=session.info.get("actor_id"),
            expected_owner_type="product",
            expected_owner_ids={product_id},
            allowed_upload_kinds={"product_image", "contract_attachment_image"},
            allowed_owner_roles={"product_image", "packing_image", "side_mark_image"},
        )
        if session.info.get("staff") or reference.logical_path not in shared_paths:
            continue
        for target_product_id in target_product_ids:
            if target_product_id == product_id:
                continue
            link_version(
                session,
                version_id=claimed.version.id,
                owner=FileOwner(
                    object_type="product",
                    object_id=target_product_id,
                    role=claimed.upload.owner_role,
                    link_key=claimed.upload.owner_link_key,
                ),
            )


def list_product_attachment_customizations(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
) -> ProductAttachmentCustomizationListResult:
    with session_factory() as session:
        product = session.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product {product_id} was not found")
        rows = session.scalars(
            select(ProductAttachmentDefault)
            .where(
                ProductAttachmentDefault.product_id == product_id,
                ProductAttachmentDefault.customer_key.is_not(None),
                ProductAttachmentDefault.customer_key != "",
            )
            .order_by(ProductAttachmentDefault.updated_at.desc(), ProductAttachmentDefault.customer_key.asc())
        ).all()
        return ProductAttachmentCustomizationListResult(
            product_id=product_id,
            customizations=[
                ProductAttachmentCustomizationSummary(
                    product_id=row.product_id,
                    customer_key=row.customer_key or "",
                    customized_fields=_attachment_customized_field_labels(row),
                    updated_at=row.updated_at,
                )
                for row in rows
            ],
        )


def delete_product_attachment_customization(
    *,
    session_factory: sessionmaker[Session],
    product_id: str,
    customer_key: str,
) -> ProductAttachmentCustomizationDeleteResult:
    normalized_customer_key = _clean_optional_text(customer_key)
    if not normalized_customer_key:
        raise ValueError("customer_key 不能为空")
    with session_scope(session_factory) as session:
        product = session.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product {product_id} was not found")
        row = session.scalar(
            select(ProductAttachmentDefault).where(
                ProductAttachmentDefault.product_id == product_id,
                ProductAttachmentDefault.customer_key == normalized_customer_key,
            )
        )
        if row is None:
            raise LookupError(f"产品 {product_id} 没有客户 {normalized_customer_key} 的专属附页默认")
        session.delete(row)
        return ProductAttachmentCustomizationDeleteResult(
            product_id=product_id,
            customer_key=normalized_customer_key,
            deleted=True,
        )


def copy_product_for_manual_item_no(
    *,
    session_factory: sessionmaker[Session],
    source_product_id: str,
) -> ProductCopyResult:
    with session_scope(session_factory) as session:
        source = session.get(Product, source_product_id)
        if source is None:
            raise LookupError("产品不存在，无法复制")
        source_override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == source.id))
        source_photos = _photos_by_product_id(session, [source.id]).get(source.id, [])
        source_defaults = session.scalars(
            select(ProductAttachmentDefault).where(
                ProductAttachmentDefault.product_id == source.id,
                ProductAttachmentDefault.customer_key.is_(None),
            )
        ).all()

        new_product_id = new_compact_id("product-copy")
        pending_item_no = f"{PENDING_ITEM_NO_PREFIX}{new_product_id}"
        raw_snapshot = deepcopy(source.raw_snapshot or {})
        raw_snapshot["manual_item_no_pending"] = True
        raw_snapshot["copied_from_product_id"] = source.id
        raw_snapshot["copied_from_item_no"] = _visible_item_no(source)
        raw_snapshot["catalog_created_at"] = datetime.now(UTC).isoformat()

        copied_product = Product(
            id=new_product_id,
            source_record_id=f"manual-copy-{new_product_id}",
            item_no=pending_item_no,
            customer_item_no=source.customer_item_no,
            customer_no=source.customer_no,
            customer_short_name=source.customer_short_name,
            english_name=source.english_name,
            chinese_name=source.chinese_name,
            product_type=source.product_type,
            packing=source.packing,
            unit=source.unit,
            outer_capacity=source.outer_capacity,
            outer_length=source.outer_length,
            outer_width=source.outer_width,
            outer_height=source.outer_height,
            outer_volume=source.outer_volume,
            outer_gross_weight=source.outer_gross_weight,
            outer_net_weight=source.outer_net_weight,
            raw_snapshot=raw_snapshot,
            is_active=True,
        )
        session.add(copied_product)

        if source_override is not None:
            session.add(_copied_override(source_override, product_id=new_product_id, source_item_no=_visible_item_no(source)))
        else:
            session.add(
                ProductOverride(
                    id=new_compact_id("product-override"),
                    product_id=new_product_id,
                    maintenance_status="draft",
                    maintenance_note=f"复制自 {_visible_item_no(source) or source.id}，请补充货号",
                    maintenance_updated_at=datetime.now().isoformat(),
                )
            )

        for photo in source_photos:
            session.add(
                ProductPhoto(
                    id=new_compact_id("product-photo"),
                    product_id=new_product_id,
                    source_record_id=copied_product.source_record_id,
                    item_no=pending_item_no,
                    file_name=photo.file_name,
                    storage_path=photo.storage_path,
                    sort_order=photo.sort_order,
                )
            )

        if source_defaults and session.info.get("staff"):
            # The scoped default check needs the new product and its ownership in this transaction.
            session.flush()
        copied_defaults = [
            _copied_attachment_default(source_default, product_id=new_product_id)
            for source_default in source_defaults
        ]
        session.add_all(copied_defaults)

        copied_file_paths = {
            photo.storage_path
            for photo in source_photos
            if photo.storage_path
        }
        for original, copied_default in zip(source_defaults, copied_defaults, strict=True):
            if session.info.get("staff"):
                from .standard_images import bind
                bind(session,copied_default,sources=[original])
                continue
            copied_file_paths.update(copied_default.packing_image_paths or [])
            if copied_default.side_mark_image_path:
                copied_file_paths.add(copied_default.side_mark_image_path)
        _copy_product_file_links(
            session,
            source_product_id=source.id,
            target_product_id=new_product_id,
            copied_file_paths=copied_file_paths,
        )

        session.flush()
        copied_photos = _photos_by_product_id(session, [new_product_id]).get(new_product_id, [])
        copied_override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == new_product_id))
        return ProductCopyResult(
            source_product_id=source.id,
            new_product_id=new_product_id,
            message="已复制产品，请补充货号后保存维护资料",
            product=_catalog_entry(
                copied_product,
                copied_override,
                copied_photos,
                category_large_image_default=_category_large_image_default(
                    session,
                    copied_product,
                    copied_override,
                ),
            ),
        )


def _copy_product_file_links(
    session: Session,
    *,
    source_product_id: str,
    target_product_id: str,
    copied_file_paths: set[str],
) -> None:
    if not copied_file_paths:
        return
    links = session.scalars(
        select(StorageObjectLinkRecord)
        .join(
            StorageObjectRecord,
            StorageObjectRecord.id == StorageObjectLinkRecord.storage_object_id,
        )
        .where(
            StorageObjectLinkRecord.owner_type == "product",
            StorageObjectLinkRecord.owner_id == source_product_id,
            StorageObjectLinkRecord.link_kind == "current",
            StorageObjectLinkRecord.deleted_at.is_(None),
            StorageObjectRecord.storage_path.in_(copied_file_paths),
        )
    ).all()
    for source_link in links:
        link_version(
            session,
            version_id=source_link.version_id,
            owner=FileOwner(
                object_type="product",
                object_id=target_product_id,
                role=source_link.role,
                link_key=source_link.link_key,
                link_kind="current",
            ),
        )


def create_product_for_manual_item_no(
    *,
    session_factory: sessionmaker[Session],
) -> ProductCopyResult:
    with session_scope(session_factory) as session:
        new_product_id = new_compact_id("product-new")
        pending_item_no = f"{PENDING_ITEM_NO_PREFIX}{new_product_id}"
        product = Product(
            id=new_product_id,
            source_record_id=f"manual-new-{new_product_id}",
            item_no=pending_item_no,
            customer_item_no=None,
            customer_no=None,
            customer_short_name=None,
            english_name="",
            chinese_name=None,
            product_type="unclassified",
            packing=None,
            unit=None,
            outer_capacity=Decimal("0"),
            outer_length=Decimal("0"),
            outer_width=Decimal("0"),
            outer_height=Decimal("0"),
            outer_volume=Decimal("0"),
            outer_gross_weight=Decimal("0"),
            outer_net_weight=Decimal("0"),
            raw_snapshot={
                "manual_item_no_pending": True,
                "manual_new_product": True,
                "catalog_created_at": datetime.now(UTC).isoformat(),
            },
            is_active=True,
        )
        override = ProductOverride(
            id=new_compact_id("product-override"),
            product_id=new_product_id,
            maintenance_status="draft",
            maintenance_note="新建产品，请补充货号和产品资料",
            maintenance_updated_at=datetime.now().isoformat(),
        )
        session.add(product)
        session.add(override)
        session.flush()
        return ProductCopyResult(
            source_product_id=None,
            new_product_id=new_product_id,
            message="已新建产品，请先补充货号，再继续维护其他资料",
            product=_catalog_entry(product, override, []),
        )


def _apply_business_defaults(override: ProductOverride, payload: ProductOverrideInput) -> None:
    if payload.display_name is not None:
        override.display_name = _clean_optional_text(payload.display_name)
    if "display_specification" in payload.model_fields_set:
        override.chinese_specification = _clean_optional_text(payload.display_specification)
        override.display_specification = None
    if payload.english_specification is not None:
        override.english_specification = _clean_optional_text(payload.english_specification)
    if payload.chinese_name is not None:
        override.chinese_name = _clean_optional_text(payload.chinese_name)
    if "display_specification" not in payload.model_fields_set and "chinese_specification" in payload.model_fields_set:
        override.chinese_specification = _clean_optional_text(payload.chinese_specification)
        override.display_specification = None
    if "packing" in payload.model_fields_set:
        override.chinese_packing = _clean_optional_text(payload.packing)
        override.packing = None
    elif "chinese_packing" in payload.model_fields_set:
        override.chinese_packing = _clean_optional_text(payload.chinese_packing)
        override.packing = None
    if payload.material is not None:
        override.material = _clean_optional_text(payload.material)
    if "outer_capacity" in payload.model_fields_set:
        override.outer_capacity = payload.outer_capacity
    if "outer_length" in payload.model_fields_set:
        override.outer_length = payload.outer_length
    if "outer_width" in payload.model_fields_set:
        override.outer_width = payload.outer_width
    if "outer_height" in payload.model_fields_set:
        override.outer_height = payload.outer_height
    if "outer_volume" in payload.model_fields_set:
        override.outer_volume = payload.outer_volume
    if "outer_gross_weight" in payload.model_fields_set:
        override.outer_gross_weight = payload.outer_gross_weight
    if "outer_net_weight" in payload.model_fields_set:
        override.outer_net_weight = payload.outer_net_weight
    if payload.visible_by_default is not None:
        override.visible_by_default = payload.visible_by_default
    if payload.category is not None:
        override.category = _clean_optional_text(payload.category)
    if payload.default_factory is not None:
        override.default_factory = _clean_optional_text(payload.default_factory)
    if "default_purchase_unit_price" in payload.model_fields_set:
        override.default_purchase_unit_price = payload.default_purchase_unit_price
    if payload.purchase_unit is not None:
        override.purchase_unit = _clean_optional_text(payload.purchase_unit)
    if payload.english_unit is not None:
        override.english_unit = _clean_optional_text(payload.english_unit)
    if payload.purchase_currency is not None:
        override.purchase_currency = _clean_optional_text(payload.purchase_currency)
    if "default_quote_unit_price" in payload.model_fields_set:
        override.default_quote_unit_price = payload.default_quote_unit_price
    if payload.english_packing is not None:
        override.english_packing = _clean_optional_text(payload.english_packing)
    if payload.pending_english_packing is not None:
        override.pending_english_packing = _clean_optional_text(payload.pending_english_packing)
    if payload.english_packing_confirmed is not None:
        override.english_packing_confirmed = payload.english_packing_confirmed
    if payload.moq_remark is not None:
        override.moq_remark = _clean_optional_text(payload.moq_remark)
    if "pi_large_image_override" in payload.model_fields_set:
        override.pi_large_image_override = payload.pi_large_image_override


def _catalog_entry(
    product: Product,
    override: ProductOverride | None,
    photos: list[ProductPhoto],
    customer_quote_price: ProductCustomerQuotePrice | None = None,
    attachment_default: ProductAttachmentDefault | None = None,
    has_customer_attachment_defaults: bool = False,
    *,
    category_large_image_default: bool = False,
) -> ProductCatalogEntry:
    effective = _effective_product_business_defaults_input(product, override)
    display_name = _clean_optional_text(effective.display_name) or ""
    chinese_name = _clean_optional_text(effective.chinese_name)
    chinese_specification = _clean_optional_text(effective.chinese_specification)
    english_specification = _clean_optional_text(effective.english_specification)
    purchase_unit = _clean_optional_text(effective.purchase_unit)
    english_unit = _clean_optional_text(effective.english_unit)
    chinese_packing = _clean_optional_text(effective.chinese_packing)
    outer_capacity = _decimal_or_zero(effective.outer_capacity)
    english_packing = _clean_optional_text(effective.english_packing)
    maintenance_complete = product_maintenance_complete(
        product=product,
        override=override,
        photos=photos,
        attachment_default=attachment_default,
    )
    return ProductCatalogEntry(
        product_id=product.id,
        item_no=_visible_item_no(product),
        product_type=product.product_type.strip() if product.product_type else "unclassified",
        display_name=display_name,
        chinese_name=chinese_name,
        display_specification=chinese_specification,
        english_specification=english_specification,
        chinese_specification=chinese_specification,
        customer_item_no=product.customer_item_no,
        customer_short_name=product.customer_short_name,
        packing=chinese_packing,
        chinese_packing=chinese_packing,
        unit=english_unit,
        purchase_unit=purchase_unit,
        english_unit=english_unit,
        carton_unit=None,
        outer_capacity=outer_capacity,
        outer_length=_decimal_or_zero(effective.outer_length),
        outer_width=_decimal_or_zero(effective.outer_width),
        outer_height=_decimal_or_zero(effective.outer_height),
        outer_volume=_decimal_or_zero(effective.outer_volume, zero="0.000000"),
        outer_gross_weight=_decimal_or_zero(effective.outer_gross_weight),
        outer_net_weight=_decimal_or_zero(effective.outer_net_weight),
        photos=[photo.storage_path for photo in photos],
        photo_urls=[_product_photo_url(photo) for photo in photos],
        category=effective.category,
        default_factory=effective.default_factory,
        default_purchase_unit_price=effective.default_purchase_unit_price,
        purchase_currency=effective.purchase_currency,
        default_quote_unit_price=effective.default_quote_unit_price,
        customer_quote_unit_price=customer_quote_price.unit_price if customer_quote_price else None,
        customer_quote_currency=customer_quote_price.currency if customer_quote_price else None,
        english_packing=english_packing,
        pending_english_packing=effective.pending_english_packing,
        english_packing_confirmed=bool(effective.english_packing_confirmed),
        moq_remark=effective.moq_remark,
        maintenance_status=_maintenance_status(override),
        maintenance_complete=maintenance_complete,
        maintenance_note=override.maintenance_note if override else None,
        attachment_default_side_mark_text=attachment_default.side_mark_text if attachment_default else None,
        attachment_default_mark_image_path=attachment_default.mark_image_path if attachment_default else None,
        has_customer_attachment_defaults=has_customer_attachment_defaults,
        pi_large_image_override=override.pi_large_image_override if override is not None else None,
        pi_large_image_effective=(
            bool(override.pi_large_image_override)
            if override is not None and override.pi_large_image_override is not None
            else bool(category_large_image_default)
        ),
        is_active=product.is_active,
    )


def _catalog_list_item(entry: ProductCatalogEntry) -> ProductCatalogListItem:
    payload = entry.model_dump(mode="python")
    return ProductCatalogListItem.model_validate(payload)


def _product_cursor_start_index(entries: list[ProductCatalogEntry], cursor: str | None) -> int:
    product_id = decode_cursor(cursor).get("product_id", "").strip()
    if not product_id:
        return 0
    for index, entry in enumerate(entries):
        if entry.product_id == product_id:
            return index + 1
    return 0


def _product_catalog_summary(entries: list[ProductCatalogEntry]) -> ProductCatalogSummary:
    category_counts = Counter(_catalog_entry_category_label(entry) for entry in entries)
    maintenance_counts = {
        "needs_maintenance": sum(1 for entry in entries if not entry.maintenance_complete),
        "draft": sum(1 for entry in entries if entry.maintenance_status != "approved"),
        "approved": sum(1 for entry in entries if entry.maintenance_status == "approved"),
        "missing_category": sum(1 for entry in entries if not _clean_optional_text(entry.category)),
        "missing_factory": sum(1 for entry in entries if not _clean_optional_text(entry.default_factory)),
        "missing_chinese_fields": sum(1 for entry in entries if _missing_chinese_fields(entry)),
        "missing_attachment_defaults": sum(1 for entry in entries if _missing_attachment_defaults(entry)),
        "customized": sum(1 for entry in entries if entry.has_customer_attachment_defaults),
    }
    return ProductCatalogSummary(
        total=len(entries),
        maintenance_counts=maintenance_counts,
        category_counts=dict(category_counts),
        exception_count=maintenance_counts["needs_maintenance"],
    )


def _missing_chinese_fields(entry: ProductCatalogEntry) -> bool:
    return not (
        _clean_optional_text(entry.chinese_name)
        and _clean_optional_text(entry.chinese_specification)
        and _clean_optional_text(entry.chinese_packing)
    )


def _maintenance_detail(
    session: Session,
    product: Product,
    override: ProductOverride | None,
    attachment_default: ProductAttachmentDefault | None,
    photos: list[ProductPhoto],
    *,
    customer_key: str | None = None,
) -> ProductMaintenanceDetail:
    effective = _effective_product_business_defaults_input(product, override)
    category = _clean_optional_text(effective.category)
    if not category and not (product.raw_snapshot or {}).get("_kaiyue_personal"):
        category = _clean_optional_text(product.product_type)
    resolved_attachment = resolve_effective_attachment_defaults(
        session,
        product_id=product.id,
        category=category,
        customer_key=customer_key,
    )
    resolved_fields = resolved_attachment.as_dict()
    category_default = category_attachment_default_output(session, category)
    category_display = category_display_preference_output(session, category)
    pi_large_image_override = override.pi_large_image_override if override is not None else None
    attachment_input = _maintenance_attachment_default_input(attachment_default, photos)
    if (
        attachment_default is not None
        and not attachment_input.override_fields
        and category_default.updated_at is None
    ):
        # 迁移完成前若整个品类尚无模板，继续把现有非空旧值作为可编辑值返回，
        # 避免操作员保存其他产品资料时意外清空最后一份可审计来源。
        attachment_input.override_fields = _legacy_attachment_override_fields(attachment_default)
    return ProductMaintenanceDetail(
        product=ProductMaintenanceProduct(
            product_id=product.id,
            item_no=_visible_item_no(product),
            product_type=product.product_type.strip() if product.product_type else "unclassified",
            source_record_id=product.source_record_id,
            english_name=_clean_optional_text(effective.display_name) or "",
            chinese_name=_clean_optional_text(effective.chinese_name),
            customer_item_no=product.customer_item_no,
            customer_short_name=product.customer_short_name,
            is_active=product.is_active,
            photos=[photo.storage_path for photo in photos],
            photo_urls=[_product_photo_url(photo) for photo in photos],
        ),
        business_defaults=_maintenance_business_defaults_input(product, override),
        attachment_defaults=attachment_input,
        effective_attachment_defaults={
            field: metadata["value"]
            for field, metadata in resolved_fields.items()
        },
        attachment_field_sources={
            field: {
                "source": metadata["source"],
                "source_id": metadata["source_id"],
                "source_updated_at": metadata["source_updated_at"],
            }
            for field, metadata in resolved_fields.items()
        },
        category_attachment_default=category_default,
        pi_large_image_override=pi_large_image_override,
        pi_large_image_effective=(
            bool(pi_large_image_override)
            if pi_large_image_override is not None
            else bool(category_display.pi_large_image_default)
        ),
        review=ProductMaintenanceReview(
            maintenance_status=_maintenance_status(override),
            maintenance_note=override.maintenance_note if override else None,
            maintenance_updated_at=override.maintenance_updated_at if override else None,
            maintenance_reviewed_at=override.maintenance_reviewed_at if override else None,
            maintenance_reviewed_by_account_id=override.maintenance_reviewed_by_account_id if override else None,
        ),
    )


def _override_input(override: ProductOverride | None) -> ProductOverrideInput:
    if override is None:
        return ProductOverrideInput()
    return ProductOverrideInput(
        display_name=_clean_optional_text(override.display_name),
        display_specification=_clean_optional_text(override.display_specification),
        english_specification=_clean_optional_text(override.english_specification),
        chinese_name=_clean_optional_text(override.chinese_name),
        chinese_specification=_clean_optional_text(override.chinese_specification),
        chinese_packing=_clean_optional_text(override.chinese_packing),
        material=_clean_optional_text(override.material),
        packing=_clean_optional_text(override.packing),
        outer_capacity=override.outer_capacity,
        outer_length=override.outer_length,
        outer_width=override.outer_width,
        outer_height=override.outer_height,
        outer_volume=override.outer_volume,
        outer_gross_weight=override.outer_gross_weight,
        outer_net_weight=override.outer_net_weight,
        visible_by_default=override.visible_by_default,
        category=_clean_optional_text(override.category),
        default_factory=_clean_optional_text(override.default_factory),
        default_purchase_unit_price=override.default_purchase_unit_price,
        purchase_unit=_clean_optional_text(override.purchase_unit),
        english_unit=_clean_optional_text(override.english_unit),
        purchase_currency=_clean_optional_text(override.purchase_currency),
        default_quote_unit_price=override.default_quote_unit_price,
        english_packing=_clean_optional_text(override.english_packing),
        pending_english_packing=_clean_optional_text(override.pending_english_packing),
        english_packing_confirmed=override.english_packing_confirmed,
        moq_remark=_clean_optional_text(override.moq_remark),
        pi_large_image_override=override.pi_large_image_override,
    )


def _maintenance_business_defaults_input(product: Product, override: ProductOverride | None) -> ProductOverrideInput:
    return _effective_product_business_defaults_input(product, override)


def _effective_product_business_defaults_input(
    product: Product,
    override: ProductOverride | None,
) -> ProductOverrideInput:
    override_input = _override_input(override)
    raw = product.raw_snapshot or {}
    chinese_specification = _first_text(
        override_input.chinese_specification,
        override_input.display_specification,
        raw.get("CHNSpecification"),
    )
    english_specification = _first_text(
        override_input.english_specification,
        raw.get("ENGSpecification"),
    )
    chinese_packing = _first_text(override_input.chinese_packing, override_input.packing, product.packing)
    purchase_unit = _first_text(override_input.purchase_unit, product.unit)
    english_unit = _first_text(
        override_input.english_unit,
        translate_unit_to_english_seed(purchase_unit),
    )
    english_packing = _visible_english_packing(override_input) or _translate_packing_to_english_seed(
        chinese_packing or ""
    )
    if raw.get("_kaiyue_personal"):
        # A partial transliteration is not a reliable English default.
        if not override_input.english_unit and english_unit and not english_unit.isascii():
            english_unit = None
        if not _visible_english_packing(override_input):
            if not chinese_packing:
                english_packing = raw.get("_english_packing")
            elif english_packing and re.search(r"[一-鿿]", english_packing):
                english_packing = None
    return ProductOverrideInput(
        display_name=_first_text(override_input.display_name, product.english_name),
        display_specification=chinese_specification,
        english_specification=english_specification,
        chinese_name=_first_text(override_input.chinese_name, product.chinese_name),
        chinese_specification=chinese_specification,
        chinese_packing=chinese_packing,
        material=_first_text(override_input.material, raw.get("Material")),
        packing=chinese_packing,
        outer_capacity=override_input.outer_capacity if override_input.outer_capacity is not None else product.outer_capacity,
        outer_length=override_input.outer_length if override_input.outer_length is not None else product.outer_length,
        outer_width=override_input.outer_width if override_input.outer_width is not None else product.outer_width,
        outer_height=override_input.outer_height if override_input.outer_height is not None else product.outer_height,
        outer_volume=override_input.outer_volume if override_input.outer_volume is not None else product.outer_volume,
        outer_gross_weight=(
            override_input.outer_gross_weight
            if override_input.outer_gross_weight is not None
            else product.outer_gross_weight
        ),
        outer_net_weight=(
            override_input.outer_net_weight
            if override_input.outer_net_weight is not None
            else product.outer_net_weight
        ),
        visible_by_default=override_input.visible_by_default,
        category=override_input.category,
        default_factory=override_input.default_factory,
        default_purchase_unit_price=override_input.default_purchase_unit_price,
        purchase_unit=purchase_unit,
        english_unit=english_unit,
        purchase_currency=override_input.purchase_currency or DEFAULT_PURCHASE_CURRENCY,
        default_quote_unit_price=override_input.default_quote_unit_price,
        english_packing=english_packing,
        pending_english_packing=override_input.pending_english_packing,
        english_packing_confirmed=override_input.english_packing_confirmed,
        moq_remark=override_input.moq_remark,
        pi_large_image_override=override_input.pi_large_image_override,
    )


def _completion_mark(row):
    if hasattr(row,"public_side_mark"):
        return "present" if row.public_side_mark else None
    return row.side_mark_text if row else None


def product_maintenance_complete(
    *,
    product: Product,
    override: ProductOverride | None,
    photos: list[ProductPhoto],
    attachment_default: ProductAttachmentDefault | None,
) -> bool:
    effective = _effective_product_business_defaults_input(product, override)
    return _product_maintenance_complete(
        item_no=_visible_item_no(product),
        display_name=effective.display_name,
        chinese_name=effective.chinese_name,
        display_specification=effective.display_specification,
        english_specification=effective.english_specification,
        chinese_specification=effective.chinese_specification,
        category=effective.category,
        default_factory=effective.default_factory,
        default_purchase_unit_price=effective.default_purchase_unit_price,
        purchase_unit=effective.purchase_unit,
        english_unit=effective.english_unit,
        purchase_currency=effective.purchase_currency,
        packing=effective.packing,
        chinese_packing=effective.chinese_packing,
        english_packing=effective.english_packing,
        outer_capacity=effective.outer_capacity,
        photos=[photo.storage_path for photo in photos],
        side_mark_text=_completion_mark(attachment_default),
    )


def _attachment_default_input(attachment_default: ProductAttachmentDefault | None) -> ProductAttachmentDefaultInput:
    if attachment_default is None:
        return ProductAttachmentDefaultInput()
    return ProductAttachmentDefaultInput(
        customer_key=attachment_default.customer_key,
        override_fields=list(attachment_default.override_fields or []),
        delivery_place=attachment_default.delivery_place,
        color_quantity_note=attachment_default.color_quantity_note,
        show_color_quantity_note=attachment_default.show_color_quantity_note,
        packing_text=attachment_default.packing_text,
        packing_image_paths=list(attachment_default.packing_image_paths or []),
        quality_text=attachment_default.quality_text,
        product_requirements=list(attachment_default.product_requirements or []),
        other_requirements=list(attachment_default.other_requirements or []),
        mark_image_path=attachment_default.mark_image_path,
        side_mark_image_path=attachment_default.side_mark_image_path,
        side_mark_text=attachment_default.side_mark_text,
    )


def _maintenance_attachment_default_input(
    attachment_default: ProductAttachmentDefault | None,
    photos: list[ProductPhoto],
) -> ProductAttachmentDefaultInput:
    payload = _attachment_default_input(attachment_default)
    # The wire field is the product editor's photo input, never a second persisted copy.
    payload.product_image_paths = [photo.storage_path for photo in photos]
    return payload


def _legacy_attachment_override_fields(record: ProductAttachmentDefault) -> list[str]:
    result: list[str] = []
    for field in SHARED_ATTACHMENT_FIELDS:
        value = getattr(record, field, None)
        if field == "show_color_quantity_note":
            if _clean_optional_text(record.color_quantity_note):
                result.append(field)
            continue
        if isinstance(value, list):
            if value:
                result.append(field)
            continue
        if _clean_optional_text(value):
            result.append(field)
    return result


def _get_or_create_override(session: Session, product_id: str) -> ProductOverride:
    override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product_id))
    if override is not None:
        return override
    override = ProductOverride(
        id=new_compact_id("product-override"),
        product_id=product_id,
        maintenance_status="draft",
    )
    session.add(override)
    return override


def _apply_product_item_no(session: Session, product: Product, value: str | None) -> None:
    if value is None:
        return
    next_item_no = _clean_optional_text(value)
    if not next_item_no:
        if _is_pending_item_no(product):
            return
        raise ValueError("货号不能为空")
    from .ownership import check_number
    check_number(session,next_item_no,product.id)
    existing = session.scalar(select(Product).where(Product.item_no == next_item_no, Product.id != product.id))
    if existing is not None:
        raise ValueError(f"货号已存在：{next_item_no}")
    product.item_no = next_item_no
    raw_snapshot = dict(product.raw_snapshot or {})
    raw_snapshot.pop("manual_item_no_pending", None)
    product.raw_snapshot = raw_snapshot


def _copied_override(source: ProductOverride, *, product_id: str, source_item_no: str) -> ProductOverride:
    return ProductOverride(
        id=new_compact_id("product-override"),
        product_id=product_id,
        display_name=_clean_optional_text(source.display_name),
        display_specification=None,
        english_specification=_clean_optional_text(source.english_specification),
        material=_clean_optional_text(source.material),
        packing=None,
        outer_capacity=source.outer_capacity,
        outer_length=source.outer_length,
        outer_width=source.outer_width,
        outer_height=source.outer_height,
        outer_volume=source.outer_volume,
        outer_gross_weight=source.outer_gross_weight,
        outer_net_weight=source.outer_net_weight,
        visible_by_default=source.visible_by_default,
        category=_clean_optional_text(source.category),
        default_factory=_clean_optional_text(source.default_factory),
        default_purchase_unit_price=source.default_purchase_unit_price,
        purchase_unit=_clean_optional_text(source.purchase_unit),
        english_unit=_clean_optional_text(source.english_unit),
        purchase_currency=_clean_optional_text(source.purchase_currency),
        default_quote_unit_price=source.default_quote_unit_price,
        english_packing=_clean_optional_text(source.english_packing),
        pending_english_packing=_clean_optional_text(source.pending_english_packing),
        english_packing_confirmed=source.english_packing_confirmed,
        chinese_name=_clean_optional_text(source.chinese_name),
        chinese_specification=_first_text(source.chinese_specification, source.display_specification),
        chinese_packing=_first_text(source.chinese_packing, source.packing),
        moq_remark=_clean_optional_text(source.moq_remark),
        maintenance_status="draft",
        maintenance_note=f"复制自 {source_item_no or product_id}，请补充货号",
        maintenance_updated_at=datetime.now().isoformat(),
        maintenance_reviewed_at=None,
        maintenance_reviewed_by_account_id=None,
    )


def _copied_attachment_default(source: ProductAttachmentDefault, *, product_id: str) -> ProductAttachmentDefault:
    return ProductAttachmentDefault(
        id=new_compact_id("product-attachment-default"),
        product_id=product_id,
        customer_key=None,
        override_fields=list(source.override_fields or []),
        delivery_place=source.delivery_place,
        color_quantity_note=source.color_quantity_note,
        show_color_quantity_note=source.show_color_quantity_note,
        # 不复制产品图：每个产品的附页产品图应来自其自身照片，复制源产品图会造成
        # 所有复制出的产品都显示同一张他人图片（已知污染源）。
        product_image_paths=[],
        packing_text=source.packing_text,
        packing_image_paths=list(source.packing_image_paths or []),
        quality_text=source.quality_text,
        product_requirements=list(source.product_requirements or []),
        other_requirements=list(source.other_requirements or []),
        mark_text=None,
        mark_image_path=None,
        side_mark_image_path=source.side_mark_image_path,
        side_mark_text=source.side_mark_text,
        updated_at=datetime.now().isoformat(),
    )


def _apply_maintenance_review(
    override: ProductOverride,
    review,
    *,
    updated_at: str,
) -> None:
    status = _clean_optional_text(review.maintenance_status) or "draft"
    if status not in {"draft", "approved"}:
        raise ValueError("maintenance_status must be draft or approved")
    override.maintenance_status = status
    override.maintenance_note = _clean_optional_text(review.maintenance_note)
    override.maintenance_updated_at = updated_at
    if status == "approved":
        override.maintenance_reviewed_at = updated_at
        override.maintenance_reviewed_by_account_id = _clean_optional_text(
            review.maintenance_reviewed_by_account_id
        )
    else:
        override.maintenance_reviewed_at = None
        override.maintenance_reviewed_by_account_id = None


def _apply_attachment_defaults(
    record: ProductAttachmentDefault,
    payload: ProductAttachmentDefaultInput,
    *,
    updated_at: str,
    include_product_requirements: bool = True,
    include_shared_fields: bool = True,
) -> None:
    packing_image_paths = validate_attachment_storage_paths(payload.packing_image_paths)
    mark_image_path = validate_attachment_storage_path(payload.mark_image_path)
    side_mark_image_path = validate_attachment_storage_path(payload.side_mark_image_path)
    record.customer_key = _clean_optional_text(payload.customer_key)
    if include_product_requirements:
        record.product_requirements = normalize_requirement_rows(payload.product_requirements)
        record.mark_image_path = mark_image_path
    if include_shared_fields:
        override_fields = (
            list(payload.override_fields)
            if "override_fields" in payload.model_fields_set
            else list(SHARED_ATTACHMENT_FIELDS)
        )
        enabled = set(override_fields)
        record.override_fields = override_fields
        record.delivery_place = (
            _clean_optional_text(payload.delivery_place) if "delivery_place" in enabled else None
        )
        record.color_quantity_note = (
            _clean_optional_text(payload.color_quantity_note) if "color_quantity_note" in enabled else None
        )
        record.show_color_quantity_note = (
            bool(payload.show_color_quantity_note) if "show_color_quantity_note" in enabled else True
        )
        record.packing_text = _clean_optional_text(payload.packing_text) if "packing_text" in enabled else None
        record.packing_image_paths = packing_image_paths if "packing_image_paths" in enabled else []
        record.quality_text = _clean_optional_text(payload.quality_text) if "quality_text" in enabled else None
        record.other_requirements = (
            normalize_requirement_rows(payload.other_requirements) if "other_requirements" in enabled else []
        )
        record.side_mark_text = (
            _clean_optional_text(payload.side_mark_text) if "side_mark_text" in enabled else None
        )
        record.side_mark_image_path = side_mark_image_path if "side_mark_image_path" in enabled else None
    record.updated_at = updated_at


def _maintenance_target_product_ids(
    session: Session,
    *,
    product_id: str,
    explicit_target_product_ids: list[str],
) -> list[str]:
    target_product_ids = _unique_texts(explicit_target_product_ids)
    if not target_product_ids:
        return [product_id]
    existing_product_ids = set(
        session.scalars(select(Product.id).where(Product.id.in_(target_product_ids))).all()
    )
    missing_product_ids = [target_product_id for target_product_id in target_product_ids if target_product_id not in existing_product_ids]
    if missing_product_ids:
        raise LookupError(f"勾选产品不存在：{', '.join(missing_product_ids)}")
    return target_product_ids


def _overrides_by_product_id(session: Session, product_ids: list[str]) -> dict[str, ProductOverride]:
    if not product_ids:
        return {}
    rows = session.scalars(select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))).all()
    return {row.product_id: row for row in rows}


def _attachment_defaults_by_product_id(
    session: Session,
    *,
    product_ids: list[str],
    customer_key: str | None,
    for_catalog: bool = True,
) -> dict[str, ProductAttachmentDefault]:
    if not product_ids:
        return {}
    rows = session.scalars(
        select(ProductAttachmentDefault).where(ProductAttachmentDefault.product_id.in_(product_ids))
    ).all()
    normalized_customer_key = _clean_optional_text(customer_key)
    result: dict[str, ProductAttachmentDefault] = {}
    for row in rows:
        if row.customer_key == normalized_customer_key:
            result[row.product_id] = row
    for row in rows:
        if row.product_id not in result and not row.customer_key:
            result[row.product_id] = row
    if for_catalog and session.info.get("staff"):
        from .standards import public_marks
        categories = dict(session.execute(select(ProductOverride.product_id,ProductOverride.category)
            .where(ProductOverride.product_id.in_(product_ids))).all())
        valid = public_marks(session,set(categories.values()))
        for product_id in product_ids:
            public = categories.get(product_id) in valid
            if product_id in result:
                result[product_id].public_side_mark = public
            elif public:
                # Projection only. This transient row is never added to the unit of work.
                display = ProductAttachmentDefault(product_id=product_id, product_image_paths=[])
                display.public_side_mark = True
                result[product_id] = display
    return result


def _product_ids_with_customer_attachment_defaults(session: Session, product_ids: list[str]) -> set[str]:
    if not product_ids:
        return set()
    rows = session.scalars(
        select(ProductAttachmentDefault.product_id).where(
            ProductAttachmentDefault.product_id.in_(product_ids),
            ProductAttachmentDefault.customer_key.is_not(None),
            ProductAttachmentDefault.customer_key != "",
        )
    ).all()
    return set(rows)


CUSTOMER_ATTACHMENT_CUSTOMIZATION_FIELDS: tuple[tuple[str, str], ...] = (
    ("delivery_place", "交货地"),
    ("color_quantity_note", "颜色数量说明"),
    ("packing_text", "包装"),
    ("packing_image_paths", "包装图片"),
    ("quality_text", "品质"),
    ("product_requirements", "产品要求"),
    ("other_requirements", "其他要求"),
    ("mark_text", "主唛文字"),
    ("mark_image_path", "主唛图片"),
    ("side_mark_image_path", "侧唛图片"),
    ("side_mark_text", "侧唛"),
)


def _attachment_customized_field_labels(row: ProductAttachmentDefault) -> list[str]:
    labels = [
        label
        for field_name, label in CUSTOMER_ATTACHMENT_CUSTOMIZATION_FIELDS
        if _attachment_customization_value_present(getattr(row, field_name))
    ]
    if row.show_color_quantity_note is False:
        labels.append("颜色数量显示")
    return labels


def _attachment_customization_value_present(value: object) -> bool:
    if isinstance(value, list):
        if not value:
            return False
        for item in value:
            if isinstance(item, dict):
                if _clean_optional_text(item.get("text")):
                    return True
            elif _clean_optional_text(item):
                return True
        return False
    return bool(_clean_optional_text(value))


def _attachment_default_for_product(
    session: Session,
    *,
    override: ProductOverride | None,
    product_id: str,
    customer_key: str | None,
) -> ProductAttachmentDefault | None:
    own_default = _attachment_defaults_by_product_id(
        session, for_catalog=False,
        product_ids=[product_id],
        customer_key=customer_key,
    ).get(product_id)
    if own_default is not None:
        return own_default
    return None


def _attachment_default_for_category(
    session: Session,
    *,
    category: str,
    customer_key: str | None,
) -> ProductAttachmentDefault | None:
    return session.scalar(
        select(ProductAttachmentDefault)
        .join(ProductOverride, ProductAttachmentDefault.product_id == ProductOverride.product_id)
        .where(
            ProductOverride.category == category,
            ProductAttachmentDefault.customer_key == customer_key,
        )
        .order_by(ProductAttachmentDefault.updated_at.desc(), ProductAttachmentDefault.id.asc())
    )


def _attachment_default_product_ids_for_category(
    session: Session,
    *,
    product_id: str,
    category: str | None,
) -> list[str]:
    normalized_category = _clean_optional_text(category)
    if not normalized_category:
        return [product_id]
    rows = session.scalars(select(ProductOverride.product_id).where(ProductOverride.category == normalized_category)).all()
    result = [row for row in rows if _clean_optional_text(row)]
    if product_id not in result:
        result.append(product_id)
    return result


def _get_or_create_attachment_default(
    session: Session,
    *,
    product_id: str,
    customer_key: str | None,
    updated_at: str,
) -> ProductAttachmentDefault:
    normalized_customer_key = _clean_optional_text(customer_key)
    if session.info.get("staff"):
        from ..accounts.models import Account
        session.get(Account, session.info["actor_id"], with_for_update=True)
    record = session.scalar(
        select(ProductAttachmentDefault).where(
            ProductAttachmentDefault.product_id == product_id,
            ProductAttachmentDefault.customer_key == normalized_customer_key,
        )
    )
    if record is not None:
        return record
    record = ProductAttachmentDefault(
        id=new_compact_id("product-attachment-default"),
        product_id=product_id,
        customer_key=normalized_customer_key,
        override_fields=[],
        show_color_quantity_note=True,
        product_image_paths=[],
        packing_image_paths=[],
        product_requirements=[],
        other_requirements=[],
        updated_at=updated_at,
    )
    session.add(record)
    return record


def _maintenance_status(override: ProductOverride | None) -> str:
    status = _clean_optional_text(override.maintenance_status if override else None)
    return status if status in {"draft", "approved"} else "draft"


def _product_maintenance_complete(
    *,
    item_no: str | None,
    display_name: str | None,
    chinese_name: str | None,
    display_specification: str | None,
    english_specification: str | None,
    chinese_specification: str | None,
    category: str | None,
    default_factory: str | None,
    default_purchase_unit_price: Decimal | None,
    purchase_unit: str | None,
    english_unit: str | None,
    purchase_currency: str | None,
    packing: str | None,
    chinese_packing: str | None,
    english_packing: str | None,
    outer_capacity: Decimal | None,
    photos: list[str],
    side_mark_text: str | None,
) -> bool:
    required_text = [
        item_no,
        display_name,
        chinese_name,
        english_specification,
        chinese_specification,
        category,
        default_factory,
        purchase_currency,
        purchase_unit,
        english_unit,
        chinese_packing,
        english_packing,
        side_mark_text,
    ]
    return (
        all(_required_value_present(value) for value in required_text)
        and _positive_decimal(default_purchase_unit_price)
        and _positive_decimal(outer_capacity)
        and bool(_unique_texts(photos or []))
    )


def _unique_texts(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _clean_optional_text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _photos_by_product_id(session: Session, product_ids: list[str]) -> dict[str, list[ProductPhoto]]:
    if not product_ids:
        return {}
    rows = session.scalars(
        select(ProductPhoto)
        .outerjoin(StorageObjectRecord, and_(
            StorageObjectRecord.storage_path == ProductPhoto.storage_path,
            StorageObjectRecord.deleted_at.is_(None),
        ))
        .outerjoin(StorageFileVersionRecord, and_(
            StorageFileVersionRecord.id == StorageObjectRecord.active_version_id,
            StorageFileVersionRecord.storage_object_id == StorageObjectRecord.id,
            StorageFileVersionRecord.status == "confirmed",
        ))
        .options(with_expression(ProductPhoto.content_sha256, StorageFileVersionRecord.sha256))
        .execution_options(populate_existing=True)
        .where(ProductPhoto.product_id.in_(product_ids))
        .order_by(ProductPhoto.product_id.asc(), ProductPhoto.sort_order.asc(), ProductPhoto.file_name.asc())
    ).all()
    result: dict[str, list[ProductPhoto]] = {}
    for row in rows:
        result.setdefault(row.product_id, []).append(row)
    return result


def _product_photo_url(photo: ProductPhoto) -> str:
    digest = photo.content_sha256 or ""
    version = f"sha256-{digest}" if re.fullmatch(r"[0-9a-f]{64}", digest) else "unverified"
    if photo.storage_path.startswith("generated/product-attachment-assets/"):
        url = f"/products/attachment-assets/file?storage_path={quote(photo.storage_path, safe='')}"
        return url if version == "unverified" else f"{url}&v={version}"
    if version != "unverified" and photo.storage_path.startswith("PRODUCTS/"):
        return f"/products/photo-file?storage_path={quote(photo.storage_path, safe='')}&v={version}"
    return f"/products/photos/{quote(photo.id, safe='')}?v={version}"


def _replace_catalog_product_photo(
    session: Session,
    product: Product,
    image_paths: list[str],
) -> None:
    for current in session.scalars(select(ProductPhoto).where(ProductPhoto.product_id == product.id)).all():
        session.delete(current)
    storage_path = next(iter(_unique_texts(image_paths)), None)
    if not storage_path:
        return
    file_name = storage_path.rsplit("/", 1)[-1] or "product-image"
    session.add(
        ProductPhoto(
            id=new_compact_id("product-photo"),
            product_id=product.id,
            source_record_id=product.source_record_id,
            item_no=_visible_item_no(product) or product.item_no or product.id,
            file_name=file_name,
            storage_path=storage_path,
            sort_order=1,
        )
    )


def customer_quote_line_key(pi_id: str, line_id: str, product_id: str, customer_key: str) -> str:
    # A line ID is only unique inside one PI. Keep superseded customer/product history separate.
    identity = json.dumps([pi_id, line_id, product_id, customer_key], separators=(",", ":"))
    return "piq:" + hashlib.sha256(identity.encode()).hexdigest()


def upsert_product_customer_quote_price(
    session: Session,
    *,
    product_id: str,
    customer_key: str | None,
    unit_price: Decimal | None,
    currency: str | None,
    updated_at: str | None = None,
    pi_line_id: str | None = None,
) -> ProductCustomerQuotePrice | None:
    normalized_product_id = _clean_optional_text(product_id)
    normalized_customer_key = _clean_optional_text(customer_key)
    normalized_pi_line_id = _clean_optional_text(pi_line_id)
    if not normalized_product_id or not normalized_customer_key or unit_price is None:
        return
    if normalized_pi_line_id:
        record = session.scalar(
            select(ProductCustomerQuotePrice).where(
                ProductCustomerQuotePrice.pi_line_id == normalized_pi_line_id,
            )
        )
    else:
        record = session.scalar(
            select(ProductCustomerQuotePrice)
            .where(
                ProductCustomerQuotePrice.product_id == normalized_product_id,
                ProductCustomerQuotePrice.customer_key == normalized_customer_key,
                ProductCustomerQuotePrice.pi_line_id.is_(None),
            )
            .order_by(desc(ProductCustomerQuotePrice.updated_at), desc(ProductCustomerQuotePrice.id))
        )
    if record is None:
        record = ProductCustomerQuotePrice(
            id=new_compact_id("product-customer-quote"),
            product_id=normalized_product_id,
            customer_key=normalized_customer_key,
            pi_line_id=normalized_pi_line_id,
            unit_price=unit_price,
            currency=_clean_optional_text(currency) or "USD",
            updated_at=updated_at or datetime.now().isoformat(),
        )
        session.add(record)
        return record
    record.product_id = normalized_product_id
    record.customer_key = normalized_customer_key
    record.pi_line_id = normalized_pi_line_id
    record.unit_price = unit_price
    record.currency = _clean_optional_text(currency) or record.currency or "USD"
    record.updated_at = updated_at or datetime.now().isoformat()
    return record


def _customer_quote_prices_by_product_id(
    session: Session,
    product_ids: list[str],
    customer_key: str | None,
) -> dict[str, ProductCustomerQuotePrice]:
    normalized_customer_key = _clean_optional_text(customer_key)
    if not product_ids or not normalized_customer_key:
        return {}
    rows = session.scalars(
        select(ProductCustomerQuotePrice)
        .where(
            ProductCustomerQuotePrice.product_id.in_(product_ids),
            ProductCustomerQuotePrice.customer_key == normalized_customer_key,
        )
        .order_by(
            ProductCustomerQuotePrice.product_id,
            desc(ProductCustomerQuotePrice.updated_at),
            desc(ProductCustomerQuotePrice.id),
        )
    ).all()
    latest_by_product_id: dict[str, ProductCustomerQuotePrice] = {}
    for row in rows:
        latest_by_product_id.setdefault(row.product_id, row)
    return latest_by_product_id


def _matches_catalog_query(product: Product, override: ProductOverride | None, query: str) -> bool:
    if not query:
        return True
    needle = query.casefold()
    # Match the same values shown on the card, including imports with no overrides.
    effective = _effective_product_business_defaults_input(product, override)
    haystack = [
        _visible_item_no(product),
        effective.display_name,
        effective.chinese_name,
        product.customer_item_no,
        product.customer_short_name,
        effective.category or product.product_type,
        effective.packing,
        effective.display_specification,
        effective.english_specification,
        effective.default_factory,
        effective.purchase_unit,
        effective.english_unit,
        effective.moq_remark,
        effective.chinese_specification,
        effective.chinese_packing,
        effective.pending_english_packing,
        effective.english_packing,
        effective.outer_length,
        effective.outer_width,
        effective.outer_height,
        effective.outer_volume,
        effective.outer_capacity,
        effective.outer_gross_weight,
        effective.outer_net_weight,
    ]
    return any(needle in str(value).casefold() for value in haystack if value is not None)


def _normalize_maintenance_filter(value: str | None) -> str:
    normalized = _clean_optional_text(value) or ""
    return normalized if normalized in MAINTENANCE_FILTERS else ""


def _normalize_catalog_sort(value: str | None) -> str:
    normalized = _clean_optional_text(value) or ""
    return normalized if normalized in {PRODUCT_CATALOG_SORT_PI_USAGE, PRODUCT_CATALOG_SORT_PI_ORDERS, PRODUCT_CATALOG_SORT_CREATED} else ""


def _normalize_catalog_search_scope(value: str | None) -> str:
    normalized = _clean_optional_text(value) or ""
    return normalized if normalized == PRODUCT_CATALOG_SEARCH_SCOPE_PICKER_VISIBLE else ""


def _matches_catalog_picker_visible_query(entry: ProductCatalogEntry, query: str) -> bool:
    if not query:
        return True
    needle = query.casefold()
    visible_values = [
        entry.item_no,
        entry.display_name,
        entry.english_specification,
        entry.english_packing,
        entry.customer_quote_unit_price if entry.customer_quote_unit_price is not None else entry.default_quote_unit_price,
        entry.default_purchase_unit_price,
        entry.chinese_name,
        entry.chinese_specification,
        entry.chinese_packing,
    ]
    return any(needle in str(value).casefold() for value in visible_values if value is not None)


MAINTENANCE_FILTERS = {
    "needs_maintenance",
    "draft",
    "approved",
    "missing_category",
    "missing_factory",
    "missing_chinese_fields",
    "missing_attachment_defaults",
    "customized",
}


def _matches_maintenance_filter(
    entry: ProductCatalogEntry,
    attachment_default: ProductAttachmentDefault | None,
    maintenance_filter: str,
) -> bool:
    if not maintenance_filter:
        return True
    if maintenance_filter == "needs_maintenance":
        return not entry.maintenance_complete
    if maintenance_filter == "draft":
        return entry.maintenance_status != "approved"
    if maintenance_filter == "approved":
        return entry.maintenance_status == "approved"
    if maintenance_filter == "missing_category":
        return not _clean_optional_text(entry.category)
    if maintenance_filter == "missing_factory":
        return not _clean_optional_text(entry.default_factory)
    if maintenance_filter == "missing_chinese_fields":
        return not (
            _clean_optional_text(entry.chinese_name)
            and _clean_optional_text(entry.chinese_specification)
            and _clean_optional_text(entry.chinese_packing)
        )
    if maintenance_filter == "missing_attachment_defaults":
        return _missing_attachment_defaults(entry)
    if maintenance_filter == "customized":
        return entry.has_customer_attachment_defaults
    return True


def _matches_catalog_category(entry: ProductCatalogEntry, category: str) -> bool:
    if not category or category == "all":
        return True
    if category == "未分类":
        return _catalog_entry_category_label(entry) == "未分类"
    return _catalog_entry_category_label(entry) == category


def _catalog_entry_category_label(entry: ProductCatalogEntry) -> str:
    category = _clean_optional_text(entry.category)
    if category:
        return category
    return "未分类"


def _catalog_category_label(product: Product, override: ProductOverride | None) -> str:
    override_input = _override_input(override)
    category = _clean_optional_text(override_input.category)
    if category:
        return category
    return "未分类"


def _category_large_image_default(
    session: Session,
    product: Product,
    override: ProductOverride | None,
) -> bool:
    category = _catalog_category_label(product, override)
    if category == "未分类":
        return False
    preference = session.get(ProductCategoryDisplayPreference, category)
    return bool(preference.pi_large_image_default) if preference is not None else False


def _missing_product_required_fields(entry: ProductCatalogEntry) -> bool:
    required_values = [
        entry.item_no,
        entry.display_name,
        entry.chinese_name,
        entry.english_specification,
        entry.chinese_specification,
        entry.category,
        entry.default_factory,
        entry.default_purchase_unit_price,
        entry.purchase_unit,
        entry.english_unit,
        entry.chinese_packing,
        entry.english_packing,
    ]
    return any(not _required_value_present(value) for value in required_values)


def _missing_attachment_defaults(entry: ProductCatalogEntry) -> bool:
    return not _unique_texts(entry.photos or [])


def _required_value_present(value: object) -> bool:
    if value is None:
        return False
    return bool(str(value).strip())


def _positive_decimal(value: Decimal | None) -> bool:
    if value is None:
        return False
    try:
        return Decimal(value) > 0
    except Exception:
        return False


def _decimal_or_zero(value: Decimal | None, *, zero: str = "0.0000") -> Decimal:
    if value is None:
        return Decimal(zero)
    return Decimal(value)


def _catalog_sort_key(entry: ProductCatalogEntry) -> tuple[str, str]:
    item_no = _clean_optional_text(entry.item_no) or ""
    return (item_no.casefold(), entry.product_id)


def _pi_usage_counts_by_product_id(
    session: Session,
    entries: list[ProductCatalogEntry],
) -> dict[str, int]:
    product_ids = {entry.product_id for entry in entries}
    product_id_by_item_no = {
        normalized_item_no: entry.product_id
        for entry in entries
        if (normalized_item_no := _normalized_catalog_item_no(entry.item_no))
    }
    counts: Counter[str] = Counter()
    if not product_ids and not product_id_by_item_no:
        return {}
    for record in session.scalars(select(BusinessPiRecord)).all():
        lines = record.pi_payload.get("lines") if isinstance(record.pi_payload, dict) else None
        if not isinstance(lines, list):
            continue
        for line in lines:
            if not isinstance(line, dict) or line.get("enabled") is False:
                continue
            product_id = _clean_optional_text(line.get("product_id"))
            if product_id and product_id in product_ids:
                counts[product_id] += 1
                continue
            item_no = _normalized_catalog_item_no(line.get("item_no"))
            fallback_product_id = product_id_by_item_no.get(item_no)
            if fallback_product_id:
                counts[fallback_product_id] += 1
    return dict(counts)


def _normalized_catalog_item_no(value: object) -> str:
    return str(value or "").strip().casefold()


def _natural_item_no_key(item_no: str) -> list[tuple[int, str | int]]:
    parts = re.split(r"(\d+)", item_no.casefold())
    return [(0, int(part)) if part.isdigit() else (1, part) for part in parts if part]


def _mu_item_no_rank(item_no: str) -> int:
    normalized = item_no.strip().casefold()
    if normalized.startswith(("mhl", "mul")):
        return 0
    if normalized:
        return 1
    return 2


def _visible_item_no(product: Product) -> str:
    if _is_pending_item_no(product):
        return ""
    return product.item_no


def _is_pending_item_no(product: Product) -> bool:
    raw = product.raw_snapshot or {}
    return bool(raw.get("manual_item_no_pending")) or product.item_no.startswith(PENDING_ITEM_NO_PREFIX)


def _visible_english_packing(override: ProductOverrideInput) -> str | None:
    english_packing = _clean_optional_text(override.english_packing)
    pending = _clean_optional_text(override.pending_english_packing)
    return english_packing or pending


def _translate_packing_to_english_seed(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    replacements = [
        ("，", ","),
        ("；", ";"),
        ("：", ":"),
        ("（", "("),
        ("）", ")"),
        ("每", "each "),
        ("码", "yds"),
        ("米", "m"),
        ("条", "pcs"),
        ("个", "pcs"),
        ("只", "pcs"),
        ("件", "pcs"),
        ("包", "bag"),
        ("袋", "bag"),
        ("盒", "box"),
        ("箱", "ctn"),
        ("卷", "roll"),
        ("打", "dozen"),
        ("套", "set"),
    ]
    for source, target in replacements:
        text = text.replace(source, target)
    text = re.sub(r"\s+", " ", text)
    text = text.replace("yds/pcs", "yds/pc")
    text = text.replace(" /", "/").replace("/ ", "/")
    text = text.replace(", ", ",")
    return text.strip() or None


def _first_text(*values: object) -> str | None:
    for value in values:
        text = _clean_optional_text(value)
        if text:
            return text
    return None


def _clean_optional_text(value: object) -> str | None:
    return clean_text_preserving_format(value)
