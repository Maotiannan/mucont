"""Validate all attachment sources before accepting a staff draft or issuing files."""

from fastapi import HTTPException
from sqlalchemy import select

from ..orders.models import ContractAttachmentBatchRecord, ContractAttachmentDraftRecord
from ..orders.models import PurchaseOrderLineRecord as Line
from ..orders.models import PurchaseOrderRecord as Order
from ..products.models import ProductPhoto
from .customer_workflow import may_handle, workflow_for
from .models import Account, BusinessOwnership

IMAGE_ROLES = {"product_image", "packing_image", "mark_image", "side_mark_image"}


def check_upload_target(db, kind, owner_type, owner_id, role):
    staff = db.info.get("staff")
    if not staff:
        return
    if kind == "factory_attachment" and owner_type == "factory" and role == "attachment":
        from ..factories.access import require_manager
        from ..factories.models import FactoryProfileRecord
        profile = db.get(FactoryProfileRecord, owner_id)
        if not profile or profile.status != "active":
            raise HTTPException(403,"无权上传工厂附件")
        require_manager(db, owner_id)
        return
    if (
        kind == "contract_attachment_image"
        and role in {"packing_image", "side_mark_image"}
        and owner_type == "product_category"
        and ((staff.visible("productCategory", None) and staff.allows("productCategory", "write"))
             or (staff.allows("contract") and staff.allows("contract", "write")))
        and owner_id.strip()
    ):
        return
    if owner_type == "product" and (kind, role) in {
        ("product_image", "product_image"),
        ("contract_attachment_image", "packing_image"),
        ("contract_attachment_image", "side_mark_image"),
    }:
        from ..products.models import Product

        parent = db.get(BusinessOwnership, ("products", owner_id))
        if (
            db.get(Product, owner_id)
            and parent
            and staff.allows("product", "write")
            and staff.manages(db.get(Account, parent.owner_id).muledger_user_id)
        ):
            return
        raise HTTPException(403, "无权修改产品图片")
    if kind == "contract_graphic" and owner_type == "contract_graphic_asset" and role == "original":
        if staff.allows("contract") and staff.allows("contract", "write") and owner_id.strip():
            # New assets use a reference name. The uploaded bytes stay private until
            # the save operation validates both the actor and the resulting asset.
            return
        raise HTTPException(403, "无权上传图形资产")
    if (
        kind == "packing_detail"
        and owner_type == "invoice_batch_customer"
        and role == "packing_detail"
    ):
        from ..shipments.models import InvoiceBatchRecord, InvoiceFileSlotRecord

        batch_id, _, customer = owner_id.partition(":")
        batch = db.get(InvoiceBatchRecord, batch_id)
        owner = db.get(BusinessOwnership, ("invoice_batches", batch_id))
        if (
            batch
            and customer
            and owner
            and batch.confirmed_version is not None
            and staff.allows("invoice", "write")
            and staff.allows("packing")
            and staff.allows("packing", "write")
            and may_handle(db, owner)
            and db.scalar(
                select(InvoiceFileSlotRecord.id).where(
                    InvoiceFileSlotRecord.invoice_batch_id == batch_id,
                    InvoiceFileSlotRecord.version_number == batch.confirmed_version,
                    InvoiceFileSlotRecord.customer_id == customer,
                    InvoiceFileSlotRecord.scope_key == customer,
                    InvoiceFileSlotRecord.output_kind == "pd_xlsx",
                )
            )
        ):
            return
        raise HTTPException(403, "无权替换该客户的装箱明细")
    if kind == "shipment_image" and owner_type == "shipment_line" and role == "image":
        from ..shipments.models import ShipmentAllocationRecord, ShipmentRecord
        from ..shipments.workflow_state import ShipmentOrderStatus

        line = db.get(ShipmentAllocationRecord, owner_id)
        shipment = db.get(ShipmentRecord, line.shipment_id) if line else None
        if (
            shipment
            and shipment.status == ShipmentOrderStatus.SHIPPING.value
            and staff.allows("shipment", "write")
        ):
            for target in (line, shipment):
                owner = db.get(BusinessOwnership, (target.__tablename__, target.id))
                if not owner or not may_handle(db, owner):
                    raise HTTPException(403, "无权修改该出货行图片")
            return
        raise HTTPException(403, "出货行不可修改")
    if (
        kind == "pi_image"
        and owner_type == "pi_line"
        and role == "image"
        and staff.allows("pi", "write")
    ):
        from ..real_flow.models import BusinessPiRecord

        pi_id, _, line_id = owner_id.rpartition(":")
        pi = db.get(BusinessPiRecord, pi_id)
        parent = db.get(BusinessOwnership, ("business_pi_records", pi_id))
        if (
            pi
            and parent
            and may_handle(db, parent)
            and any(line.get("line_id") == line_id for line in pi.pi_payload["lines"])
        ):
            return
    if (
        kind == "contract_attachment_image"
        and owner_type == "contract_attachment"
        and role in IMAGE_ROLES
        and staff.allows("contract", "write")
        and db.get(Order, owner_id)
    ):
        parent = db.get(BusinessOwnership, ("purchase_orders", owner_id))
        if may_handle(db, parent):
            return
    raise HTTPException(403, "无权上传该附页图片")


def checked_attachment(payload, factory):
    info = getattr(factory, "kw", {}).get("info", {})
    staff = info.get("staff")
    if not staff:
        return payload
    from ..orders.service import _draft_with_selected_side_marks

    draft = _draft_with_selected_side_marks(payload.draft.model_copy(deep=True))
    payload = payload.model_copy(update={"draft": draft})
    lines = [line for group in draft.groups for line in group.lines]
    with factory() as db:

        def managed(model, key):
            row = db.get(model, key)
            owner = db.get(BusinessOwnership, (model.__tablename__, key))
            if (
                not row
                or not owner
                or not may_handle(db, owner)
            ):
                raise HTTPException(403, "无权操作该附页来源")
            return row

        if getattr(payload, "draft_id", None):
            previous = managed(ContractAttachmentDraftRecord, payload.draft_id)
            if previous.purchase_order_id != draft.purchase_order_id:
                raise HTTPException(403, "草稿来源不一致")
        if getattr(payload, "batch_id", None):
            managed(ContractAttachmentBatchRecord, payload.batch_id)
        sources = {
            row.id: row
            for row in db.scalars(select(Line).where(Line.id.in_([line.line_id for line in lines])))
        }
        parents = {row.purchase_order_id for row in sources.values()}
        if draft.purchase_order_id not in parents or not set(
            draft.snapshot.get("purchase_order_ids") or []
        ).issubset(parents):
            raise HTTPException(403, "采购单来源不一致")
        orders = {}
        for key in parents:
            order = orders[key] = managed(Order, key)
            if key == draft.purchase_order_id and draft.customer_id != order.customer_id:
                raise HTTPException(403, "客户与来源不一致")
        photos = set(
            db.execute(
                select(ProductPhoto.product_id, ProductPhoto.storage_path).where(
                    ProductPhoto.product_id.in_([line.product_id for line in lines])
                )
            )
        )
        for line in [*lines, *draft.items]:
            source = sources.get(line.line_id)
            if (
                not source
                or source.product_id != line.product_id
                or (line.purchase_order_id and line.purchase_order_id != source.purchase_order_id)
            ):
                raise HTTPException(403, "采购明细来源不一致")
        from ..file_storage.models import StorageFileVersionRecord as Version
        from ..file_storage.models import StorageObjectLinkRecord as Link
        from ..file_storage.repository import FileLedgerError, validate_confirmed_upload_reference
        from ..file_storage.schemas import DurableFileReference

        # Candidates are choices, not rendered inputs. Keep them for editing,
        # but never materialize an unselected version or authorize by its path.
        from ..orders.service import (
            _contract_attachment_line_image_paths,
            _is_system_mark_image_path,
        )
        from ..platform.models import StorageObjectRecord as Object
        from ..products.models import Product

        locations = {}

        def locate(where, role, label, paths):
            for index, path in enumerate(paths, 1):
                if path and not (role == "mark_image" and _is_system_mark_image_path(path)):
                    locations.setdefault(path, {}).setdefault(
                        role, f"{where} · {label}第 {index} 张"
                    )

        for index, group in enumerate(draft.groups, 1):
            name = group.product_name or (group.lines[0].item_no if group.lines else "")
            where = f"第 {index} 组" + (f"（{name}）" if name else "")
            for pos, line in enumerate(group.lines, 1):
                row_label = f"{where}第 {pos} 行（{line.item_no}）"
                locate(row_label, "product_image", "产品图", line.image_paths)
                locate(row_label, "mark_image", "主唛图", [line.mark_image_path])
            locate(where, "packing_image", "包装图", group.packing_image_paths)
            locate(where, "side_mark_image", "侧唛图", [group.side_mark_image_path])
            locate(where, "mark_image", "主唛图", [*group.mark_image_paths, group.mark_image_path])
        locate("整单唛头区", "mark_image", "主唛图", [draft.mark_section.mark_image_path])
        chosen = set(locations)

        def invalid(path, reason, role=None):
            labels = locations[path]
            where = labels[role] if role else next(iter(labels.values()))
            return HTTPException(403, f"{where}{reason}，请在附页维护中重新选择该图后保存")

        refs = {}
        for ref in draft.durable_file_refs:
            if ref.logical_path not in chosen:
                continue
            if ref.logical_path in refs and refs[ref.logical_path] != ref:
                raise invalid(ref.logical_path, "对应多个版本")
            refs[ref.logical_path] = ref

        linked = {}
        if chosen:
            rows = db.execute(
                select(
                    Object.storage_path,
                    Link.owner_type,
                    Link.owner_id,
                    Link.role,
                    Link.storage_object_id,
                    Link.version_id,
                    Object.active_version_id,
                )
                .distinct()
                .join_from(Object, Link, Object.id == Link.storage_object_id)
                .join(
                    Version,
                    (Version.id == Link.version_id) & (Version.storage_object_id == Object.id),
                )
                .where(
                    Object.storage_path.in_(chosen),
                    Object.deleted_at.is_(None),
                    Link.deleted_at.is_(None),
                    Version.status == "confirmed",
                    Version.content_type.like("image/%"),
                )
            )
            for row in rows:
                linked.setdefault(row.storage_path, []).append(row)
        # Older attachment uploads sometimes lost the ref in the draft. Require
        # one unambiguous live version, the original order, role AND upload.
        for path in chosen - refs.keys():
            matches = [
                row
                for row in linked.get(path, ())
                if row.owner_type == "contract_attachment"
                and row.owner_id == draft.purchase_order_id
                and row.role in IMAGE_ROLES
            ]
            if len(matches) == 1 and matches[0].active_version_id == matches[0].version_id:
                row = matches[0]
                refs[path] = DurableFileReference(
                    storage_object_id=row.storage_object_id,
                    version_id=row.version_id,
                    logical_path=path,
                )
        draft.durable_file_refs = list(refs.values())
        authorized = set()
        for path, ref in refs.items():
            roles = {
                row.role
                for row in linked.get(path, ())
                if row.owner_type == "contract_attachment"
                and row.owner_id == draft.purchase_order_id
                and row.role in IMAGE_ROLES
                and (row.storage_object_id, row.version_id)
                == (ref.storage_object_id, ref.version_id)
            }
            try:
                validate_confirmed_upload_reference(
                    db,
                    reference=ref,
                    expected_owner_type="contract_attachment",
                    expected_owner_ids={draft.purchase_order_id},
                    allowed_upload_kinds={"contract_attachment_image"},
                    allowed_owner_roles=roles,
                )
            except FileLedgerError:
                raise invalid(path, "版本已失效或不属于本单") from None
            authorized.update((role, path) for role in roles)

        # Derive inherited paths from the exact purchase lines, never from the
        # draft category, customer key or a caller-supplied slash-reference map.
        from ..orders.service import (
            _attachment_defaults_by_line_id,
            _product_overrides_by_product_id,
            _shared_attachment_defaults_by_line_id,
        )

        draft.snapshot.pop("contract_graphic_asset_references", None)
        records = list(sources.values())
        inherited = {}
        pairs = {}
        if any(
            group.packing_image_paths
            or group.side_mark_image_path
            or group.side_mark_image_selected
            or group.side_mark_image_candidates
            for group in draft.groups
        ):
            defaults = _shared_attachment_defaults_by_line_id(
                db,
                lines=records,
                orders_by_id=orders,
                product_overrides=_product_overrides_by_product_id(
                    db, product_ids=list({r.product_id for r in records if r.product_id})
                ),
            )
            from ..products.standard_images import confirmed, linked as standard_linked, Standard, Personal
            pairs = confirmed(db, [path for resolved in defaults.values() for path in
                [*(resolved.packing_image_paths.value or []), resolved.side_mark_image_path.value] if path])
            for line_id, resolved in defaults.items():
                for role, field in (
                    ("packing_image", resolved.packing_image_paths),
                    ("side_mark_image", resolved.side_mark_image_path),
                ):
                    values = field.value if isinstance(field.value, list) else [field.value]
                    if not field.source_id:
                        continue
                    standard = db.get(Standard if field.source=="category" else Personal, field.source_id)
                    if standard is not None:
                        inherited.setdefault(line_id, set()).update(
                            (role,path) for path in values if path and standard_linked(db,standard,role,path,pairs.get(path))
                        )
        by_line = _attachment_defaults_by_line_id(db, lines=records, orders_by_id=orders)
        for line_id, row in by_line.items():
            if row.mark_image_path:
                inherited.setdefault(line_id, set()).add(("mark_image", row.mark_image_path))

        def require(role, paths, line_ids=()):
            for path in paths:
                key = (role, path)
                if not path or key in authorized:
                    continue
                if not any(key in inherited.get(line_id, ()) for line_id in line_ids):
                    raise invalid(path, "缺少有效版本或使用权限", role)
                if role in {"packing_image", "side_mark_image"}:
                    obj, version = pairs[path]
                    original_photos[path] = DurableFileReference(
                        storage_object_id=obj, version_id=version, logical_path=path,
                    )

        def custom_mark(path, line_ids):
            # System marks are re-rendered from the authorized current customer at issue time.
            if not path or _is_system_mark_image_path(path):
                return ""
            require("mark_image", [path], line_ids)
            return path

        original_photos = {}
        for line in lines:
            source = sources[line.line_id]
            owner = orders[source.purchase_order_id]
            default = by_line.get(line.line_id)
            original = set(_contract_attachment_line_image_paths(source, default))
            for path in line.image_paths:
                if path not in refs and (line.product_id, path) in photos:
                    continue
                if path not in refs and path in original:
                    # A changed master photograph must never substitute another
                    # file. The stored line alone is not proof of file access.
                    for row in linked.get(path, ()):
                        if row.version_id != row.active_version_id:
                            continue
                        if (
                            row.owner_type == "product"
                            and row.owner_id == source.product_id
                            and row.role == "product_image"
                            and db.get(Product, source.product_id)
                        ):
                            break
                        if (
                            row.owner_type == "pi_line"
                            and row.role == "image"
                            and source.source_pi_line_id
                            and row.owner_id == f"{owner.source_pi_id}:{source.source_pi_line_id}"
                            and staff.allows("pi")
                        ):
                            from ..real_flow.models import BusinessPiRecord

                            if db.get(BusinessPiRecord, owner.source_pi_id):
                                break
                    else:
                        require("product_image", [path])
                        continue
                    original_photos[path] = DurableFileReference(
                        storage_object_id=row.storage_object_id,
                        version_id=row.version_id,
                        logical_path=path,
                    )
                    continue
                require("product_image", [path])
            line.mark_image_path = custom_mark(line.mark_image_path, [line.line_id])
        for group in draft.groups:
            group_ids = [line.line_id for line in group.lines]
            require("packing_image", group.packing_image_paths, group_ids)
            require("side_mark_image", [group.side_mark_image_path], group_ids)
            group.mark_image_paths = [
                p for path in group.mark_image_paths if (p := custom_mark(path, group_ids))
            ]
            group.mark_image_path = custom_mark(group.mark_image_path, group_ids)
        draft.mark_section.mark_image_path = custom_mark(
            draft.mark_section.mark_image_path, sources
        )
        if draft.snapshot.get("graphic_assets"):
            raise HTTPException(403, "须先核实附页文件归属")
    # Render-only inputs belong to the original product, PI or standard. Never claim them
    # as uploads by the current employee or accept their versions from the client.
    info["attachment_original_photos"] = tuple(original_photos.values())
    info["attachment_image_versions"] = frozenset(ref.version_id for ref in draft.durable_file_refs)
    return payload.model_copy(update={"requested_by_account_id": info["actor_id"]})


def _check_frozen_marks(scoped, settings, handle, expected):
    """Invoices and pre-freeze PI jobs require the original formal local binding."""
    from ..customers.document_identity import DocumentCustomerRef

    refs = {
        (local_id, code): DocumentCustomerRef(local_id, manual=True, declared_code=code)
        for local_id, code, _ in expected
    }
    with scoped() as authorized:
        current = _queued_staff_marks(authorized, refs, settings, handle)
    for local_id, code, mark in expected:
        if current[local_id, code].mark != (mark or ""):
            raise HTTPException(409, "客户唛头在排队期间已变更，请重新生成")


def _queued_staff_marks(session, refs, settings, handle):
    from ..customers.master_marks import MasterMarkUnavailable, staff_marks
    from ..customers.staff_profiles import detail, match_order

    session.info["verify_customer"] = lambda code: detail(settings, handle, code)
    session.info["match_order_customer"] = lambda order: match_order(settings, handle, order)
    try:
        return staff_marks(session, refs)
    except MasterMarkUnavailable as exc:
        raise HTTPException(503 if exc.status_code == 503 else 409, str(exc)) from None


def recovery_factory(factory, task_id):
    """Recheck the original staff session without persisting a bearer in the job."""
    from time import time

    from ...core.config import get_settings
    from ..platform.models import DocumentJobRecord
    from .models import StaffSession
    from .scope import scoped_factory
    from .staff import parse_staff, staff_call

    with factory() as db:
        job = db.get(DocumentJobRecord, task_id)
        if not job:
            raise HTTPException(403, "附页任务不可用")
        invoice = job.job_type in {"invoice", "invoice_general"}
        section = {
            "invoice": "invoice_execution",
            "invoice_general": "general_execution",
            "pi": "pi_execution",
        }.get(job.job_type, "attachment_execution")
        saved = (job.payload_snapshot or {}).get(section) or {}
        digest = saved.get("staff_session_digest")
        if not digest:
            if get_settings().staff_enabled:
                raise HTTPException(403, "旧任务须由获权员工重新签发")
            return factory
        entry = db.get(StaffSession, digest)
        actor = db.get(Account, job.requested_by_account_id)
        owner = db.get(BusinessOwnership, ("document_jobs", task_id))
        if not (
            entry
            and entry.purpose == "session"
            and entry.expires_at > time()
            and actor
            and actor.is_active
            and actor.muledger_user_id == entry.user_id
            and owner
            and owner.owner_id == actor.id
        ):
            raise HTTPException(403, "附页签发授权已失效")
        staff = parse_staff(staff_call(get_settings(), "introspect", {}, entry.secret))
        current = db.get(StaffSession, digest, populate_existing=True)
        if not current or current.purpose != "session" or current.expires_at <= time():
            raise HTTPException(403, "签发授权已失效")
        flow = workflow_for(factory, staff, get_settings(), entry.secret)
        if job.job_type == "pi":
            parent = db.get(BusinessOwnership, ("business_pi_records", job.object_id))
            account = db.get(Account, parent.owner_id) if parent else None
            if not (
                account
                and staff.userId == entry.user_id
                and staff.sessionVersion == entry.session_version
                and staff.allows("pi")
                and may_handle(db, parent, staff=staff, flow=flow)
                and staff.allows("pi", "write")
                and staff.allows("pi", "issue")
                and staff.allows("customer")
                and job.object_type == "business_pi"
                and saved["request"]["workflow_run_id"] == job.object_id
            ):
                raise HTTPException(403, "PI 签发授权已变更")
            # Owner access to the historical document alone does not prove
            # current access to its customer when a queued PDF starts.
            from ..customers.document_identity import saved_pi_ref
            from ..real_flow.errors import BusinessPiConflictError
            from ..real_flow.models import BusinessPiRecord

            buyer = saved["request"]["pi"]["customer"]
            frozen = (buyer.get("mark_sync") or {}).get("customerId")
            scoped = scoped_factory(factory, staff, actor.id, flow=flow)
            if not frozen:
                # A legacy task lacking a frozen ID can only use its original local binding.
                _check_frozen_marks(scoped, get_settings(), entry.secret, [
                    (buyer.get("customer_id"), buyer.get("muledger_customer_id"), buyer.get("mark"))
                ])
                return factory
            with scoped() as authorized:
                record = authorized.get(BusinessPiRecord, job.object_id)
                if record is None:
                    raise HTTPException(403, "PI 签发授权已变更")
                current = _queued_staff_marks(
                    authorized, {job.object_id: saved_pi_ref(record)}, get_settings(), entry.secret
                )[job.object_id]
            if current.customer_id != frozen or current.mark != (buyer.get("mark") or ""):
                raise BusinessPiConflictError("客户或唛头在排队期间已变更，请重新生成")
            return factory
        if invoice:
            if job.job_type == "invoice_general" and not staff.allows("finance"):
                raise HTTPException(403, "信保资料访问权限已变更")
            from ..shipments.models import InvoiceBatchRecord

            source_id = (
                saved.get("input", {}).get("invoice_batch_id")
                if job.job_type == "invoice_general"
                else saved.get("batch_plan", {}).get("id")
            )
            parent = db.get(BusinessOwnership, ("invoice_batches", job.object_id))
            account = db.get(Account, parent.owner_id) if parent else None
            if not (
                account
                and staff.userId == entry.user_id
                and staff.sessionVersion == entry.session_version
                and may_handle(db, parent, staff=staff, flow=flow)
                and all(staff.allows("invoice", a) for a in ("read", "write", "issue"))
                and staff.allows("customer")
                and staff.allows("shipment", "write")
                and job.object_type == "invoice_batch"
                and source_id == job.object_id
                and db.get(InvoiceBatchRecord, job.object_id)
            ):
                raise HTTPException(403, "发票签发授权已变更")
            if job.job_type == "invoice" and not saved.get("presentation_correction_id"):
                sources = saved.get("mark_sources") or {}
                expected = []
                for buyer in saved["document_model"]["customers"]:
                    local_id = buyer["customer_id"]
                    code = (sources.get(local_id) or {}).get("customerId")
                    declared = buyer.get("muledger_customer_id")
                    if code and declared and code != declared:
                        raise HTTPException(409, "发票客户与签发时核实的客户不一致")
                    expected.extend((local_id, code or declared, line.get("shipping_mark")) for line in buyer["lines"])
                scoped = scoped_factory(factory, staff, actor.id, flow=flow)
                _check_frozen_marks(scoped, get_settings(), entry.secret, expected)
            return factory
        if (
            staff.userId != entry.user_id
            or staff.sessionVersion != entry.session_version
            or not all(staff.allows("contract", action) for action in ("read", "write", "issue"))
            or not staff.allows("worklist", "write")
            or not staff.allows("customer")
        ):
            raise HTTPException(403, "附页签发授权已变更")
        scoped = scoped_factory(factory, staff, actor.id, flow=flow)
        scoped.kw["info"]["attachment_issue"] = True
        from ..orders.document_customers import purchase_document_refs
        draft = saved["request"]["draft"]
        lines = [line for group in draft["groups"] for line in group["lines"]]
        frozen = draft.get("mark_sync") or {}
        with scoped() as authorized:
            orders, owners = purchase_document_refs(authorized, line_ids={line["line_id"] for line in lines})
            refs = {}
            for line in lines:
                key = line["line_id"]
                ref = orders.get(owners.get(key))
                if not ref:
                    raise HTTPException(403, "附页明细来源已失效")
                refs[key] = ref
            marks = _queued_staff_marks(authorized, refs, get_settings(), entry.secret)
            for line in lines:
                key = line["line_id"]
                # Queued before per-line freezing: the old key was the local buyer.
                original = frozen.get(key) or frozen.get(refs[key].customer_id) or {}
                if original.get("customerId") != marks[key].customer_id or marks[key].mark != (line.get("mark") or ""):
                    raise HTTPException(409, "附页客户或唛头在排队期间已变更，请重新生成")
        from ..orders.schemas import ContractAttachmentGenerateRequest
        from ..orders.service import _draft_with_resolved_graphic_assets
        # The frozen document cannot be used to bypass a revoked image grant.
        prepared = checked_attachment(ContractAttachmentGenerateRequest.model_validate(saved["request"]), scoped)
        resolved = _draft_with_resolved_graphic_assets(prepared.draft,session_factory=scoped)
        prior = draft.get("snapshot",{}).get("contract_graphic_asset_references") or {}
        actual = resolved.snapshot.get("contract_graphic_asset_references") or {}
        if {k:v.get("version_id") for k,v in prior.items()} != {k:v.get("version_id") for k,v in actual.items()}:
            raise HTTPException(409,"图形授权或版本已变化，请重新生成")
        return scoped
