"""Product-owned immutable image versions inside an authorized purchase context."""

from sqlalchemy import select
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.purchases import get_factory
from mu_contract_api.modules.collaboration.schemas import ContractModel, Page
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord as Version,
    StorageObjectLinkRecord as Link,
)
from mu_contract_api.modules.platform.models import StorageObjectRecord as Object
from mu_contract_api.modules.orders.models import (
    PurchaseOrderLineRecord as Line,
    PurchaseOrderRecord as Order,
)
from mu_contract_api.modules.products.models import ProductPhoto, Product


class StyleImageView(ContractModel):
    style_image_id: str
    product_id: str
    version_id: str
    content_hash: str
    content_type: str
    byte_size: int
    display_name: str


def authorized_query(session, principal, factory_id, line_id, product_id):
    get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    row = session.execute(
        select(Line, Order)
        .join(Order, Order.id == Line.purchase_order_id)
        .join(Product, Product.id == Line.product_id)
        .where(
            Line.id == line_id,
            Line.factory_profile_id == factory_id,
            Line.product_id == product_id,
            Product.is_active.is_(True),
        )
    ).first()
    if row is None:
        fail(404, "not_found", "产品不属于当前获授权采购行")
    paths = set(
        session.scalars(
            select(ProductPhoto.storage_path).where(ProductPhoto.product_id == product_id)
        ).all()
    )
    # Neither the global graphic library nor unrelated customer customizations
    # are candidates. Legacy paths without a durable owner/version stay closed.
    return (
        select(Object, Version)
        .join(Version, Version.storage_object_id == Object.id)
        .join(Link, Link.version_id == Version.id)
        .where(
            Object.storage_path.in_(paths),
            Link.owner_type == "product",
            Link.owner_id == product_id,
            Link.role == "product_image",
            Link.deleted_at.is_(None),
            Version.status == "confirmed",
            Version.content_type.in_(["image/png", "image/jpeg", "image/webp", "image/gif"]),
            Version.byte_size <= 15 * 1024 * 1024,
        )
        .distinct()
    )


def list_images(session, principal, factory_id, line_id, product_id, after, limit):
    query = authorized_query(session, principal, factory_id, line_id, product_id).where(
        Object.active_version_id == Version.id
    )
    if after:
        query = query.where(Object.id > after)
    rows = session.execute(query.order_by(Object.id).limit(limit + 1)).all()
    return Page[StyleImageView](
        items=[
            StyleImageView(
                style_image_id=obj.id,
                product_id=product_id,
                version_id=version.id,
                content_hash="sha256:" + version.sha256,
                content_type=version.content_type,
                byte_size=version.byte_size,
                display_name="产品图片 " + obj.id[-8:],
            )
            for obj, version in rows[:limit]
        ],
        has_more=len(rows) > limit,
        next_cursor=rows[limit - 1][0].id if len(rows) > limit else None,
    )


def image_bytes(
    session, service, principal, factory_id, line_id, product_id, style_image_id, version_id
):
    row = session.execute(
        authorized_query(session, principal, factory_id, line_id, product_id).where(
            Object.id == style_image_id, Version.id == version_id
        )
    ).first()
    if row is None:
        fail(404, "not_found", "图片版本不属于当前获授权产品")
    _, version = row
    with service.open_verified(session, version.id) as source:
        content = source.read(15 * 1024 * 1024 + 1)
    import hashlib

    if len(content) != version.byte_size or hashlib.sha256(content).hexdigest() != version.sha256:
        fail(503, "source_unavailable", "图片内容校验失败，未返回替代版本")
    return content, version.content_type, "sha256:" + version.sha256
