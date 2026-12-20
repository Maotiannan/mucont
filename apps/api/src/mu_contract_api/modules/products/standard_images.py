"""Pin attachment uploads to a standard ID and immutable version, never to a category name."""

from fastapi import HTTPException
from sqlalchemy import select

from ..file_storage.models import (
    StorageFileVersionRecord as Version,
    StorageObjectLinkRecord as Link,
)
from ..file_storage.repository import link_version
from ..file_storage.schemas import FileOwner
from ..platform.models import StorageObjectRecord as Object
from .models import ProductAttachmentDefault as Personal
from .standards import Standard, actor, current


def image_paths(row):
    paths = [("packing_image", p) for p in row.packing_image_paths or [] if p]
    if row.side_mark_image_path:
        paths.append(("side_mark_image", row.side_mark_image_path))
    return paths


def kind(row):
    return "category_standard" if isinstance(row, Standard) else "personal_standard"


def confirmed(db, paths):
    if not paths:
        return {}
    return {
        path: (obj, ver)
        for path, obj, ver in db.execute(
            select(Object.storage_path, Object.id, Version.id)
            .join_from(
                Object,
                Version,
                (Version.storage_object_id == Object.id) & (Version.id == Object.active_version_id),
            )
            .where(
                Object.storage_path.in_(paths),
                Object.deleted_at.is_(None),
                Version.status == "confirmed",
                Version.content_type.like("image/%"),
            )
        )
    }


def linked(db, row, role, path, pair):
    return bool(
        pair
        and (row.image_bindings or {}).get(role, {}).get(path) == list(pair)
        and db.scalar(
            select(Link.id).where(
                Link.owner_type == kind(row),
                Link.owner_id == row.id,
                Link.role == role,
                Link.storage_object_id == pair[0],
                Link.version_id == pair[1],
                Link.deleted_at.is_(None),
            )
        )
    )


def bind(db, row, refs=(), sources=()):
    if not db.info.get("staff"):
        return
    pairs = confirmed(db, [p for _, p in image_paths(row)])
    from ..file_storage.models import StorageUploadSessionRecord as Upload

    roles = (
        dict(
            db.execute(
                select(Upload.version_id, Upload.owner_role).where(
                    Upload.version_id.in_([r.version_id for r in refs])
                )
            ).all()
        )
        if refs
        else {}
    )
    uploads = {
        (roles.get(r.version_id), r.logical_path): (r.storage_object_id, r.version_id) for r in refs
    }
    bindings = {}
    for role, path in dict.fromkeys(image_paths(row)):
        pair = pairs.get(path)
        if not pair or not (
            uploads.get((role, path)) == pair
            or any(linked(db, src, role, path, pair) for src in (row, *sources) if src is not None)
        ):
            raise HTTPException(409, "包装或侧唛图片版本失效，请重新提取标准或上传图片")
        db.info.setdefault("standard_links", set()).add((kind(row), row.id, role, pair[1]))
        link_version(
            db,
            version_id=pair[1],
            owner=FileOwner(object_type=kind(row), object_id=row.id, role=role, link_key=pair[1]),
        )
        bindings.setdefault(role, {})[path] = list(pair)
    for prior in db.scalars(
        select(Link).where(
            Link.owner_type == kind(row),
            Link.owner_id == row.id,
            Link.deleted_at.is_(None),
            Link.link_kind == "current",
        )
    ):
        if not any(pair[1] == prior.version_id for pair in bindings.get(prior.role, {}).values()):
            from datetime import datetime, UTC

            db.info.setdefault("standard_links", set()).add(
                (kind(row), row.id, prior.role, prior.version_id)
            )
            prior.updated_at = prior.deleted_at = datetime.now(UTC)
    row.image_bindings = bindings


def allowed_link(db, link, pair):
    model = Standard if link.owner_type == "category_standard" else Personal
    row = db.get(model, link.owner_id)
    if not row:
        return False
    if model is Standard:
        if current(db, row.category) != row:
            return False
    elif not actor(db) or row.owner_account_id != actor(db):
        return False
    for role, path in image_paths(row):
        if role == link.role and (row.image_bindings or {}).get(role, {}).get(path) == list(pair):
            return confirmed(db, [path]).get(path) == pair
    return False
