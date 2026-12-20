"""Explicit one-time legacy identity onboarding, with preview hash and audit.

Never runs on startup, migration or a read endpoint. Exact unique current names
only; unknown/ambiguous names remain unresolved. Generated file bytes are not
touched. The frozen ownership metadata prevents later rename/reuse transfers.
"""

from datetime import UTC, datetime
from hashlib import sha256
import json

from sqlalchemy import select

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.procurement_files import (
    factory_aliases,
    legacy_attachment_factory,
)
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.inbound_orders.models import InboundOrderDocumentResultRecord
from mu_contract_api.modules.orders.models import (
    PurchaseOrderLineRecord,
    ContractAttachmentFileRecord,
)
from mu_contract_api.modules.orders.service import _purchase_order_line_factory
from mu_contract_api.modules.products.models import ProductOverride
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput


def preview(session, *, lock=False):
    def rows(model):
        query = select(model).order_by(model.id)
        return session.scalars(query.with_for_update() if lock else query).all()

    # Lock relevant identities and sources only during the short execute
    # transaction. No network or rendering takes place while locks are held.
    profiles = rows(FactoryProfileRecord)
    active_ids = {row.id for row in profiles if row.status == "active"}
    aliases = factory_aliases(session)
    overrides = {row.product_id: row for row in rows(ProductOverride)}
    actions, unresolved = [], []
    for row in rows(PurchaseOrderLineRecord):
        if row.factory_profile_id:
            continue
        name = _purchase_order_line_factory(row, product_override=overrides.get(row.product_id))
        matches = aliases.get(name, set())
        if len(matches) == 1 and next(iter(matches)) in active_ids:
            actions.append(
                {
                    "kind": "purchase",
                    "id": row.id,
                    "factoryId": next(iter(matches)),
                    "name": name,
                    "version": row.row_version,
                    "source": row.snapshot,
                }
            )
        else:
            unresolved.append(
                {
                    "kind": "purchase",
                    "id": row.id,
                    "name": name,
                    "reason": "ambiguous" if len(matches) > 1 else "missing_or_inactive",
                }
            )
    for row in rows(ContractAttachmentFileRecord):
        if (row.snapshot or {}).get("collaboration_factory_id"):
            continue
        identity = legacy_attachment_factory(row, aliases)
        if identity:
            actions.append(
                {"kind": "attachment", "id": row.id, "factoryId": identity, "source": row.snapshot}
            )
        else:
            unresolved.append({"kind": "attachment", "id": row.id, "reason": "unproven_factory"})
    for row in rows(InboundOrderDocumentResultRecord):
        if (row.source_snapshot or {}).get("collaboration_factory_id"):
            continue
        matches = aliases.get(row.factory.strip(), set())
        if len(matches) == 1:
            actions.append(
                {
                    "kind": "inbound",
                    "id": row.id,
                    "factoryId": next(iter(matches)),
                    "name": row.factory,
                    "source": row.source_snapshot,
                }
            )
        else:
            unresolved.append({"kind": "inbound", "id": row.id, "reason": "unproven_factory"})
    fingerprint = sha256(
        json.dumps(
            {"actions": actions, "unresolved": unresolved},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return {"fingerprint": fingerprint, "actions": actions, "unresolved": unresolved}


def execute(session, expected_fingerprint, actor_id):
    plan = preview(session, lock=True)
    if plan["fingerprint"] != expected_fingerprint:
        fail(409, "version_conflict", "工厂关联来源已变化，请重新核对预览")
    now = datetime.now(UTC).isoformat()
    models = {
        "purchase": PurchaseOrderLineRecord,
        "attachment": ContractAttachmentFileRecord,
        "inbound": InboundOrderDocumentResultRecord,
    }
    for action in plan["actions"]:
        row = session.get(models[action["kind"]], action["id"])
        before = {"factoryId": None}
        if action["kind"] == "purchase":
            row.factory_profile_id = action["factoryId"]
            row.snapshot = {**(row.snapshot or {}), "__factory_binding_name__": action["name"]}
            before["rowVersion"] = row.row_version
            row.row_version += 1
        else:
            attr = "source_snapshot" if action["kind"] == "inbound" else "snapshot"
            setattr(
                row,
                attr,
                {**(getattr(row, attr) or {}), "collaboration_factory_id": action["factoryId"]},
            )
        event = record_audit_event(
            AuditEventInput(
                actor_account_id=actor_id,
                action="collaboration.factory.onboarded",
                object_type=action["kind"],
                object_id=row.id,
                before=before,
                after={"factoryId": action["factoryId"]},
                metadata={
                    "source": "authorized_legacy_onboarding",
                    "previewHash": expected_fingerprint,
                    "rule": "exact_unique_existing_profile",
                },
            ),
            now=now,
        )
        persist_audit_event(session, event, record_id=new_compact_id("audit"))
    return {
        "fingerprint": expected_fingerprint,
        "applied": len(plan["actions"]),
        "unresolved": plan["unresolved"],
    }
