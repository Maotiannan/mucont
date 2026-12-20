"""Deterministic 0068 preview. No document bodies, paths or identities are printed."""

from collections import Counter
from datetime import datetime, UTC
from sqlalchemy import select, func, and_, or_
from sqlalchemy.orm import Session

from ...core.ids import new_compact_id
from ..accounts.models import Account, InternalRole, BusinessOwnership
from ..file_storage.models import StorageObjectLinkRecord as Link, StorageSyncJobRecord as Job
from ..invoice_sync.snapshot import digest
from ..platform.models import AuditLogRecord
from .standard_images import confirmed, image_paths, kind
from .standards import Standard
from .models import ProductAttachmentDefault as Personal


def plan(db):
    from sqlalchemy import MetaData, Table
    from types import SimpleNamespace

    conn = db.connection()
    raw = MetaData()
    accounts = set(
        db.scalars(
            select(AuditLogRecord.object_id).where(
                AuditLogRecord.action == "staff.ownership.migrated"
            )
        )
    )
    primary = db.get(Account, next(iter(accounts))) if len(accounts) == 1 else None
    root = db.get(Account, primary.parent_id) if primary and primary.parent_id else None
    if accounts and not (
        primary
        and primary.internal_role == InternalRole.BRANCH_ADMIN
        and primary.is_active
        and primary.hierarchy_level == 2
        and primary.muledger_user_id
        and root
        and root.is_active
        and root.internal_role == InternalRole.ROOT_ADMIN
        and root.hierarchy_level == 1
    ):
        raise ValueError("0068 historical identity not verified")
    ids = set(db.scalars(select(Account.id).where(Account.muledger_user_id.is_not(None))))
    owners = dict(
        db.execute(
            select(BusinessOwnership.object_id, BusinessOwnership.owner_id).where(
                BusinessOwnership.kind == Personal.__tablename__
            )
        ).all()
    )
    rows, seen = [], set()
    counts = Counter()
    for model in (Standard, Personal):
        table = Table(model.__tablename__, raw, autoload_with=conn)
        for rec in conn.execute(select(table).order_by(table.c.id)).mappings():
            row = SimpleNamespace(**rec)
            category = model == Standard
            owner = (primary.id if category else owners.get(row.id)) if primary else ""
            if primary and owner not in ids:
                raise ValueError("0068 unverified product owner")
            key = (
                (owner, row.category)
                if category
                else (owner, row.product_id, row.customer_key or "")
            )
            if key in seen:
                raise ValueError("0068 duplicate standards")
            seen.add(key)
            counts["categories" if category else "personal"] += 1
            rows.append([model, row, owner, {}])
    if rows and not primary and db.scalar(select(func.count()).select_from(BusinessOwnership)):
        raise ValueError("0068 missing historical identity")
    counts["color_accounts"] = len(ids) if primary else 0
    pairs = confirmed(db, list({p for _, r, _, _ in rows for _, p in image_paths(r)}))
    for model, row, _, bindings in rows:
        for role, path in image_paths(row):
            pair = pairs.get(path)
            column = "packing_image_paths" if role == "packing_image" else "side_mark_image_path"
            if pair and db.scalar(
                select(Link.id).where(
                    or_(
                        and_(
                            Link.owner_type
                            == ("product_category" if model == Standard else "product"),
                            Link.owner_id
                            == (row.category if model == Standard else row.product_id),
                            Link.role == role,
                        ),
                        and_(
                            Link.owner_type == model.__tablename__,
                            Link.owner_id == row.id,
                            Link.role == column,
                            Link.link_kind == "snapshot",
                        ),
                    ),
                    Link.storage_object_id == pair[0],
                    Link.version_id == pair[1],
                    Link.deleted_at.is_(None),
                )
            ):
                bindings.setdefault(role, {})[path] = list(pair)
                counts["verified_images"] += 1
            else:
                counts["unverified_images"] += 1
    jobs = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.version_id.in_([v for _, v in pairs.values()]),
            Job.action.in_(("delete_replica", "delete_r2_final")),
            Job.state.in_(("pending", "retry", "leased")),
        )
    )
    if jobs:
        raise ValueError("0068 image deletion in progress")
    facts = [
        [
            m.__tablename__,
            u,
            {
                key: value
                for key, value in vars(r).items()
                if key not in {"owner_account_id", "image_bindings", "audience"}
            },
            b,
        ]
        for m, r, u, b in rows
    ]
    from ..orders.personal_colors import baseline

    identity = (
        [primary.id, primary.muledger_user_id, root.id, root.muledger_user_id] if primary else []
    )
    return (
        dict(
            counts=dict(counts),
            previewHash=digest([identity, sorted(ids), baseline(db).model_dump(), facts]),
        ),
        rows,
        primary,
    )


def apply(conn, expected):
    from ..file_storage.schemas import FileOwner
    from ..file_storage.repository import link_version
    from ..orders.personal_colors import seed_users

    with Session(bind=conn, join_transaction_mode="rollback_only") as db:
        info, rows, primary = plan(db)
        if primary and (info["previewHash"] != expected or info["counts"].get("unverified_images")):
            raise ValueError("0068 requires exact preview and verified image links")
        now = datetime.now(UTC).isoformat()
        for model, old, owner, bindings in rows:
            row = db.get(model, old.id)
            row.owner_account_id = owner
            row.image_bindings = bindings
            if model == Standard:
                row.audience = {"mode": "ALL", "started": now}
            for role, images in bindings.items():
                for _, version in images.values():
                    link_version(
                        db,
                        version_id=version,
                        owner=FileOwner(
                            object_type=kind(row), object_id=row.id, role=role, link_key=version
                        ),
                    )
        if primary:
            seed_users(db, primary.parent_id)
            db.add(
                AuditLogRecord(
                    id=new_compact_id("standards"),
                    actor_account_id=primary.parent_id,
                    action="standards.migration.0068",
                    object_type="account",
                    object_id=primary.id,
                    event_metadata=info,
                    correlation_id=info["previewHash"],
                    created_at=now,
                )
            )
        db.flush()
