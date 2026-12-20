"""Personal KaiYue import. No persisted upload or product writes before confirmation."""

import csv
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import zlib
from collections import Counter
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import PurePosixPath
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from ...core.request_metrics import measure_zip_stage
from ..accounts.models import Account, BusinessOwnership
from ..file_storage.schemas import FileOwner, PublishRequest, ReplicaError, ReplicaUnavailableError
from ..platform.manual_reviews import (
    ManualReviewEvidenceSubmitRequest,
    build_manual_review_evidence,
)
from ..platform.models import ManualReviewEvidenceRecord
from ..platform.repository import persist_audit_event
from .catalog import (
    PENDING_ITEM_NO_PREFIX,
    _effective_product_business_defaults_input,
    _get_or_create_override,
)
from .imports import _import_record, _product_values, deleted_source_record_ids
from .kaiyue_zip import MAX_UPLOAD, parse
from .manual_reviews import PRODUCT_IMPORT_CHECKPOINTS, require_product_import_evidence
from .models import (
    Product,
    ProductImportRecord,
    ProductImportRun,
    ProductImportStatus,
    ProductOverride,
    ProductPhoto,
)
from .normalizer import clean_text

_LOCAL_KEY = secrets.token_bytes(32)
_SLOT = threading.BoundedSemaphore(1)


def _existing(db, ids, numbers, lock):
    # Global unique indexes apply even when the other product is inaccessible.
    p, o, a = Product.__table__, BusinessOwnership.__table__, Account.__table__
    query = (
        select(p.c.id, p.c.source_record_id, p.c.item_no, o.c.owner_id, o.c.revision, a.c.name)
        .select_from(
            p.outerjoin(o, and_(o.c.kind == "products", o.c.object_id == p.c.id)).outerjoin(
                a, a.c.id == o.c.owner_id
            )
        )
        .where(or_(p.c.source_record_id.in_(ids), p.c.item_no.in_(numbers)))
        .order_by(p.c.id)
    )
    if lock:
        query = query.with_for_update(of=p)
    found = db.connection().execute(query).all()
    own = {x.id for x in found if x.owner_id == db.info["actor_id"]}
    if lock:
        db.execute(
            select(BusinessOwnership)
            .where(BusinessOwnership.kind == "products", BusinessOwnership.object_id.in_(own))
            .order_by(BusinessOwnership.object_id)
            .with_for_update()
        ).all()
        found = db.connection().execute(query).all()
        if any(x.owner_id != db.info["actor_id"] for x in found if x.id in own):
            raise HTTPException(409, "产品归属已变化，请重新预览")
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(own)))}
    overrides = {
        x.product_id: x
        for x in db.scalars(select(ProductOverride).where(ProductOverride.product_id.in_(own)))
    }
    photos = {}
    for photo in db.scalars(
        select(ProductPhoto)
        .where(ProductPhoto.product_id.in_(own))
        .order_by(ProductPhoto.sort_order, ProductPhoto.id)
    ):
        photos.setdefault(photo.product_id, []).append(photo)
    return (
        {x.source_record_id: x for x in found},
        {x.item_no: x for x in found},
        products,
        overrides,
        photos,
    )


class Correction(BaseModel):
    record: str = Field(min_length=1, max_length=64)
    item: str = Field(min_length=1, max_length=64)


def _category(value):
    name = value.strip()
    if len(name) > 128 or name == "all" or any(ord(c) < 32 for c in name):
        raise HTTPException(400, "品类名称无效，请使用不超过 128 字的名称")
    return "" if name == "未分类" else name


def _merged(d, product):
    raw = dict(product.raw_snapshot or {}) if product else {}
    values = _product_values(d)
    for key in ("customer_item_no", "customer_no", "customer_short_name", "product_type"):
        if product:
            values[key] = getattr(product, key)
    for key, value in d.raw_snapshot.items():
        if clean_text(value) and (not key.startswith("Outer") or Decimal(value) > 0):
            raw[key] = value
    for key, value in values.items():
        if product and (value is None or value == 0):
            values[key] = getattr(product, key)
    raw["_kaiyue_personal"] = True
    packing = values["packing"]
    if packing and re.search("[A-Za-z]", packing) and not re.search("[一-鿿]", packing):
        raw["_english_packing"] = packing
        values["packing"] = None
    elif packing:
        raw.pop("_english_packing", None)
    dims = [values["outer_" + k] for k in ("length", "width", "height")]
    if all(dims):
        volume = (dims[0] * dims[1] * dims[2] / 1000000).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
        if volume >= 1000000:
            raise ValueError("按长宽高计算的体积超出范围")
        values["outer_volume"] = volume
    values["raw_snapshot"] = raw
    return values


def _plan(db, package, lock, changes, default_category, categories):
    rows, images, warnings = package
    original = {}
    original_counts = Counter((d.source_record_id, d.item_no) for _, d, _ in rows if d)
    for line, d, _ in rows:
        if d and line in changes:
            edit = changes[line]
            rid, num = clean_text(edit.record), clean_text(edit.item)
            if not rid or not num or any(ord(c) < 32 for c in rid + num):
                raise HTTPException(400, f"第 {line} 行编号无效")
            original[line] = (d.source_record_id, d.item_no)
            d.source_record_id, d.item_no = rid, num
            d.raw_snapshot.update(RecordID=rid, ItemNo=num)
    if original.keys() != changes.keys():
        raise HTTPException(400, "修正行与当前文件不一致，请重新选择文件")
    ids = Counter(d.source_record_id for _, d, _ in rows if d)
    numbers = Counter(d.item_no for _, d, _ in rows if d)
    by_id, by_no, products, overrides, photos = _existing(db, list(ids), list(numbers), lock)
    deleted = deleted_source_record_ids(db, list(ids))
    if categories.keys() - {line for line, _, _ in rows}:
        raise HTTPException(400, "品类选择与当前文件不一致")
    reports = []
    actions = []
    revisions = []
    missing = matched = 0
    for line, d, error in rows:
        result = {
            "line": line,
            "status": "failed",
            "message": error,
            "item": "",
            "record": "",
            "name": "",
            "images": 0,
        }
        reports.append(result)
        if not d:
            continue
        rid, num = d.source_record_id, d.item_no
        old_key = original.get(line, (rid, num))
        pics = images.get(old_key, [])
        if old_key != (rid, num):
            result.update(originalRecord=old_key[0], originalItem=old_key[1])
        matched += len(pics)
        missing += not pics
        result.update(item=num, record=rid, name=d.english_name, category="", images=len(pics))
        source, number = by_id.get(rid), by_no.get(num)
        if original_counts[old_key] > 1 and pics:
            result["message"] = "原表有完全相同的编号和货号，图片无法区分，请修正原表和映射"
        elif ids[rid] > 1 or numbers[num] > 1:
            result["message"] = "包内 RecordID 或货号重复，请核对所有重复行"
        elif number and number.owner_id != db.info["actor_id"]:
            result["message"] = f"货号已存在，归属{number.name or '待核实负责人'}，请换个货号"
        elif source and source.owner_id != db.info["actor_id"]:
            result["message"] = "RecordID 已占用，请核对 ERP 来源"
        elif source != number:
            result["message"] = "RecordID 和货号没有同时匹配同一产品"
        elif source and old_key != (rid, num):
            result["message"] = "修正后的编号已存在，禁止通过改号覆盖已有产品"
        elif rid.startswith(("manual-new-", "manual-copy-")) or num.startswith(
            PENDING_ITEM_NO_PREFIX
        ):
            result["message"] = "编号属于系统保留范围"
        elif rid in deleted:
            result.update(status="skipped", message="已删除的来源，不恢复")
        elif source and (source.id not in products or not products[source.id].is_active):
            result["message"] = "非有效的本人 ERP 产品，不能覆盖"
        else:
            product = products[source.id] if source else None
            previous = photos.get(source.id, []) if source else []
            override = overrides.get(source.id) if source else None
            current = (override.category or "").strip() if override else ""
            category = (
                _category(categories[line]) if line in categories else current or default_category
            )
            try:
                values = _merged(d, product)
            except ValueError as exc:
                result["message"] = str(exc)
                continue
            effective = _effective_product_business_defaults_input(Product(**values), override)
            fields = effective.model_dump(
                mode="json",
                include={
                    "display_name",
                    "chinese_name",
                    "english_specification",
                    "chinese_specification",
                    "material",
                    "purchase_unit",
                    "english_unit",
                    "chinese_packing",
                    "english_packing",
                    "outer_capacity",
                    "outer_length",
                    "outer_width",
                    "outer_height",
                    "outer_volume",
                    "outer_gross_weight",
                    "outer_net_weight",
                },
            )
            result.update(
                category=category,
                originalCategory=current,
                fields=fields,
                name=effective.display_name,
                thumbnail=pics[0][0].thumbnail if pics else None,
            )
            snapshot = (product.raw_snapshot or {}) if product else {}
            paths = [p.storage_path for p in previous]
            protected = bool(
                source
                and (
                    snapshot.get("_kaiyue_manual_image")
                    or any(
                        not path.startswith(
                            (
                                "PRODUCTS/MU-KaiYue_Photos/",
                                "generated/product-attachment-assets/kaiyue/",
                            )
                        )
                        for path in paths
                    )
                    or snapshot.get("_kaiyue_paths", paths) != paths
                )
            )
            if pics and protected:
                result["message"] = "保留人工维护图片"
            if source:
                revisions.append([source.id, source.revision, paths, protected])
            signatures = [info.digest for info, _ in pics]
            change = bool(
                pics
                and not protected
                and (snapshot.get("_kaiyue_images") != signatures or not paths)
            )
            if (
                product
                and not change
                and current == category
                and all(getattr(product, k) == v for k, v in values.items())
            ):
                result.update(status="skipped", message=result["message"] or "资料未变化")
            else:
                result["status"] = "updated" if product else "added"
                actions.append((result, d, product, previous, pics if change else [], values))
    counts = Counter(r["status"] for r in reports)
    result = dict(
        owner=db.info["staff"].displayName,
        total=len(rows),
        matched=matched,
        missing=missing,
        warnings=warnings,
        rows=reports,
        **{s: counts[s] for s in ("added", "updated", "skipped", "failed")},
    )
    return result, actions, revisions


def _publish(db, service, z, product, pics, cleanup):
    paths = []
    for index, (info, mime) in enumerate(pics, 1):
        photo_id = str(uuid4())
        name = photo_id + PurePosixPath(info.filename).suffix.lower()
        path = f"generated/product-attachment-assets/kaiyue/{product.id}/{name}"
        db.info["kaiyue_photo"] = (product.id, photo_id)
        request = PublishRequest(
            storage_object_id=photo_id,
            logical_path=path,
            file_name=name,
            content_type=mime,
            operation_scope="kaiyue:" + product.id,
            idempotency_key=photo_id,
            actor_account_id=db.info["actor_id"],
            owner=FileOwner(
                object_type="product", object_id=product.id, role="product_image", link_key=photo_id
            ),
        )
        with z.open(info.filename) as stream, service.prepare_stream(request, stream) as prepared:
            pending = service.prepare_pending_version(db, request=request, prepared=prepared)
            db.info["kaiyue_version"] = pending.version_id
            receipt = service.publish_pending(pending, prepared=prepared, prefer_local=True)
            cleanup.append((service.adapters[receipt.first_replica], receipt.receipt.key))
            service.finalize_generated_version(
                db, pending=pending, receipt=receipt, business_writer=lambda _: None
            )
        db.info.pop("kaiyue_version")
        db.info.pop("kaiyue_photo")
        db.add(
            ProductPhoto(
                id=photo_id,
                product_id=product.id,
                item_no=product.item_no,
                source_record_id=product.source_record_id,
                file_name=name,
                storage_path=path,
                sort_order=index,
            )
        )
        paths.append(path)
    return paths


def _save(db, service, z, result, actions, token, cleanup):
    actor = db.info["actor_id"]
    now = datetime.now(UTC)
    run_id = str(uuid4())
    db.info["kaiyue_run"] = run_id
    review = build_manual_review_evidence(
        ManualReviewEvidenceSubmitRequest(
            gate_id="customer-visible-documents",
            object_type="product_import_run",
            object_id=run_id,
            preview_reference={"digest": token, "total": result["total"]},
            review_checkpoints=[{"id": k, "confirmed": True} for k in PRODUCT_IMPORT_CHECKPOINTS],
            confirmed=True,
            confirmed_by_account_id=actor,
            confirmed_at=now.isoformat(),
            now=now.isoformat(),
        )
    )
    db.add(ManualReviewEvidenceRecord(**review.evidence.model_dump()))
    persist_audit_event(db, review.audit_event, record_id=review.audit_record_id)
    db.add(
        ProductImportRun(
            id=run_id,
            source_name="kaiyue-personal",
            status=ProductImportStatus.COMPLETED,
            total_rows=result["total"],
            added_count=result["added"],
            updated_count=result["updated"],
            skipped_count=result["skipped"],
            failed_count=0,
            started_at=now,
            completed_at=now,
        )
    )
    db.flush()
    require_product_import_evidence(db, evidence_id=review.evidence_id, import_run_id=run_id)
    for row, d, product, previous, pics, values in actions:
        if product is None:
            product = Product(id=str(uuid4()), **values)
            db.add(product)
        else:
            for key, value in values.items():
                setattr(product, key, value)
        db.flush()
        if row["category"] != row["originalCategory"]:
            _get_or_create_override(db, product.id).category = row["category"] or None
        if pics:
            paths = _publish(db, service, z, product, pics, cleanup)
            for photo in previous:
                db.delete(photo)
            product.raw_snapshot = {
                **product.raw_snapshot,
                "_kaiyue_paths": paths,
                "_kaiyue_images": [i.digest for i, _ in pics],
            }
        record = _import_record(run_id, d, product.id, row["status"], f"CSV {row['line']}")
        record.raw_snapshot = {
            **record.raw_snapshot,
            "_category": row["category"],
            "_previous_category": row["originalCategory"],
        }
        if "originalRecord" in row:
            record.raw_snapshot = {
                **record.raw_snapshot,
                "_original_keys": [row["originalRecord"], row["originalItem"]],
            }
        db.add(record)
    for row in result["rows"]:
        if row["status"] == "skipped":
            db.add(
                ProductImportRecord(
                    id=str(uuid4()),
                    import_run_id=run_id,
                    status="skipped",
                    source_record_id=row["record"],
                    message=row["message"],
                    raw_snapshot={"line": row["line"], "ItemNo": row["item"]},
                )
            )
    db.flush()
    result["runId"] = run_id


def process(
    file,
    factory,
    secret,
    service=None,
    token=None,
    corrections="{}",
    default_category="",
    categories="{}",
):
    if not _SLOT.acquire(blocking=False):
        raise HTTPException(429, "正在处理另一份导入，请稍后重试")
    try:
        return _process(
            file, factory, secret, service, token, corrections, default_category, categories
        )
    except (BadZipFile, UnicodeError, csv.Error, NotImplementedError, zlib.error, EOFError):
        raise HTTPException(400, "ZIP 或 CSV 无法读取，请使用 UTF-8 带表头的原始导出包") from None
    except IntegrityError:
        raise HTTPException(409, "产品库已变化，请重新预览") from None
    except ReplicaUnavailableError:
        raise HTTPException(503, "图片存储暂不可用，本批未导入") from None
    finally:
        _SLOT.release()


def _process(file, factory, secret, service, token, corrections, default_category, categories):
    if not file.size or file.size > MAX_UPLOAD:
        raise HTTPException(413, "请上传不超过 96 MiB 的非空 ZIP")
    digest = hashlib.file_digest(file.file, "sha256").hexdigest()
    with ZipFile(file.file, metadata_encoding="gb18030") as z, factory() as db:
        staff = db.info.get("staff")
        if (
            not staff
            or not staff.visible("product", staff.userId)
            or not staff.allows("product", "write")
        ):
            raise HTTPException(403, "需要本人产品读写权限")
        try:
            with measure_zip_stage("parse"):
                package = parse(z)
        except UnicodeError:
            raise
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        try:
            categories = TypeAdapter(dict[int, str]).validate_json(categories)
            changes = TypeAdapter(dict[int, Correction]).validate_json(corrections)
        except ValidationError:
            raise HTTPException(400, "请填写正确的 RecordID 和货号（最多 64 个字符）") from None
        with measure_zip_stage("plan"):
            result, actions, revisions = _plan(
                db, package, token is not None, changes, _category(default_category), categories
            )
        issued = str(int(time.time())) if token is None else token.partition(".")[0]
        raw = json.dumps(
            ["kaiyue-v1", issued, db.info["actor_id"], digest, result, revisions], sort_keys=True
        ).encode()
        signed = issued + "." + hmac.new(secret.encode() or _LOCAL_KEY, raw, "sha256").hexdigest()
        if token is None:
            return {**result, "preview": signed}
        if (
            not token.isascii()
            or not hmac.compare_digest(token, signed)
            or not 0 <= time.time() - int(issued) < 900
        ):
            raise HTTPException(409, "预览已过期或资料已变化，请重新预览")
        if result["failed"] or not actions:
            raise HTTPException(409, "请先修正所有错误，或检查是否有变化")
        cleanup = []
        try:
            with measure_zip_stage("save"):
                _save(db, service, z, result, actions, token, cleanup)
                db.commit()
        except Exception:
            db.rollback()
            if "runId" in result:
                # A lost commit acknowledgement must never delete committed replicas.
                with factory() as check:
                    runs = ProductImportRun.__table__
                    if check.connection().scalar(
                        select(runs.c.id).where(runs.c.id == result["runId"])
                    ):
                        return result
            for adapter, key in cleanup:
                try:
                    adapter.delete(key=key)
                except (ReplicaError, OSError):
                    logging.getLogger(__name__).error("KaiYue import replica cleanup failed")
            raise
        return result
