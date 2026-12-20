from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from openpyxl import load_workbook
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.products.imports import (
    _normalize_rows,
    _upsert_product,
    deleted_source_record_ids,
)
from mu_contract_api.modules.products.models import (
    Product,
    ProductImportRecord,
    ProductImportRun,
    ProductImportStatus,
    ProductPhoto,
)


EXPECTED_CUSTOMER_ITEM_COLUMNS: tuple[str, ...] = (
    "RecordID",
    "ItemNo",
    "CustomerItemNo",
    "CustomerNo",
    "CustomerShortName",
    "CHNItemName",
    "ENGItemName",
    "CHNSpecification",
    "ENGSpecification",
    "Material",
    "cpcz",
    "Barcode",
    "Unit",
    "ItemConstruction",
    "HSCode",
    "CustomsCHNName",
    "CustomsENGName",
    "Packing",
    "InnerCapacity",
    "InnerLength",
    "InnerWidth",
    "InnerHeight",
    "InnerVolume",
    "InnerUnit",
    "InnerWeight",
    "InnerNetWeight",
    "OuterCapacity",
    "CartonUnit",
    "OuterLength",
    "OuterWidth",
    "OuterHeight",
    "OuterVolume",
    "OuterGrossWeight",
    "OuterNetWeight",
    "Container20",
    "Container40",
    "Container40HQ",
    "Created",
    "LastModified",
)


@dataclass(frozen=True)
class ProductSyncConfig:
    base_dir: str = "PRODUCTS"
    product_file_name: str = "客户产品.xlsx"
    photo_dir_name: str = "MU-KaiYue_Photos"
    photo_map_name: str = "photo_map.csv"
    user_id: str = ""
    daily_time: str = "02:30"
    timezone: str = "Asia/Shanghai"


class ProductSyncConfigOutput(BaseModel):
    enabled: bool
    daily_time: str
    timezone: str
    user_id: str
    source_database_configured: bool
    product_xlsx_path: str
    photo_dir_path: str
    photo_map_path: str
    business_rule_source: str
    expected_columns: list[str]


class ProductSyncExecuteRequest(BaseModel):
    source_name: str = "scheduled-kaiyue-product-sync"
    now: str
    use_database_source: bool = False
    import_run_id: str | None = None


class ProductSyncExecuteResult(BaseModel):
    import_run_id: str
    source_name: str
    source_mode: str
    total_rows: int
    added_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    photo_count: int
    errors: list[str] = Field(default_factory=list)


def build_product_sync_config_output(
    *,
    enabled: bool,
    daily_time: str,
    timezone: str = ProductSyncConfig.timezone,
    user_id: str,
    source_database_url: str | None,
    product_xlsx_path: Path,
    photo_dir_path: Path,
    photo_map_path: Path,
) -> ProductSyncConfigOutput:
    return ProductSyncConfigOutput(
        enabled=enabled,
        daily_time=daily_time,
        timezone=timezone,
        user_id=user_id,
        source_database_configured=bool(source_database_url),
        product_xlsx_path=str(product_xlsx_path),
        photo_dir_path=str(photo_dir_path),
        photo_map_path=str(photo_map_path),
        business_rule_source="PRODUCTS/export_kaiyue.ps1",
        expected_columns=list(EXPECTED_CUSTOMER_ITEM_COLUMNS),
    )


def build_customer_items_query(
    *,
    available_columns: set[str],
    user_id: str,
    existing_record_ids: set[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    selected_columns = [column for column in EXPECTED_CUSTOMER_ITEM_COLUMNS if column in available_columns]
    if "RecordID" not in selected_columns:
        raise ValueError("CustomerItems must expose RecordID")
    quoted_columns = ", ".join(f"[{column.replace(']', ']]')}]" for column in selected_columns)
    params: dict[str, Any] = {"user_id": user_id}
    where_parts = ["UserID = :user_id"]
    record_ids = sorted(existing_record_ids or set())
    if record_ids:
        names = []
        for index, record_id in enumerate(record_ids):
            name = f"record_id_{index}"
            params[name] = record_id
            names.append(f":{name}")
        where_parts.append(f"RecordID NOT IN ({', '.join(names)})")
    query = (
        f"SELECT {quoted_columns}\n"
        "FROM dbo.CustomerItems\n"
        f"WHERE {' AND '.join(where_parts)}\n"
        "ORDER BY Created DESC"
    )
    return query, params


def execute_product_sync(
    request: ProductSyncExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
    product_xlsx_path: Path,
    photo_map_path: Path,
    source_database_url: str | None = None,
    user_id: str = ProductSyncConfig.user_id,
) -> ProductSyncExecuteResult:
    rows = (
        _load_rows_from_database(
            database_url=source_database_url,
            session_factory=session_factory,
            user_id=user_id,
        )
        if request.use_database_source and source_database_url
        else load_product_rows_from_xlsx(product_xlsx_path)
    )
    photo_rows = load_photo_map_rows(photo_map_path)
    return execute_product_sync_from_rows(
        rows,
        photo_rows=photo_rows,
        session_factory=session_factory,
        import_run_id=request.import_run_id or f"product-sync-{uuid4()}",
        source_name=request.source_name,
        now=_parse_datetime(request.now),
        source_mode="database" if request.use_database_source and source_database_url else "reference_files",
    )


def execute_product_sync_from_rows(
    rows: list[dict[str, Any]],
    *,
    photo_rows: list[dict[str, str]],
    session_factory: sessionmaker[Session],
    import_run_id: str,
    source_name: str,
    now: datetime,
    source_mode: str,
) -> ProductSyncExecuteResult:
    normalized = _normalize_rows(rows)
    added_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = len(normalized.errors)
    errors = [f"row {error.row}: {error.message}" for error in normalized.errors]
    photo_count = 0

    with session_scope(session_factory) as session:
        if session.get(ProductImportRun, import_run_id) is not None:
            raise ValueError(f"product sync run {import_run_id} already exists")
        run = ProductImportRun(
            id=import_run_id,
            source_name=source_name,
            status=ProductImportStatus.COMPLETED,
            total_rows=len(rows),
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

        seen: set[tuple[str, str]] = set()
        products_by_record_id: dict[str, Product] = {}
        for row_number, draft in normalized.drafts:
            if draft.source_record_id in deleted_sources:
                skipped_count += 1
                session.add(
                    ProductImportRecord(
                        id=str(uuid4()),
                        import_run_id=import_run_id,
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        status="skipped",
                        message="source product was explicitly deleted",
                        raw_snapshot=draft.raw_snapshot,
                    )
                )
                continue

            key = (draft.source_record_id, draft.item_no)
            if key in seen:
                skipped_count += 1
                session.add(
                    ProductImportRecord(
                        id=str(uuid4()),
                        import_run_id=import_run_id,
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        status="skipped",
                        message="duplicate product row in this sync payload",
                        raw_snapshot=draft.raw_snapshot,
                    )
                )
                continue
            seen.add(key)
            try:
                product, status = _upsert_product(session, draft)
            except ValueError as exc:
                failed_count += 1
                errors.append(f"row {row_number}: {exc}")
                session.add(
                    ProductImportRecord(
                        id=str(uuid4()),
                        import_run_id=import_run_id,
                        product_id=None,
                        source_record_id=draft.source_record_id,
                        status="failed",
                        message=str(exc),
                        raw_snapshot=draft.raw_snapshot,
                    )
                )
                continue
            products_by_record_id[draft.source_record_id] = product
            added_count += 1 if status == "added" else 0
            updated_count += 1 if status == "updated" else 0
            session.add(
                ProductImportRecord(
                    id=str(uuid4()),
                    import_run_id=import_run_id,
                    product_id=product.id,
                    source_record_id=draft.source_record_id,
                    status=status,
                    message=None,
                    raw_snapshot=draft.raw_snapshot,
                )
            )

        photo_count = _replace_product_photos(session, products_by_record_id, photo_rows)
        run.added_count = added_count
        run.updated_count = updated_count
        run.skipped_count = skipped_count
        run.failed_count = failed_count

    return ProductSyncExecuteResult(
        import_run_id=import_run_id,
        source_name=source_name,
        source_mode=source_mode,
        total_rows=len(rows),
        added_count=added_count,
        updated_count=updated_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        photo_count=photo_count,
        errors=errors,
    )


def load_product_rows_from_xlsx(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"product sync workbook not found: {path}")
    workbook = load_workbook(path, data_only=True, read_only=True)
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(value).strip() if value is not None else "" for value in rows[0]]
    result = []
    for row in rows[1:]:
        if not any(value not in (None, "") for value in row):
            continue
        result.append({header: row[index] for index, header in enumerate(headers) if header})
    return result


def load_photo_map_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _replace_product_photos(
    session: Session,
    products_by_record_id: dict[str, Product],
    photo_rows: list[dict[str, str]],
) -> int:
    count = 0
    for product in products_by_record_id.values():
        for current in session.scalars(select(ProductPhoto).where(ProductPhoto.product_id == product.id)).all():
            session.delete(current)
    for index, row in enumerate(photo_rows):
        record_id = str(row.get("RecordID") or "").strip()
        file_name = str(row.get("FileName") or "").strip()
        item_no = str(row.get("ItemNo") or "").strip()
        product = products_by_record_id.get(record_id)
        if product is None or not file_name:
            continue
        session.add(
            ProductPhoto(
                id=str(uuid4()),
                product_id=product.id,
                source_record_id=record_id,
                item_no=item_no or product.item_no,
                file_name=file_name,
                storage_path=f"PRODUCTS/MU-KaiYue_Photos/{file_name}",
                sort_order=index,
            )
        )
        count += 1
    return count


def _load_rows_from_database(
    *,
    database_url: str | None,
    session_factory: sessionmaker[Session],
    user_id: str,
) -> list[dict[str, Any]]:
    if not database_url:
        raise ValueError("product source database url is not configured")
    with session_factory() as session:
        existing_record_ids = set(session.scalars(select(Product.source_record_id)).all())
    source_engine = create_engine(database_url, pool_pre_ping=True)
    with source_engine.connect() as connection:
        available_rows = connection.execute(
            text(
                "SELECT c.name "
                "FROM sys.columns c JOIN sys.tables t ON c.object_id = t.object_id "
                "WHERE t.name = 'CustomerItems'"
            )
        ).all()
        available_columns = {str(row[0]) for row in available_rows}
        query, params = build_customer_items_query(
            available_columns=available_columns,
            user_id=user_id,
            existing_record_ids=existing_record_ids,
        )
        return [dict(row._mapping) for row in connection.execute(text(query), params).all()]


def _parse_datetime(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"now must be an ISO datetime: {value}") from exc
