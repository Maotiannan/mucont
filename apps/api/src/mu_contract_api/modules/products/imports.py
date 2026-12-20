from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.products.catalog import compose_effective_product, to_customer_catalog_item
from mu_contract_api.modules.products.manual_reviews import require_product_import_evidence
from mu_contract_api.modules.products.models import (
    Product,
    ProductDeletionMarker,
    ProductImportRecord,
    ProductImportRun,
    ProductImportStatus,
)
from mu_contract_api.modules.products.normalizer import ProductRowValidationError, normalize_source_row
from mu_contract_api.modules.products.photo_map import build_photo_map
from mu_contract_api.modules.products.schemas import ProductOverrideInput, ProductSourceDraft


class ProductImportPreviewInput(BaseModel):
    rows: list[dict[str, Any]]
    photo_rows: list[dict[str, str]] = Field(default_factory=list)


class ProductImportExecuteInput(ProductImportPreviewInput):
    source_name: str = "manual-product-import"
    confirmed: bool
    now: str
    import_run_id: str | None = None
    manual_review_evidence_id: str | None = None


class ProductImportErrorOutput(BaseModel):
    row: int
    message: str


class ProductImportRecordOutput(BaseModel):
    row: int
    status: Literal["added", "updated", "skipped", "failed"]
    product_id: str | None = None
    source_record_id: str | None = None
    message: str | None = None


class ProductImportPreviewOutput(BaseModel):
    total_rows: int
    valid_rows: int
    failed_rows: int
    errors: list[ProductImportErrorOutput]
    matched_photos: int
    unmatched_photo_rows: list[dict[str, str]]
    product_record_ids_without_photo: list[str]
    catalog_items: list[dict[str, Any]]


class ProductImportExecuteOutput(ProductImportPreviewOutput):
    import_run_id: str
    source_name: str
    status: ProductImportStatus
    added_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    records: list[ProductImportRecordOutput]
    manual_review_evidence: ManualReviewEvidenceReference


def preview_product_import(payload: ProductImportPreviewInput) -> ProductImportPreviewOutput:
    normalized = _normalize_rows(payload.rows)
    photo_result = build_photo_map(
        {(draft.source_record_id, draft.item_no) for _, draft in normalized.drafts},
        payload.photo_rows,
    )
    catalog_items = []
    for _, draft in normalized.drafts:
        effective = compose_effective_product(
            draft,
            ProductOverrideInput(),
            photos=photo_result.photos_by_record_id.get(draft.source_record_id, []),
        )
        catalog_items.append(to_customer_catalog_item(effective).model_dump(mode="json"))

    return ProductImportPreviewOutput(
        total_rows=len(payload.rows),
        valid_rows=len(normalized.drafts),
        failed_rows=len(normalized.errors),
        errors=normalized.errors,
        matched_photos=photo_result.matched_count,
        unmatched_photo_rows=photo_result.unmatched_photo_rows,
        product_record_ids_without_photo=sorted(photo_result.product_record_ids_without_photo),
        catalog_items=catalog_items,
    )


def execute_product_import(
    payload: ProductImportExecuteInput,
    *,
    session_factory: sessionmaker[Session],
) -> ProductImportExecuteOutput:
    if not payload.confirmed:
        raise ValueError("manual confirmation is required before executing product import")

    normalized = _normalize_rows(payload.rows)
    photo_result = build_photo_map(
        {(draft.source_record_id, draft.item_no) for _, draft in normalized.drafts},
        payload.photo_rows,
    )
    now = _parse_datetime(payload.now)
    import_run_id = _optional_text(payload.import_run_id)
    if import_run_id is None:
        raise ValueError("import_run_id is required before executing product import with manual review evidence")
    source_name = _optional_text(payload.source_name) or "manual-product-import"
    records: list[ProductImportRecordOutput] = []
    added_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = len(normalized.errors)

    with session_scope(session_factory) as session:
        manual_review_evidence = require_product_import_evidence(
            session,
            evidence_id=payload.manual_review_evidence_id,
            import_run_id=import_run_id,
        )
        if session.get(ProductImportRun, import_run_id) is not None:
            raise ValueError(f"product import run {import_run_id} already exists")

        run = ProductImportRun(
            id=import_run_id,
            source_name=source_name,
            status=ProductImportStatus.COMPLETED,
            total_rows=len(payload.rows),
            added_count=0,
            updated_count=0,
            skipped_count=0,
            failed_count=0,
            started_at=now,
            completed_at=now,
        )
        session.add(run)
        session.flush()
        deleted_sources = deleted_source_record_ids(
            session,
            [draft.source_record_id for _, draft in normalized.drafts],
        )

        for error in normalized.errors:
            raw_snapshot = payload.rows[error.row - 1] if error.row - 1 < len(payload.rows) else {}
            records.append(
                ProductImportRecordOutput(
                    row=error.row,
                    status="failed",
                    product_id=None,
                    source_record_id=_source_record_id(raw_snapshot),
                    message=error.message,
                )
            )
            session.add(
                ProductImportRecord(
                    id=str(uuid4()),
                    import_run_id=import_run_id,
                    product_id=None,
                    source_record_id=_source_record_id(raw_snapshot),
                    status="failed",
                    message=error.message,
                    raw_snapshot=raw_snapshot,
                )
            )

        seen_keys: set[tuple[str, str]] = set()
        for row_number, draft in normalized.drafts:
            if draft.source_record_id in deleted_sources:
                message = "source product was explicitly deleted"
                skipped_count += 1
                records.append(
                    ProductImportRecordOutput(
                        row=row_number,
                        status="skipped",
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        message=message,
                    )
                )
                session.add(_import_record(import_run_id, draft, None, "skipped", message))
                continue

            dedupe_key = (draft.source_record_id, draft.item_no)
            if dedupe_key in seen_keys:
                message = "duplicate product row in this import payload"
                skipped_count += 1
                records.append(
                    ProductImportRecordOutput(
                        row=row_number,
                        status="skipped",
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        message=message,
                    )
                )
                session.add(_import_record(import_run_id, draft, None, "skipped", message))
                continue
            seen_keys.add(dedupe_key)

            try:
                product, status = _upsert_product(session, draft)
            except ValueError as exc:
                failed_count += 1
                records.append(
                    ProductImportRecordOutput(
                        row=row_number,
                        status="failed",
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        message=str(exc),
                    )
                )
                session.add(_import_record(import_run_id, draft, None, "failed", str(exc)))
                continue

            if status == "added":
                added_count += 1
            else:
                updated_count += 1
            records.append(
                ProductImportRecordOutput(
                    row=row_number,
                    status=status,
                    product_id=product.id,
                    source_record_id=draft.source_record_id,
                    message=None,
                )
            )
            session.add(_import_record(import_run_id, draft, product.id, status, None))

        run.added_count = added_count
        run.updated_count = updated_count
        run.skipped_count = skipped_count
        run.failed_count = failed_count
        session.flush()

    catalog_items = []
    for _, draft in normalized.drafts:
        effective = compose_effective_product(
            draft,
            ProductOverrideInput(),
            photos=photo_result.photos_by_record_id.get(draft.source_record_id, []),
        )
        catalog_items.append(to_customer_catalog_item(effective).model_dump(mode="json"))

    return ProductImportExecuteOutput(
        total_rows=len(payload.rows),
        valid_rows=len(normalized.drafts),
        failed_rows=failed_count,
        errors=normalized.errors,
        matched_photos=photo_result.matched_count,
        unmatched_photo_rows=photo_result.unmatched_photo_rows,
        product_record_ids_without_photo=sorted(photo_result.product_record_ids_without_photo),
        catalog_items=catalog_items,
        import_run_id=import_run_id,
        source_name=source_name,
        status=ProductImportStatus.COMPLETED,
        added_count=added_count,
        updated_count=updated_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        records=records,
        manual_review_evidence=manual_review_evidence,
    )


class _NormalizedRows(BaseModel):
    drafts: list[tuple[int, ProductSourceDraft]]
    errors: list[ProductImportErrorOutput]


def _normalize_rows(rows: list[dict[str, Any]]) -> _NormalizedRows:
    drafts: list[tuple[int, ProductSourceDraft]] = []
    errors: list[ProductImportErrorOutput] = []
    for index, row in enumerate(rows, start=1):
        try:
            drafts.append((index, normalize_source_row(row)))
        except ProductRowValidationError as exc:
            errors.append(ProductImportErrorOutput(row=index, message=str(exc)))
    return _NormalizedRows(drafts=drafts, errors=errors)


def deleted_source_record_ids(session: Session, source_record_ids: list[str]) -> set[str]:
    normalized_ids = {
        source_record_id.strip()
        for source_record_id in source_record_ids
        if source_record_id and source_record_id.strip()
    }
    if not normalized_ids:
        return set()
    return set(
        session.scalars(
            select(ProductDeletionMarker.source_record_id).where(
                ProductDeletionMarker.source_record_id.in_(normalized_ids)
            )
        ).all()
    )


def _upsert_product(session: Session, draft: ProductSourceDraft) -> tuple[Product, Literal["added", "updated"]]:
    source_match = session.scalar(select(Product).where(Product.source_record_id == draft.source_record_id))
    from .ownership import check_number
    check_number(session,draft.item_no,source_match.id if source_match else None)
    item_match = session.scalar(select(Product).where(Product.item_no == draft.item_no))
    if source_match is not None and item_match is not None and source_match.id != item_match.id:
        raise ValueError(
            "source_record_id and item_no refer to different existing products: "
            f"{source_match.id} and {item_match.id}"
        )
    product = source_match or item_match
    values = _product_values(draft)
    if product is None:
        product = Product(id=str(uuid4()), **values)
        session.add(product)
        return product, "added"

    for key, value in values.items():
        setattr(product, key, value)
    return product, "updated"


def _product_values(draft: ProductSourceDraft) -> dict[str, Any]:
    return {
        "source_record_id": draft.source_record_id,
        "item_no": draft.item_no,
        "customer_item_no": draft.customer_item_no,
        "customer_no": draft.customer_no,
        "customer_short_name": draft.customer_short_name,
        "english_name": draft.english_name,
        "chinese_name": draft.chinese_name,
        "product_type": draft.product_type.strip() if draft.product_type else "unclassified",
        "packing": draft.packing,
        "unit": draft.unit,
        "outer_capacity": draft.outer_capacity,
        "outer_length": draft.outer_length,
        "outer_width": draft.outer_width,
        "outer_height": draft.outer_height,
        "outer_volume": draft.outer_volume,
        "outer_gross_weight": draft.outer_gross_weight,
        "outer_net_weight": draft.outer_net_weight,
        "raw_snapshot": draft.raw_snapshot,
        "is_active": True,
    }


def _import_record(
    import_run_id: str,
    draft: ProductSourceDraft,
    product_id: str | None,
    status: str,
    message: str | None,
) -> ProductImportRecord:
    return ProductImportRecord(
        id=str(uuid4()),
        import_run_id=import_run_id,
        product_id=product_id,
        source_record_id=draft.source_record_id,
        status=status,
        message=message,
        raw_snapshot=draft.raw_snapshot,
    )


def _parse_datetime(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"now must be an ISO datetime: {value}") from exc


def _source_record_id(row: dict[str, Any]) -> str | None:
    value = row.get("RecordID")
    normalized = str(value).strip() if value is not None else ""
    return normalized or None


def _optional_text(value: str | None) -> str | None:
    normalized = value.strip() if value else ""
    return normalized or None
