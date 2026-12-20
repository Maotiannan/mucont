"""One-time 0.1.372 photo repair. Call in a transaction under the deployment write lock."""

from datetime import UTC, datetime

from sqlalchemy import select, text

from ...core.ids import new_compact_id
from ..accounts.models import BusinessOwnership
from ..file_storage.models import StorageObjectLinkRecord as Link, StorageSyncJobRecord as Job
from ..file_storage.repository import link_version
from ..file_storage.schemas import FileOwner
from ..invoice_sync.snapshot import digest
from ..platform.models import AuditLogRecord
from .models import Product, ProductAttachmentDefault as Default, ProductPhoto
from .standard_images import confirmed

ACTION = "products.photo_backfill.0372"


def _plan(db):
    # Never reinterpret a deliberate removal after the one-time conversion.
    if db.scalar(select(AuditLogRecord.id).where(AuditLogRecord.action == ACTION)):
        return []
    rows = db.execute(
        select(Product, Default, BusinessOwnership.owner_id)
        .join(Default, Default.product_id == Product.id)
        .outerjoin(
            BusinessOwnership,
            (BusinessOwnership.kind == "products") & (BusinessOwnership.object_id == Product.id),
        )
        .where(~select(ProductPhoto.id).where(ProductPhoto.product_id == Product.id).exists())
        .order_by(Product.id, Default.id)
    )
    candidates = {}
    for product, old, owner in rows:
        paths = old.product_image_paths
        if not paths or old.customer_key is not None:
            continue
        if (
            not product.is_active
            or not owner
            or old.owner_account_id != owner
            or product.id in candidates
            or not isinstance(paths, list)
            or len(paths) != 1
            or not isinstance(paths[0], str)
            or not paths[0].startswith("PRODUCTS/")
            or ".." in paths[0].split("/")
            or (product.raw_snapshot or {}).get("_kaiyue_manual_image")
        ):
            raise ValueError("legacy photo requires manual review")
        candidates[product.id] = (product, old, owner, paths[0])
    pairs = confirmed(db, [row[-1] for row in candidates.values()])
    facts = []
    for product, old, owner, path in candidates.values():
        pair = pairs.get(path)
        if not pair or not db.scalar(
            select(Link.id).where(
                Link.storage_object_id == pair[0],
                Link.version_id == pair[1],
                Link.owner_type == Default.__tablename__,
                Link.owner_id == old.id,
                Link.role == "product_image_paths",
                Link.link_kind == "snapshot",
                Link.deleted_at.is_(None),
            )
        ):
            raise ValueError("missing verified legacy photo link")
        conflicts = db.scalar(
            select(ProductPhoto.id)
            .outerjoin(
                BusinessOwnership,
                (BusinessOwnership.kind == "products")
                & (BusinessOwnership.object_id == ProductPhoto.product_id),
            )
            .where(
                ProductPhoto.storage_path == path,
                BusinessOwnership.owner_id.is_distinct_from(owner),
            )
        )
        pending = db.scalar(
            select(Job.id).where(
                Job.version_id == pair[1],
                Job.action.in_(("delete_replica", "delete_r2_final")),
                Job.state.in_(("pending", "retry", "leased")),
            )
        )
        if conflicts or pending:
            raise ValueError("photo owner mismatch or pending deletion")
        facts.append(
            (product.id, product.source_record_id, product.item_no, owner, old.id, path, *pair)
        )
    return facts


def backfill(db, *, expected=None):
    """Default to preview. Apply only the exact reviewed plan, or leave everything alone."""
    if expected is not None and db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(
            text(
                "LOCK TABLE products, product_photos, product_attachment_defaults, business_ownership, "
                "storage_objects, storage_file_versions, storage_object_links, storage_sync_jobs "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
        )
    facts = _plan(db)
    report = dict(
        products=len(facts), images=len({r[-1] for r in facts}), previewHash=digest(facts)
    )
    if expected is None:
        return report
    if not facts and db.scalar(
        select(AuditLogRecord.id).where(
            AuditLogRecord.action == ACTION,
            AuditLogRecord.object_id == expected,
        )
    ):
        return report
    if expected != report["previewHash"]:
        raise ValueError("legacy photo preview changed")
    if not facts:
        return report
    for pid, record, item, _, _, path, _, version in facts:
        photo = ProductPhoto(
            id=new_compact_id("product-photo"),
            product_id=pid,
            source_record_id=record,
            item_no=item,
            file_name=path.rsplit("/", 1)[-1],
            storage_path=path,
            sort_order=1,
        )
        db.add(photo)
        link_version(
            db,
            version_id=version,
            owner=FileOwner(
                object_type="product",
                object_id=pid,
                role="photo",
                link_key=photo.id,
            ),
        )
    db.add(
        AuditLogRecord(
            id=new_compact_id("photo-repair"),
            action=ACTION,
            object_type="product_photos",
            object_id=expected,
            correlation_id=expected,
            event_metadata=report,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    db.flush()
    return report
