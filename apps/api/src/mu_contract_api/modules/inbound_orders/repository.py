from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from collections.abc import Iterable
from typing import Any, Sequence

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, selectinload

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.pagination import decode_cursor, encode_cursor
from mu_contract_api.modules.inbound_orders.models import (
    InboundOrderDocumentResultRecord,
    InboundOrderGenerationBatchRecord,
)
from mu_contract_api.modules.inbound_orders.schemas import InboundOrderDocumentPlan, InboundOrderPlan


class InboundOrderRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create_success_batch(
        self,
        *,
        plan: InboundOrderPlan,
        rendered_results: Sequence[dict[str, Any]],
        actor_account_id: str | None,
        request_id: str | None = None,
        now: str | None = None,
    ) -> InboundOrderGenerationBatchRecord:
        pending = self.create_pending_batch(
            trigger_kind=plan.trigger_kind,
            trigger_id=plan.trigger_id,
            source_kind=_source_kind(plan.trigger_kind),
            expected_fingerprint=plan.fingerprint,
            actor_account_id=actor_account_id,
            request_id=request_id,
            now=now,
        )
        return self.finalize_success_batch(
            pending.id,
            plan=plan,
            rendered_results=rendered_results,
            now=now,
        )

    def create_pending_batch(
        self,
        *,
        trigger_kind: str,
        trigger_id: str,
        source_kind: str,
        expected_fingerprint: str | None,
        actor_account_id: str | None,
        request_id: str | None = None,
        now: str | None = None,
    ) -> InboundOrderGenerationBatchRecord:
        created_at = now or datetime.now(UTC).isoformat()
        previous = self.latest_success_for_trigger(trigger_kind, trigger_id)
        batch_id = new_compact_id("inbound-order-batch")
        batch = InboundOrderGenerationBatchRecord(
            id=batch_id,
            trigger_kind=trigger_kind,
            trigger_id=trigger_id,
            source_kind=source_kind,
            expected_fingerprint=expected_fingerprint,
            request_id=request_id or batch_id,
            input_fingerprint=None,
            settings_snapshot={},
            template_version=None,
            generation_kind="regeneration" if previous is not None else "initial",
            actor_account_id=actor_account_id,
            status="pending",
            source_row_count=0,
            planned_document_count=0,
            document_count=0,
            result_summary=None,
            failure_stage=None,
            issues_snapshot=[],
            plan_snapshot={},
            created_at=created_at,
            completed_at=None,
            documents=[],
        )
        self._session.add(batch)
        self._session.flush()
        return batch

    def finalize_success_batch(
        self,
        batch_id: str,
        *,
        plan: InboundOrderPlan,
        rendered_results: Sequence[dict[str, Any]],
        now: str | None = None,
    ) -> InboundOrderGenerationBatchRecord:
        if len(plan.documents) != len(rendered_results):
            raise ValueError("进仓单计划与渲染结果数量不一致")
        batch = self._pending_batch(batch_id)
        completed_at = now or datetime.now(UTC).isoformat()
        previous = self.latest_success_for_trigger(plan.trigger_kind, plan.trigger_id)
        previous_by_key: dict[tuple[str, str, str, str], list[InboundOrderDocumentResultRecord]] = {}
        for previous_document in previous.documents if previous is not None else []:
            previous_by_key.setdefault(_document_business_key(previous_document), []).append(
                previous_document
            )
        used_previous_ids: set[str] = set()
        _apply_plan_to_batch(batch, plan)
        batch.status = "success"
        batch.document_count = len(plan.documents)
        batch.result_summary = f"已生成 {len(plan.documents)} 份进仓单"
        batch.failure_stage = None
        batch.completed_at = completed_at
        from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
        from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord
        source_factories_by_row = dict(self._session.execute(
            select(ShipmentWorklistRowRecord.id, PurchaseOrderLineRecord.factory_profile_id)
            .outerjoin(PurchaseOrderLineRecord, PurchaseOrderLineRecord.id == ShipmentWorklistRowRecord.source_purchase_order_line_id)
            .where(ShipmentWorklistRowRecord.id.in_({row_id for document in plan.documents for row_id in document.source_row_ids}))
        ).all())
        for document, rendered in zip(plan.documents, rendered_results, strict=True):
            candidates = [
                candidate
                for candidate in previous_by_key.get(_document_business_key(document), [])
                if candidate.id not in used_previous_ids
            ]
            exact = [
                candidate
                for candidate in candidates
                if _source_row_identity(candidate.source_row_ids)
                == _source_row_identity(document.source_row_ids)
            ]
            if len(exact) == 1:
                superseded = exact[0]
            elif len(candidates) == 1:
                superseded = candidates[0]
            else:
                superseded = None
            if superseded is not None:
                used_previous_ids.add(superseded.id)
            source_snapshot = _document_snapshot(document)
            factory_ids = {source_factories_by_row.get(row_id) for row_id in document.source_row_ids}
            if len(factory_ids) == 1 and all(factory_ids):
                source_snapshot["collaboration_factory_id"] = next(iter(factory_ids))
            batch.documents.append(
                InboundOrderDocumentResultRecord(
                    id=new_compact_id("inbound-order-document"),
                    supersedes_id=superseded.id if superseded else None,
                    document_fingerprint=document.fingerprint,
                    source_row_ids=list(document.source_row_ids),
                    source_snapshot=source_snapshot,
                    order_no=document.order_no,
                    inbound_number=document.inbound_number,
                    factory=document.factory,
                    category=document.category,
                    mark=document.mark or None,
                    cartons=_decimal_text(document.cartons),
                    file_name=document.file_name,
                    storage_object_id=(
                        str(rendered.get("storage_object_id") or "").strip() or None
                    ),
                    version_id=str(rendered.get("version_id") or "").strip() or None,
                    pdf_sha256=str(rendered["pdf_sha256"]),
                    page_count=int(rendered["page_count"]),
                    created_at=completed_at,
                )
            )
        self._session.flush()
        return batch

    def finalize_failed_batch(
        self,
        batch_id: str,
        *,
        stage: str,
        summary: str,
        plan: InboundOrderPlan | None = None,
        now: str | None = None,
    ) -> InboundOrderGenerationBatchRecord:
        batch = self._pending_batch(batch_id)
        if plan is not None:
            _apply_plan_to_batch(batch, plan)
        batch.status = "failure"
        batch.document_count = 0
        batch.failure_stage = str(stage or "unknown").strip()[:64]
        batch.result_summary = str(summary or "进仓单生成失败").strip()[:2000]
        batch.completed_at = now or datetime.now(UTC).isoformat()
        self._session.flush()
        return batch

    def _pending_batch(self, batch_id: str) -> InboundOrderGenerationBatchRecord:
        batch = self._session.get(InboundOrderGenerationBatchRecord, batch_id)
        if batch is None:
            raise LookupError(f"进仓单生成批次不存在：{batch_id}")
        if batch.status != "pending":
            raise ValueError(f"进仓单生成批次已经结束：{batch_id}")
        return batch

    def latest_success_for_trigger(
        self,
        trigger_kind: str,
        trigger_id: str,
    ) -> InboundOrderGenerationBatchRecord | None:
        return self._session.scalar(
            select(InboundOrderGenerationBatchRecord)
            .where(
                InboundOrderGenerationBatchRecord.trigger_kind == trigger_kind,
                InboundOrderGenerationBatchRecord.trigger_id == trigger_id,
                InboundOrderGenerationBatchRecord.status == "success",
            )
            .order_by(
                InboundOrderGenerationBatchRecord.created_at.desc(),
                InboundOrderGenerationBatchRecord.id.desc(),
            )
        )

    def latest_successes_for_triggers(
        self,
        keys: Iterable[tuple[str, str]],
    ) -> dict[tuple[str, str], InboundOrderGenerationBatchRecord]:
        normalized = list(dict.fromkeys((str(kind), str(trigger_id)) for kind, trigger_id in keys))
        if not normalized:
            return {}
        statement = (
            select(InboundOrderGenerationBatchRecord)
            .where(
                InboundOrderGenerationBatchRecord.status == "success",
                or_(
                    *(
                        and_(
                            InboundOrderGenerationBatchRecord.trigger_kind == kind,
                            InboundOrderGenerationBatchRecord.trigger_id == trigger_id,
                        )
                        for kind, trigger_id in normalized
                    )
                ),
            )
            .order_by(
                InboundOrderGenerationBatchRecord.created_at.desc(),
                InboundOrderGenerationBatchRecord.id.desc(),
            )
        )
        latest: dict[tuple[str, str], InboundOrderGenerationBatchRecord] = {}
        for record in self._session.scalars(statement).all():
            latest.setdefault((record.trigger_kind, record.trigger_id), record)
        return latest

    def page_records(
        self,
        *,
        cursor: str | None,
        page_size: int,
        query: str | None,
    ) -> dict[str, object]:
        statement = (
            select(InboundOrderDocumentResultRecord, InboundOrderGenerationBatchRecord)
            .join(
                InboundOrderGenerationBatchRecord,
                InboundOrderGenerationBatchRecord.id == InboundOrderDocumentResultRecord.batch_id,
            )
            .order_by(
                InboundOrderDocumentResultRecord.created_at.desc(),
                InboundOrderDocumentResultRecord.id.desc(),
            )
        )
        normalized_query = str(query or "").strip()
        if normalized_query:
            like = f"%{normalized_query}%"
            statement = statement.where(
                or_(
                    InboundOrderDocumentResultRecord.order_no.like(like),
                    InboundOrderDocumentResultRecord.inbound_number.like(like),
                    InboundOrderDocumentResultRecord.factory.like(like),
                    InboundOrderDocumentResultRecord.category.like(like),
                    InboundOrderDocumentResultRecord.file_name.like(like),
                )
            )
        decoded = decode_cursor(cursor)
        if decoded.get("created_at") and decoded.get("id"):
            statement = statement.where(
                or_(
                    InboundOrderDocumentResultRecord.created_at < decoded["created_at"],
                    and_(
                        InboundOrderDocumentResultRecord.created_at == decoded["created_at"],
                        InboundOrderDocumentResultRecord.id < decoded["id"],
                    ),
                )
            )
        rows = self._session.execute(statement.limit(page_size + 1)).all()
        has_more = len(rows) > page_size
        visible = rows[:page_size]
        items = [
            {
                "id": document.id,
                "batch_id": batch.id,
                "generation_kind": batch.generation_kind,
                "trigger_kind": batch.trigger_kind,
                "trigger_id": batch.trigger_id,
                "order_no": document.order_no,
                "inbound_number": document.inbound_number,
                "factory": document.factory,
                "category": document.category,
                "mark": document.mark or "",
                "cartons": document.cartons,
                "file_name": document.file_name,
                "storage_object_id": document.storage_object_id,
                "version_id": document.version_id,
                "pdf_sha256": document.pdf_sha256,
                "page_count": document.page_count,
                "actor_account_id": batch.actor_account_id,
                "generated_at": document.created_at,
            }
            for document, batch in visible
        ]
        last_document = visible[-1][0] if visible else None
        next_cursor = (
            encode_cursor({"created_at": last_document.created_at, "id": last_document.id})
            if has_more and last_document is not None
            else None
        )
        return {"items": items, "nextCursor": next_cursor, "hasMore": has_more}

    def page_attempts(
        self,
        *,
        cursor: str | None,
        page_size: int,
        query: str | None,
        statuses: Sequence[str],
        source_kinds: Sequence[str],
    ) -> dict[str, object]:
        statement = (
            select(InboundOrderGenerationBatchRecord)
            .options(selectinload(InboundOrderGenerationBatchRecord.documents))
            .order_by(
                InboundOrderGenerationBatchRecord.created_at.desc(),
                InboundOrderGenerationBatchRecord.id.desc(),
            )
        )
        normalized_statuses = [value.strip() for value in statuses if value.strip()]
        if normalized_statuses:
            statement = statement.where(InboundOrderGenerationBatchRecord.status.in_(normalized_statuses))
        normalized_sources = [value.strip() for value in source_kinds if value.strip()]
        if normalized_sources:
            statement = statement.where(InboundOrderGenerationBatchRecord.source_kind.in_(normalized_sources))
        normalized_query = str(query or "").strip()
        if normalized_query:
            like = f"%{normalized_query}%"
            statement = statement.where(
                or_(
                    InboundOrderGenerationBatchRecord.trigger_id.like(like),
                    InboundOrderGenerationBatchRecord.result_summary.like(like),
                    InboundOrderGenerationBatchRecord.documents.any(
                        or_(
                            InboundOrderDocumentResultRecord.order_no.like(like),
                            InboundOrderDocumentResultRecord.inbound_number.like(like),
                            InboundOrderDocumentResultRecord.factory.like(like),
                            InboundOrderDocumentResultRecord.category.like(like),
                            InboundOrderDocumentResultRecord.file_name.like(like),
                        )
                    ),
                )
            )
        decoded = decode_cursor(cursor)
        if decoded.get("created_at") and decoded.get("id"):
            statement = statement.where(
                or_(
                    InboundOrderGenerationBatchRecord.created_at < decoded["created_at"],
                    and_(
                        InboundOrderGenerationBatchRecord.created_at == decoded["created_at"],
                        InboundOrderGenerationBatchRecord.id < decoded["id"],
                    ),
                )
            )
        records = self._session.scalars(statement.limit(page_size + 1)).all()
        has_more = len(records) > page_size
        visible = records[:page_size]
        items = [_attempt_output(record) for record in visible]
        last = visible[-1] if visible else None
        next_cursor = (
            encode_cursor({"created_at": last.created_at, "id": last.id})
            if has_more and last is not None
            else None
        )
        return {"items": items, "nextCursor": next_cursor, "hasMore": has_more}


def _source_kind(trigger_kind: str) -> str:
    return trigger_kind


def _document_business_key(
    document: InboundOrderDocumentPlan | InboundOrderDocumentResultRecord,
) -> tuple[str, str, str, str]:
    return (
        document.order_no,
        document.category,
        document.factory,
        document.inbound_number,
    )


def _source_row_identity(values: Sequence[object]) -> tuple[str, ...]:
    return tuple(sorted(str(value) for value in values))


def _settings_snapshot(plan: InboundOrderPlan) -> dict[str, str]:
    if not plan.documents:
        return {"salesperson": "", "contact_phone": ""}
    document = plan.documents[0]
    return {
        "salesperson": document.salesperson,
        "contact_phone": document.contact_phone,
    }


def _document_snapshot(document: InboundOrderDocumentPlan) -> dict[str, Any]:
    return {
        "source_row_ids": list(document.source_row_ids),
        "factory": document.factory,
        "category": document.category,
        "order_no": document.order_no,
        "inbound_number": document.inbound_number,
        "cartons": _decimal_text(document.cartons),
        "mark": document.mark,
        "attachment_signature": {
            "packing_text": document.attachment_signature.packing_text,
            "quality_text": document.attachment_signature.quality_text,
            "other_requirements": [
                list(requirement) for requirement in document.attachment_signature.other_requirements
            ],
        },
        "salesperson": document.salesperson,
        "contact_phone": document.contact_phone,
        "plate_number": document.plate_number,
        "driver_phone": document.driver_phone,
        "sender_factory": document.sender_factory,
    }


def _apply_plan_to_batch(
    batch: InboundOrderGenerationBatchRecord,
    plan: InboundOrderPlan,
) -> None:
    batch.input_fingerprint = plan.fingerprint
    batch.settings_snapshot = _settings_snapshot(plan)
    batch.template_version = plan.template_version
    batch.source_row_count = plan.source_row_count
    batch.planned_document_count = len(plan.documents)
    batch.issues_snapshot = [asdict(issue) for issue in plan.issues]
    batch.plan_snapshot = _plan_snapshot(plan)


def _plan_snapshot(plan: InboundOrderPlan) -> dict[str, Any]:
    return {
        "fingerprint": plan.fingerprint,
        "source_row_count": plan.source_row_count,
        "documents": [
            {
                "source_row_ids": list(document.source_row_ids),
                "order_no": document.order_no,
                "inbound_number": document.inbound_number,
                "factory": document.factory,
                "category": document.category,
                "cartons": _decimal_text(document.cartons),
                "file_name": document.file_name,
            }
            for document in plan.documents
        ],
        "issues": [asdict(issue) for issue in plan.issues],
    }


def _attempt_output(batch: InboundOrderGenerationBatchRecord) -> dict[str, Any]:
    snapshot_documents = batch.plan_snapshot.get("documents") if isinstance(batch.plan_snapshot, dict) else []
    documents = [value for value in snapshot_documents or [] if isinstance(value, dict)]
    if not documents and batch.documents:
        documents = [
            {
                "order_no": document.order_no,
                "inbound_number": document.inbound_number,
                "factory": document.factory,
                "category": document.category,
                "cartons": document.cartons,
                "file_name": document.file_name,
            }
            for document in batch.documents
        ]
    cartons = sum((Decimal(str(document.get("cartons") or "0")) for document in documents), Decimal("0"))
    return {
        "id": batch.id,
        "trigger_kind": batch.trigger_kind,
        "trigger_id": batch.trigger_id,
        "source_kind": batch.source_kind,
        "request_id": batch.request_id,
        "generation_kind": batch.generation_kind,
        "status": batch.status,
        "order_nos": _unique_document_values(documents, "order_no"),
        "inbound_numbers": _unique_document_values(documents, "inbound_number"),
        "factories": _unique_document_values(documents, "factory"),
        "categories": _unique_document_values(documents, "category"),
        "cartons": _decimal_text(cartons),
        "source_row_count": batch.source_row_count,
        "planned_document_count": batch.planned_document_count,
        "document_count": batch.document_count,
        "archive_storage_object_id": batch.archive_storage_object_id,
        "archive_version_id": batch.archive_version_id,
        "actor_account_id": batch.actor_account_id,
        "result_summary": batch.result_summary or "",
        "failure_stage": batch.failure_stage,
        "template_version": batch.template_version or "",
        "requested_at": batch.created_at,
        "completed_at": batch.completed_at,
    }


def _unique_document_values(documents: Sequence[dict[str, Any]], key: str) -> list[str]:
    return list(
        dict.fromkeys(
            text
            for document in documents
            if (text := str(document.get(key) or "").strip())
        )
    )


def _decimal_text(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f") if normalized else "0"
