"""Internal operator action: preview and explicitly bind an existing factory ID."""

from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.schemas import (
    FactoryBindingContext,
    FactoryBindingRequest,
    FactoryBindingView,
)
from mu_contract_api.modules.collaboration.purchases import factory_view
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
from mu_contract_api.modules.orders.purchase_edits import lock_purchase_line
from mu_contract_api.modules.orders.service import _purchase_order_line_factory
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.products.models import ProductOverride


def binding_context(session: Session, line_id: str) -> FactoryBindingContext:
    line = session.get(PurchaseOrderLineRecord, line_id)
    if line is None:
        fail(404, "not_found", "采购明细不存在")
    override = session.scalar(
        select(ProductOverride).where(ProductOverride.product_id == line.product_id)
    )
    name = _purchase_order_line_factory(line, product_override=override)
    # Name narrows suggestions only. The operator must still choose a stable ID.
    matches = (
        session.scalars(
            select(FactoryProfileRecord)
            .where(
                FactoryProfileRecord.status == "active",
                or_(
                    FactoryProfileRecord.short_name == name, FactoryProfileRecord.full_name == name
                ),
            )
            .order_by(FactoryProfileRecord.id)
        ).all()
        if name
        else []
    )
    return FactoryBindingContext(
        purchase_order_line_id=line.id,
        factory_id=line.factory_profile_id,
        factory_name=name,
        source_version=line.row_version,
        legacy_snapshot=not isinstance((line.snapshot or {}).get("__edited__"), list),
        snapshot=dict(line.snapshot or {}),
        candidates=[factory_view(row) for row in matches],
    )


def factory_binding(
    line_id: str,
    payload: FactoryBindingRequest,
    *,
    session_factory: sessionmaker[Session],
    actor_id: str,
    execute: bool,
) -> FactoryBindingView:
    with session_scope(session_factory) as session:
        line = (
            lock_purchase_line(session, line_id)
            if execute
            else session.get(PurchaseOrderLineRecord, line_id)
        )
        if line is None:
            fail(404, "not_found", "采购明细不存在")
        if line.row_version != payload.expected_version:
            fail(409, "version_conflict", "采购明细已变化，请重新预览")
        override = session.scalar(
            select(ProductOverride).where(ProductOverride.product_id == line.product_id)
        )
        name = _purchase_order_line_factory(line, product_override=override)
        if payload.factory_id:
            if execute:
                from ..factories.identity import lock_factory_directory
                lock_factory_directory(session)
            target = session.get(FactoryProfileRecord, payload.factory_id)
            if target is None or target.status != "active":
                fail(422, "validation_failed", "请选择有效工厂档案")
            if name not in {target.short_name, target.full_name}:
                fail(422, "validation_failed", "采购工厂文字与所选档案不一致，请先在采购页核对工厂")
        previous = line.factory_profile_id
        changed = previous != payload.factory_id
        if execute and changed:
            line.factory_profile_id = payload.factory_id
            # Dedicated binding metadata freezes only the reviewed factory label.
            # Never add __edited__ to a legacy snapshot: it changes inheritance
            # of unrelated packing/quality/requirements/specification fields.
            snapshot = dict(line.snapshot or {})
            if payload.factory_id:
                snapshot["__factory_binding_name__"] = name
            else:
                snapshot.pop("__factory_binding_name__", None)
            line.snapshot = snapshot
            line.row_version += 1
            event = record_audit_event(
                AuditEventInput(
                    actor_account_id=actor_id,
                    action="purchase.factory.bound",
                    object_type="purchase_order_line",
                    object_id=line.id,
                    before={"factoryProfileId": previous, "rowVersion": payload.expected_version},
                    after={"factoryProfileId": payload.factory_id, "rowVersion": line.row_version},
                    metadata={"source": "operator", "factoryName": name},
                ),
                now=datetime.now(UTC).isoformat(),
            )
            persist_audit_event(session, event, record_id=new_compact_id("audit"))
        return FactoryBindingView(
            purchase_order_line_id=line.id,
            previous_factory_id=previous,
            factory_id=payload.factory_id,
            factory_name=name,
            source_version=line.row_version,
            changed=changed,
        )
