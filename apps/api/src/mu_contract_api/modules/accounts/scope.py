"""Per-request ORM boundary for audited endpoints. Never attach policy to the shared factory."""

from fastapi import HTTPException
from sqlalchemy import event, false, inspect, select
from sqlalchemy.orm import sessionmaker, with_loader_criteria

from mu_contract_api.core.database import Base, GuardedSession

from .customer_workflow import may_handle
from .models import Account, BusinessOwnership, StaffGrant
from .ownership import KINDS


def readable_ids(kind, staff, *, grants=True, flow=None):
    resource = "contract" if kind == "document_jobs" else KINDS[kind]
    owners = set(staff.branchIdsByOwner) | set(staff.ownerVisibleIds) | set(staff.ancestorIds)
    permitted = [user for user in owners if staff.visible(resource, user)]
    criteria = Account.muledger_user_id.in_(permitted)
    if staff.level == 1 and staff.allows(resource):
        criteria = Account.muledger_user_id.is_not(None)
    if flow and staff.allows(resource) and kind in flow.documents:
        if kind in {
            "contract_attachment_drafts", "contract_attachment_batches",
            "contract_attachment_files", "contract_attachment_file_lines",
        }:
            lines = readable_ids("purchase_order_lines", staff, flow=flow)
            criteria &= BusinessOwnership.object_id.in_(flow.attachment_sources(kind, lines))
        criteria |= BusinessOwnership.object_id.in_(flow.documents[kind])
    if grants and kind in {"products", "contract_graphic_assets"} and staff.allows(resource):
        criteria |= BusinessOwnership.object_id.in_(
            select(StaffGrant.object_id).where(
                StaffGrant.kind == kind, StaffGrant.recipient == staff.userId
            )
        )
    return (
        select(BusinessOwnership.object_id)
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .where(BusinessOwnership.kind == kind, criteria)
        .correlate(None)
    )


def scoped_factory(factory, staff, actor_id, *, flow=None, quote_scope=None):
    from functools import partial
    permitted_ids = partial(readable_ids, flow=flow)
    scoped = sessionmaker(
        class_=GuardedSession,
        **{**factory.kw, "info": {**factory.kw["info"], "staff": staff, "actor_id": actor_id, "customer_workflow": flow}},
    )
    # A quote belongs to the customer, even if the employee owns the product or PI.
    quote_scope = (quote_scope or flow) if staff.allows("customer") else None
    scoped.kw["info"]["quote_scope"] = quote_scope
    filters = []
    for mapper in Base.registry.mappers:
        kind = mapper.local_table.name
        if kind in {"factory_profiles", "factory_profile_attachments", "factory_profile_recognition_runs"}:
            from ..factories.access import readable_factories
            key = mapper.class_.id if kind == "factory_profiles" else mapper.class_.factory_profile_id
            filters.append(with_loader_criteria(mapper.class_, key.in_(readable_factories(staff)), include_aliases=True))
        elif kind in KINDS:
            (pk,) = mapper.primary_key
            if kind == "document_jobs":
                from sqlalchemy import and_, or_

                job = mapper.class_
                condition = or_(
                    and_(
                        job.object_type == "contract_attachment",
                        job.id.in_(permitted_ids(kind, staff)),
                    ),
                    *(
                        and_(
                            job.object_type == name, job.object_id.in_(permitted_ids(parent, staff))
                        )
                        for name, parent in {
                            "business_pi": "business_pi_records",
                            "invoice_batch": "invoice_batches",
                            "shipment": "shipments",
                            "contract_attachment_batch": "contract_attachment_batches",
                        }.items()
                    ),
                )
            elif kind == "invoice_generation_publications":
                condition = mapper.class_.invoice_batch_id.in_(
                    permitted_ids("invoice_batches", staff)
                )
            elif kind == "contract_graphic_asset_versions":
                from ..products.models import ContractGraphicAsset as Asset

                condition = pk.in_(permitted_ids(kind, staff)) | pk.in_(
                    select(Asset.active_version_id).where(
                        Asset.id.in_(permitted_ids("contract_graphic_assets", staff)), Asset.is_active.is_(True),
                        Asset.id == mapper.class_.asset_id,
                    ).correlate(mapper.class_)
                )
            elif kind in ("product_photos", "product_overrides", "product_attachment_defaults"):
                condition = mapper.class_.product_id.in_(permitted_ids("products", staff))
                if kind == "product_attachment_defaults":
                    condition &= mapper.class_.owner_account_id == actor_id
            elif kind == "product_customer_quote_prices":
                quote = mapper.class_
                condition = false()
                if quote_scope is not None and staff.allows("product"):
                    condition = quote.customer_key.in_(quote_scope.authorized_codes) & (
                        quote.product_id.in_(permitted_ids("products", staff))
                    )
            elif KINDS[kind] == "document":
                # Only the file response boundary may resolve ledger metadata after authorization.
                continue
            else:
                condition = pk.in_(permitted_ids(kind, staff))
            filters.append(with_loader_criteria(mapper.class_, condition, include_aliases=True))

    @event.listens_for(scoped, "do_orm_execute")
    def scope(state):
        if state.is_select and state.is_orm_statement:
            state.statement = state.statement.options(*filters)
        elif not state.is_select:
            raise HTTPException(403, "当前操作需要单据归属校验")

    @event.listens_for(scoped, "loaded_as_persistent")
    def limit_shared_fields(session, obj):
        from sqlalchemy.orm.attributes import set_committed_value

        from ..products.models import ContractGraphicAsset, Product

        if staff.root_admin or not isinstance(obj, (Product, ContractGraphicAsset)):
            return
        kind = inspect(obj).mapper.local_table.name
        cache = session.info.setdefault("grant_only", {})
        if kind not in cache:
            cache[kind] = set(session.connection().scalars(
                select(StaffGrant.object_id).where(
                    StaffGrant.kind == kind, StaffGrant.recipient == staff.userId,
                    ~StaffGrant.object_id.in_(permitted_ids(kind, staff, grants=False)),
                )
            ))
        if obj.id not in cache[kind]:
            return
        obj.shared_read_only = True
        if isinstance(obj, Product):
            for key in ("customer_item_no", "customer_no", "customer_short_name"):
                set_committed_value(obj, key, None)
        else:
            for key in ("customer_keys", "item_nos", "product_ids"):
                set_committed_value(obj, key, [])
            set_committed_value(obj, "notes", None)

    @event.listens_for(scoped, "before_flush")
    def validate(session, *_):
        # A partial flush may leave the ownership created by this hook pending.
        managed = session.info.setdefault("policy_mutations", set())
        for obj in session.new | session.dirty | session.deleted:
            if obj in managed and (isinstance(obj, BusinessOwnership) or obj in session.new):
                continue
            mapper = inspect(obj).mapper
            kind = mapper.local_table.name
            from ..muledger_order_feed.models import MuLedgerOrderEvent, MuLedgerOrderProjection
            from ..platform.models import AuditLogRecord, ExchangeRateRecord

            if (
                session.info.get("credit_selection")
                and kind == "collaboration_credit_requests"
                and obj.actor_id == actor_id
                and obj not in session.deleted
            ):
                continue
            if kind in {"product_attachment_defaults", "contract_attachment_category_defaults"}:
                from ..products.standards import can_edit
                if (kind == "product_attachment_defaults" and obj in session.deleted and obj.customer_key
                        and obj.owner_account_id==actor_id and staff.allows("product","write")):
                    owner=session.get(BusinessOwnership,(kind,obj.id),with_for_update=True)
                    if not owner or owner.owner_id!=actor_id:
                        raise HTTPException(403,"客户专属归属不一致")
                    managed.add(owner)
                    session.delete(owner)
                    continue
                if obj in session.new:
                    obj.owner_account_id = actor_id
                if (obj.owner_account_id != actor_id or obj in session.deleted or
                        (obj not in session.new and inspect(obj).attrs.owner_account_id.history.has_changes())):
                    raise HTTPException(403, "只能维护本人附页标准")
                if kind == "contract_attachment_category_defaults":
                    if not can_edit(staff) or (obj not in session.new and inspect(obj).attrs.audience.history.has_changes()):
                        raise HTTPException(403, "无权修改品类标准")
                    obj.updated_by_account_id = actor_id
                else:
                    from ..products.models import Product
                    if not (staff.allows("contract", "write") or staff.allows("product", "write")) or not session.get(Product, obj.product_id):
                        raise HTTPException(403, "无权维护该产品的专属标准")
                    if obj in session.new:
                        owner = BusinessOwnership(kind=kind, object_id=obj.id, owner_id=actor_id)
                        managed.add(owner)
                        session.add(owner)
                continue
            if (
                kind == "product_category_display_preferences"
                and staff.visible("productCategory", None)
                and staff.allows("productCategory", "write")
                and obj not in session.deleted
            ):
                obj.updated_by_account_id = actor_id
                continue
            if (
                session.info.get("settings_write")
                and kind == "external_api_credentials"
                and staff.level == 1
                and staff.allows("factory", "write")
                and obj not in session.deleted
            ):
                continue
            if session.info.get("settings_write") and kind in {
                "platform_setting_definitions",
                "platform_setting_values",
            }:
                continue
            if run := session.info.get("kaiyue_run"):
                if (
                    kind == "manual_review_evidence" and obj in session.new
                    and obj.object_type == "product_import_run" and obj.object_id == run
                    and obj.confirmed_by_account_id == actor_id
                ):
                    continue
                if (photo := session.info.get("kaiyue_photo")) and obj not in session.deleted:
                    product_id, object_id = photo
                    version_id = session.info.get("kaiyue_version")
                    if kind == "storage_objects" and obj.id == object_id and obj.created_by_account_id == actor_id:
                        continue
                    if kind == "storage_file_versions" and obj.storage_object_id == object_id and obj.created_by_account_id == actor_id:
                        continue
                    if (
                        kind == "storage_object_links" and obj.owner_type == "product"
                        and obj.owner_id == product_id and obj.role == "product_image"
                        and obj.storage_object_id == object_id and obj.version_id == version_id
                    ):
                        continue
                    if kind in {"storage_file_replicas", "storage_sync_jobs"} and obj.version_id == version_id:
                        continue
            if isinstance(obj, AuditLogRecord) and obj in session.new:
                obj.actor_account_id = actor_id
                continue
            if (
                isinstance(obj, (MuLedgerOrderEvent, MuLedgerOrderProjection))
                and staff.allows("pi", "write")
                and obj not in session.deleted
            ):
                continue
            if (
                kind == "storage_object_links"
                and obj.owner_type == "shipment_line"
                and obj.role == "image"
                and obj.owner_id == session.info.get("shipment_image_line")
                and obj not in session.deleted
            ):
                continue
            if (
                kind == "storage_object_links"
                and obj.owner_type == "pi_line"
                and obj.role == "image"
                and staff.allows("pi", "write")
            ) and (
                obj.owner_id in session.info.get("authorized_pi_lines", set())
                and obj not in session.deleted
            ):
                continue
            if (
                isinstance(obj, ExchangeRateRecord)
                and obj in session.new
                and (obj.manual is False or session.info.get("settings_write"))
                and staff.allows("pi")
            ):
                continue
            if kind in {"factory_profiles","factory_profile_attachments","factory_profile_recognition_runs"}:
                from ..factories.access import require_manager
                if obj in session.deleted or not staff.allows("factory"):
                    raise HTTPException(403, "无权操作工厂")
                if kind == "factory_profiles" and obj in session.new:
                    if not (session.info.get("factory_write") or staff.allows("contract","write")):
                        raise HTTPException(403, "无权建厂")
                    obj.created_by_account_id = actor_id
                    obj.share_scope = "OWNER_UP"
                    row = BusinessOwnership(kind=kind,object_id=obj.id,owner_id=actor_id)
                    managed.update((row,obj))
                    session.add(row)
                else:
                    if not session.info.get("factory_write"):
                        raise HTTPException(403, "无权修改工厂资料")
                    require_manager(session, obj.id if kind=="factory_profiles" else obj.factory_profile_id)
                    if kind == "factory_profiles" and any(inspect(obj).attrs[k].history.has_changes()
                            for k in ("created_by_account_id","creator_backfilled","share_scope")):
                        raise HTTPException(403,"不能修改创建人或直接改共享范围")
                continue
            if kind == "storage_object_links" and obj not in session.deleted and (
                obj.owner_type, obj.owner_id, obj.role, obj.version_id
            ) in session.info.get("standard_links", ()):
                continue
            if (
                kind == "storage_object_links"
                and obj not in session.deleted
                and obj.owner_type
                in {
                    "contract_attachment",
                    "contract_attachment_draft",
                    "product",
                    "product_category",
                }
                and obj.version_id in session.info.get("attachment_image_versions", ())
            ):
                continue
            if (
                kind == "storage_sync_jobs"
                and obj in session.new
                and session.info.get("restore_object")
            ):
                from ..file_storage.models import StorageFileVersionRecord

                version = session.get(StorageFileVersionRecord, obj.version_id)
                if version and version.storage_object_id == session.info["restore_object"]:
                    continue
            if (target := session.info.get("restore_object")) and (
                (kind == "storage_objects" and obj.id == target)
                or (kind == "storage_object_links" and obj.storage_object_id == target)
            ):
                continue
            if (
                kind == "generated_files"
                and obj in session.deleted
                and obj.id in session.info.get("deleting_generated", ())
            ):
                continue
            if kind == "storage_object_links" and (upload := session.info.get("graphic_upload")):
                asset_id, reference, version_id = upload
                if (
                    obj.owner_type == "contract_graphic_asset"
                    and obj.owner_id in (asset_id, reference)
                    and obj.role == "original"
                    and obj.version_id == version_id
                    and obj not in session.deleted
                ):
                    continue
            if removable := session.info.get("removable_links"):
                if kind == "storage_object_links" and obj.deleted_at and obj not in session.deleted:
                    pair = (obj.owner_type, obj.owner_id)
                    if pair in removable and (
                        removable[pair] is None or obj.role in removable[pair]
                    ):
                        session.info.setdefault("removed_objects", set()).add(obj.storage_object_id)
                        continue
                removed = session.info.get("removed_objects", ())
                if (
                    kind == "storage_objects"
                    and obj.id in removed
                    and obj.lifecycle_state == "deleted"
                ):
                    continue
                if kind == "storage_sync_jobs" and obj in session.new:
                    from ..file_storage.models import StorageFileVersionRecord

                    version = session.get(StorageFileVersionRecord, obj.version_id)
                    if version and version.storage_object_id in removed:
                        continue
            if replacement := session.info.get("packing_replacement"):
                batch_id, target, version = replacement
                if (
                    kind == "storage_object_links"
                    and obj.owner_type == "invoice_batch_customer"
                    and obj.role == "packing_detail"
                    and obj.owner_id == target
                    and obj.version_id == version
                    and obj not in session.deleted
                ):
                    continue
                if (
                    kind == "generated_files"
                    and obj.object_type == "invoice_batch"
                    and obj.object_id == batch_id
                    and obj.output_kind == "pd_xlsx"
                    and obj.version_id == version
                    and obj not in session.deleted
                ):
                    continue
            if deleting_pi := session.info.get("deleting_pi"):
                if (
                    kind == "storage_object_links"
                    and obj.owner_type == "business_pi"
                    and obj.owner_id == deleting_pi
                    and obj.role in {"pdf", "xlsx"}
                ):
                    session.info.setdefault("removed_pi_objects", set()).add(obj.storage_object_id)
                    continue
                if (
                    kind == "storage_objects"
                    and obj.id in session.info.get("removed_pi_objects", ())
                    and obj.lifecycle_state == "deleted"
                ):
                    continue
                if kind == "storage_sync_jobs" and obj in session.new:
                    from ..file_storage.models import StorageFileVersionRecord

                    version = session.get(StorageFileVersionRecord, obj.version_id)
                    if version and version.storage_object_id in session.info.get(
                        "removed_pi_objects", ()
                    ):
                        continue
            issue = session.info.get("attachment_issue")
            if (
                session.info.get("inbound_issue")
                or session.info.get("factory_write")
                or issue
                or session.info.get("attachment_upload")
            ) and kind in {
                "storage_upload_parts",
                "storage_objects",
                "storage_file_versions",
                "storage_object_links",
                "storage_file_replicas",
                "storage_sync_jobs",
                "storage_upload_sessions",
                "storage_file_inspections",
            }:
                continue
            purchase_status = (
                kind == "business_pi_records" and obj in session.dirty
                and obj not in session.deleted and session.info.get("purchase_status_pi") == obj.id
                and staff.allows("pi") and staff.allows("contract", "write")
                and all(not attr.history.has_changes() or attr.key in {"status", "updated_at"}
                        for attr in inspect(obj).attrs)
            )
            attachment_job = (
                issue and kind == "document_jobs" and obj.object_type == "contract_attachment"
            )
            invoice_job = (
                session.info.get("invoice_issue")
                and kind == "document_jobs"
                and obj.object_type == "invoice_batch"
                and obj.job_type in {"invoice", "invoice_general"}
                and obj.requested_by_account_id == actor_id
            )
            pi_job = (
                session.info.get("pi_issue")
                and kind == "document_jobs"
                and obj.object_type == "business_pi"
                and obj.job_type == "pi"
                and obj.requested_by_account_id == actor_id
            )
            if (
                not purchase_status
                and not attachment_job
                and not invoice_job
                and not pi_job
                and (kind not in KINDS or not staff.allows(KINDS[kind], "write"))
            ):
                raise HTTPException(403, "无权修改该资料")
            (key,) = mapper.primary_key_from_instance(obj)
            if obj in session.new:
                if not key:
                    raise HTTPException(409, "缺少单据标识")
                new_owner = actor_id
                parent_key = None
                if kind == "shipments" and session.info.get("new_shipment_source"):
                    parent_key = ("shipment_worklist_rows", session.info["new_shipment_source"])
                elif kind in {
                    "contract_attachment_drafts",
                    "contract_attachment_batches",
                    "contract_attachment_files",
                }:
                    # An operator helping with an existing order must not acquire
                    # a permanent independent grant by saving or issuing its attachment.
                    parent_key = ("purchase_orders", obj.purchase_order_id)
                elif kind == "contract_attachment_file_lines":
                    parent_key = ("purchase_order_lines", obj.purchase_order_line_id)
                elif kind == "contract_graphic_asset_versions":
                    parent_key = ("contract_graphic_assets", obj.asset_id)
                elif kind in {"invoice_batches", "shipment_allocations"}:
                    parent_key = ("shipments", obj.shipment_id)
                elif kind == "shipment_worklist_rows":
                    parent_key = (
                        ("shipment_worklist_rows", (obj.snapshot or {}).get("copied_from_row_id"))
                        if (obj.snapshot or {}).get("copied_from_row_id")
                        else ("purchase_order_lines", obj.source_purchase_order_line_id)
                    )
                elif kind in {
                    "invoice_file_slots",
                    "invoice_customer_freight",
                    "invoice_order_labels",
                    "invoice_draft_lines",
                }:
                    parent_key = ("invoice_batches", obj.invoice_batch_id)
                if parent_key and parent_key[1]:
                    parent = session.get(BusinessOwnership, parent_key)
                    inherited_shipment = (
                        kind == "shipment_allocations" and parent and
                        session.info.get("created_shipment") == (obj.shipment_id, parent.owner_id)
                    )
                    if not inherited_shipment and not may_handle(session, parent):
                        raise HTTPException(403, "无权处理来源单据")
                    new_owner = parent.owner_id
                if kind in ("product_overrides", "product_photos"):
                    parent = session.get(
                        BusinessOwnership, ("products", obj.product_id), with_for_update=True
                    )
                    if parent:
                        uid = session.get(Account, parent.owner_id).muledger_user_id
                        if not staff.manages(uid) or not staff.visible("product", uid):
                            raise HTTPException(403, "无权修改该产品")
                        new_owner = parent.owner_id
                    elif not any(
                        inspect(item).mapper.local_table.name == "products"
                        and item.id == obj.product_id
                        for item in session.new
                    ):
                        raise HTTPException(403, "产品归属不明确")
                if kind == "shipments" and session.info.get("new_shipment_source"):
                    session.info["created_shipment"] = (key, new_owner)
                if kind in {"contract_attachment_batches", "contract_attachment_files"}:
                    # A flush precedes insertion of the file/line links needed
                    # to authorize the finished batch. Only this transaction's
                    # new instances can use the previously checked parent.
                    session.info.setdefault("issuing_attachments", set()).add(obj)
                owner = BusinessOwnership(kind=kind, object_id=key, owner_id=new_owner)
                managed.update((owner, obj))
                session.add(owner)
                continue
            owner = session.get(BusinessOwnership, (kind, key), with_for_update=True)
            if obj not in session.info.get("issuing_attachments", ()) and not may_handle(session, owner):
                raise HTTPException(403, "无权修改该资料")
            managed.add(owner)
            if obj in session.deleted:
                session.delete(owner)
            else:
                owner.revision += 1

    @event.listens_for(scoped, "after_transaction_end")
    def clear_issuing_records(session, transaction):
        if transaction.parent is None:
            session.info.pop("issuing_attachments", None)

    return scoped
