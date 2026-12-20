"""Verify version links against visible document roots before any bytes or redirects."""

from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import literal, select

from ..factories.models import FactoryProfileAttachmentRecord as FactoryAttachment
from ..file_storage.models import StorageObjectLinkRecord as Link
from ..orders.models import ContractAttachmentFileRecord as Attachment
from ..products.models import ProductPhoto
from .scope import readable_ids


def permitted_pi_files(session, record):
    """A changed buyer cannot convey a previous buyer's generated files."""
    files = record.generated_files or []
    if not files or session is None or not (flow := session.info.get("customer_workflow")):
        return files
    direct = readable_ids("business_pi_records", session.info["staff"]).subquery()
    if session.scalar(select(direct.c.object_id).where(direct.c.object_id == record.id)):
        return files

    from ..real_flow.models import BusinessPiGenerationVersion

    versions = BusinessPiGenerationVersion.__table__.c
    evidence = session.connection().scalars(
        select(versions.generated_files).where(
            versions.pi_id == record.id,
            versions.id.in_(flow.documents["business_pi_generation_versions"]),
        )
    )
    authorized = {
        (item["storage_object_id"], item["version_id"])
        for group in evidence for item in group or []
        if item.get("storage_object_id") and item.get("version_id")
    }
    return [f for f in files if (f.get("storage_object_id"), f.get("version_id")) in authorized]


def check_file(session, staff, object_id, version_id):
    from functools import partial
    permitted_ids = partial(readable_ids, flow=session.info.get("customer_workflow"))
    links = session.scalars(
        select(Link).where(
            Link.storage_object_id == object_id,
            Link.version_id == version_id,
            Link.deleted_at.is_(None),
        )
    ).all()
    for link in links:
        key = link.owner_id
        if link.owner_type == "contract_graphic_asset" and link.role == "original":
            from ..file_storage.models import StorageFileVersionRecord
            from ..platform.models import StorageObjectRecord
            from ..products.models import ContractGraphicAsset, ContractGraphicAssetVersion

            if session.scalar(
                select(ContractGraphicAsset.id)
                .join(
                    ContractGraphicAssetVersion,
                    ContractGraphicAssetVersion.id == ContractGraphicAsset.active_version_id,
                )
                .join(
                    StorageObjectRecord,
                    StorageObjectRecord.storage_path
                    == ContractGraphicAssetVersion.original_storage_path,
                )
                .join(
                    StorageFileVersionRecord,
                    StorageFileVersionRecord.storage_object_id == StorageObjectRecord.id,
                )
                .where(
                    ContractGraphicAsset.id == key,
                    ContractGraphicAsset.is_active.is_(True),
                    ContractGraphicAsset.id.in_(permitted_ids("contract_graphic_assets", staff)),
                    ContractGraphicAssetVersion.asset_id == key,
                    StorageObjectRecord.id == object_id,
                    StorageFileVersionRecord.id == version_id,
                    StorageFileVersionRecord.sha256 == ContractGraphicAssetVersion.file_hash,
                )
            ):
                return
            continue
        if link.owner_type in {"category_standard", "personal_standard"}:
            from ..products.standard_images import allowed_link
            if allowed_link(session, link, (object_id, version_id)):
                return
            continue
        # A legacy name or product number cannot grant access to a private standard.
        if link.owner_type in {"product", "product_category"} and link.role in {"packing_image", "side_mark_image"}:
            continue
        if link.owner_type == "shipment_line" and link.role == "image":
            from ..shipments.models import ShipmentAllocationRecord

            line = session.scalar(
                select(ShipmentAllocationRecord).where(
                    ShipmentAllocationRecord.id == key,
                    ShipmentAllocationRecord.id.in_(permitted_ids("shipment_allocations", staff)),
                )
            )
            images = (
                ((line.source_snapshot or {}).get("shipment_images") or {}).get("images", [])
                if line
                else []
            )
            if any(
                ref.get("storage_object_id") == object_id and ref.get("version_id") == version_id
                for ref in images
            ):
                return
            continue
        if link.owner_type == "business_pi" and session.info.get("customer_workflow"):
            from ..real_flow.models import BusinessPiRecord

            pi = session.get(BusinessPiRecord, key)
            if pi and any(
                f.get("storage_object_id") == object_id and f.get("version_id") == version_id
                for f in permitted_pi_files(session, pi)
            ):
                return
            continue
        if link.owner_type == "pi_line" and link.role == "image":
            from ..platform.models import StorageObjectRecord
            from ..real_flow.models import BusinessPiRecord

            pi_id, _, line_id = key.rpartition(":")
            pi = session.scalar(
                select(BusinessPiRecord).where(
                    BusinessPiRecord.id == pi_id,
                    BusinessPiRecord.id.in_(permitted_ids("business_pi_records", staff)),
                )
            )
            asset = session.get(StorageObjectRecord, object_id)
            if (
                pi
                and asset
                and any(
                    line.get("line_id") == line_id
                    and asset.storage_path in (line.get("image_paths") or [])
                    for line in (pi.pi_payload or {}).get("lines", [])
                )
            ):
                return
            continue
        if link.owner_type == "factory_attachment" and link.role == "source":
            from ..factories.access import readable_factories
            if staff.allows("factory") and session.scalar(
                select(FactoryAttachment.id).where(
                    FactoryAttachment.id == key,
                    FactoryAttachment.factory_profile_id.in_(readable_factories(staff)),
                    FactoryAttachment.storage_object_id == object_id,
                    FactoryAttachment.deleted_at.is_(None),
                )
            ):
                return
            continue
        if link.owner_type == "contract_attachment":
            query = select(Attachment.purchase_order_id, Attachment.document_number).where(
                Attachment.id.in_(permitted_ids("contract_attachment_files", staff))
            )
            from .attachment_access import IMAGE_ROLES

            if link.role in IMAGE_ROLES:
                permitted = permitted_ids("purchase_orders", staff).subquery()
                if session.scalar(
                    select(permitted.c.object_id).where(permitted.c.object_id == key)
                ):
                    return
                continue
            if link.role == "pdf":
                query = query.where(
                    Attachment.storage_object_id == object_id, Attachment.version_id == version_id
                )
            elif link.role == "docx":
                query = query.where(
                    Attachment.docx_storage_object_id == object_id,
                    Attachment.docx_version_id == version_id,
                )
            else:
                continue
            if any(
                sha256(f"{po}\0{doc}".encode()).hexdigest() == key
                for po, doc in session.execute(query)
            ):
                return
        kind = {
            "inbound_order_batch": "inbound_order_generation_batches",
            "business_pi": "business_pi_records",
            "product": "products",
            # Staff archives must be rebuilt from the current visible batch members.
            "invoice_batch": "invoice_batches",
            "invoice_batch_customer": "invoice_batches",
            "invoice_set": "invoice_sets",
        }.get(link.owner_type)
        if not kind:
            continue
        if link.owner_type == "invoice_batch_customer":
            key, sep, customer = key.partition(":")
            if not sep or not customer:
                continue
            # A link may outlive the buyer in the current invoice lines.
            direct = readable_ids("invoice_batches", staff).subquery()
            if not session.scalar(select(direct.c.object_id).where(direct.c.object_id == key)):
                flow = session.info.get("customer_workflow")
                if not flow or not session.connection().scalar(
                    select(literal(customer).in_(flow.documents["customers"]))
                ):
                    continue
        if (
            kind == "invoice_batches"
            and link.role in {"general_pi_xlsx", "general_inv_xlsx"}
            and not (staff.allows("finance") and staff.allows("customer"))
        ):
            continue
        if kind == "invoice_batches" and "lading" in link.role and not staff.allows("billOfLading"):
            continue
        allowed = permitted_ids(kind, staff).subquery()
        if session.scalar(select(allowed.c.object_id).where(allowed.c.object_id == key)):
            return
    raise HTTPException(403, "无权访问该文件")


def check_product_path(session, staff, path):
    if not session.scalar(
        select(ProductPhoto.id).where(
            ProductPhoto.storage_path == path,
            ProductPhoto.product_id.in_(readable_ids("products", staff)),
        )
    ):
        raise HTTPException(403, "无权访问该图片")


RECOVERY_RESOURCES = {
    "business_pi": "pi",
    "pi_line": "pi",
    "contract_attachment": "contract",
    "contract_attachment_batch": "contract",
    "contract_graphic_asset": "contract",
    "product": "product",
    "product_photo": "product",
    "factory_attachment": "factory",
    "shipment_line": "shipment",
    "inbound_order_batch": "worklist",
    "invoice_batch": "invoice",
    "invoice_batch_customer": "packing",
    "invoice_set": "invoice",
}


def recoverable_types(staff):
    # Deleted parents are not reliable evidence of a current branch. The global
    # storage console is limited to root and still checks each resource feature.
    if staff.level != 1:
        return []
    return [
        owner
        for owner, resource in RECOVERY_RESOURCES.items()
        if staff.allows(resource)
        and staff.allows(resource, "write")
        and (
            not owner.startswith("invoice")
            or (
                staff.allows("invoice")
                and staff.allows("invoice", "write")
                and staff.allows("finance")
                and staff.allows("customer")
                and staff.allows("billOfLading")
                and staff.allows("packing")
            )
        )
    ]
