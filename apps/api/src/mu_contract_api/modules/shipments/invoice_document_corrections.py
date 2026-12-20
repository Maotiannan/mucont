"""Explicit historical presentation repair; never re-confirm live business edits.

Only order labels and proven legacy-manual missing marks may differ. Persist the
old frozen input and exact affected slots before queuing the normal renderer.
"""
from __future__ import annotations

from hashlib import sha256
import json

from sqlalchemy import select

from mu_contract_api.modules.platform.repository import find_active_document_task
from mu_contract_api.modules.shipments.invoice_document_builder import build_invoice_document_model
from mu_contract_api.modules.shipments.invoice_document_model import InvoiceBatchDocumentModel
from mu_contract_api.modules.shipments.invoice_order_labels import (
    apply_order_label_history, preview_order_label_history,
)
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord, InvoiceFileSlotRecord

CORRECTION_KEY = "document_presentation_corrections"


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def corrected_model(saved, *, labels, recovered_marks):
    contexts = []
    for context in saved.customers:
        lines = [line.model_copy(update={"shipping_mark":recovered_marks[line.line_id]})
            if line.shipping_mark is None and line.line_id in recovered_marks else line
            for line in context.lines]
        contexts.append(context.model_copy(update={"order_display_numbers":labels,"lines":lines}))
    return saved.model_copy(update={"customers":tuple(contexts)})


def _render_inputs(model, slot):
    contexts = [c.for_rendering() for c in model.customers]
    from mu_contract_api.modules.shipments.invoice_documents import _largest_volume_context

    mark_context = _largest_volume_context(contexts)
    if slot.output_kind.startswith("general_"):
        selected = contexts
    else:
        selected = [c for c in contexts if c.customer_id == slot.customer_id]
    result=[]
    for context in selected:
        data=context.model_dump(mode="json")
        if slot.output_kind.startswith("general_") and context is not mark_context:
            for line in data["lines"]:
                line["shipping_mark"] = None  # General prints only the largest customer's mark.
        if slot.output_kind in {"pl_xlsx","general_pl_xlsx","general_pl_pdf","general_inv_xlsx"}:
            data.pop("freight_summary",None)  # These outputs do not print the allocation table.
        result.append(data)
    return result


def affected_slots(before, after, slots):
    ci_scopes={s.scope_key for s in slots if s.output_kind=="ci_xlsx"}
    return [s for s in slots if s.scope_key != "general_documents" and s.output_kind!="pd_xlsx" and s.generated_file_id
        and not(s.scope_key in ci_scopes and s.output_kind in {"inv_xlsx","pl_xlsx"})
        and _render_inputs(before,s)!=_render_inputs(after,s)]


def preview_document_corrections(session, *, mark_orders=frozenset(), file_reader=None):
    history=preview_order_label_history(session)
    all_labels={}
    for row in history["assignments"]:
        all_labels.setdefault(row["invoice_batch_id"],{})[row["order_no"]]=row["display_order_no"]
    changes=[]
    blocked=[]
    for batch in session.scalars(select(InvoiceBatchRecord).order_by(InvoiceBatchRecord.created_at,InvoiceBatchRecord.id)).all():
        raw=(batch.header_snapshot or {}).get("generation_input")
        if not raw:
            existing_file = session.scalar(select(InvoiceFileSlotRecord.id).where(
                InvoiceFileSlotRecord.invoice_batch_id==batch.id,
                InvoiceFileSlotRecord.version_number==batch.confirmed_version,
                InvoiceFileSlotRecord.generated_file_id.is_not(None)).limit(1))
            if existing_file:
                blocked.append({"invoice_batch_id":batch.id,"reason":"历史文件缺少原确认输入，不用当前数据替代"})
            continue
        try:
            saved=InvoiceBatchDocumentModel.model_validate(raw)
        except ValueError:
            blocked.append({"invoice_batch_id":batch.id,"reason":"历史确认输入无效"})
            continue
        if saved.invoice_batch_id!=batch.id or saved.confirmed_version!=batch.confirmed_version:
            blocked.append({"invoice_batch_id":batch.id,"reason":"确认输入版本不一致"})
            continue
        from mu_contract_api.modules.shipments.invoice_documents import _generation_document_model

        try:
            # Version equality above guarantees this takes only the validated,
            # frozen branch, never the branch which creates a new input.
            saved = _generation_document_model(session, batch)
        except ValueError:
            blocked.append({"invoice_batch_id":batch.id,"reason":"历史确认输入无效"})
            continue
        # Read-only resolution: no Ledger, product refresh, or business write.
        needs_mark = any(line.shipping_mark is None and line.order_no.strip().upper() in mark_orders
            for context in saved.customers for line in context.lines)
        current = build_invoice_document_model(session,batch) if needs_mark else None
        fresh_lines = {l.line_id:l for c in current.customers for l in c.lines} if current else {}
        recovered={}
        for context in saved.customers:
            for line in context.lines:
                fresh=fresh_lines.get(line.line_id)
                if (line.shipping_mark is None and fresh and fresh.shipping_mark
                        and fresh.order_no==line.order_no):
                    # Limit historical repair to the user-reported source orders.
                    if line.order_no.strip().upper() in mark_orders:
                        recovered[line.line_id]=fresh.shipping_mark
        after=corrected_model(saved,labels=all_labels.get(batch.id,{}),recovered_marks=recovered)
        slots=session.scalars(select(InvoiceFileSlotRecord).where(
            InvoiceFileSlotRecord.invoice_batch_id==batch.id,
            InvoiceFileSlotRecord.version_number==batch.confirmed_version).order_by(
                InvoiceFileSlotRecord.scope_key,InvoiceFileSlotRecord.output_kind,InvoiceFileSlotRecord.id)).all()
        affected=affected_slots(saved,after,slots)
        if [c.for_rendering() for c in saved.customers] == [c.for_rendering() for c in after.customers]:
            continue
        if batch.working_version!=batch.confirmed_version or batch.edit_state=="有修改":
            blocked.append({"invoice_batch_id":batch.id,"invoice_number":batch.invoice_number,"reason":"存在未确认业务修改，不自动确认"})
            continue
        if find_active_document_task(session,f"invoice:invoice_batch:{batch.id}:{batch.confirmed_version}"):
            blocked.append({"invoice_batch_id":batch.id,"reason":"文件任务仍在运行"})
            continue
        template=(batch.header_snapshot or {}).get("generation_template")
        if affected and (not template or template.get("confirmed_version")!=batch.confirmed_version):
            blocked.append({"invoice_batch_id":batch.id,"reason":"缺少原确认版模板，不使用新模板替代"})
            continue
        from mu_contract_api.modules.shipments.invoice_correction_dates import verified_render_date

        render_dates = {}
        try:
            for slot in affected:
                contexts = saved.customers if slot.scope_key == "general" else [c for c in saved.customers if c.customer_id == slot.customer_id]
                if any(not c.invoice_date for c in contexts):
                    render_dates[slot.id] = verified_render_date(session, slot, file_reader)
        except (ValueError, OSError) as exc:
            blocked.append({"invoice_batch_id":batch.id,"invoice_number":batch.invoice_number,"reason":str(exc)})
            continue
        changes.append({"invoice_batch_id":batch.id,"invoice_number":batch.invoice_number,
            "row_version":batch.row_version,"confirmed_version":batch.confirmed_version,
            "before_sha256":digest(raw),"after_input":after.model_dump(mode="json"),
            "template":template,"recovered_mark_lines":sorted(recovered), "render_dates":render_dates,
            "slots":[{"id":s.id,"scope_key":s.scope_key,"output_kind":s.output_kind,
                "attempt_count":s.attempt_count,"generated_file_id":s.generated_file_id} for s in affected]})
    return {"fingerprint":digest({"history":history,"changes":changes,"blocked":blocked,"mark_orders":sorted(mark_orders)}),
        "history":history,"changes":changes,"blocked":blocked}


def apply_document_corrections(session, *, expected_fingerprint, mark_orders=frozenset(), file_reader=None):
    from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
    from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
    from mu_contract_api.modules.shipments.invoice_order_labels import _lock

    ids=session.scalars(select(InvoiceBatchRecord.id).order_by(InvoiceBatchRecord.shipment_id)).all()
    batches={bid:lock_invoice_batch(session,bid) for bid in ids}
    _lock(session)
    preview=preview_document_corrections(session,mark_orders=mark_orders,file_reader=file_reader)
    if preview["fingerprint"]!=expected_fingerprint:
        raise ValueError("发票、生成输入或文件已变化，请重新预览")
    if preview["blocked"]:
        raise ValueError("存在不能安全补齐的发票，请先核对预览阻碍项")
    apply_order_label_history(session,expected_fingerprint=preview["history"]["fingerprint"])
    for change in preview["changes"]:
        batch=batches[change["invoice_batch_id"]]
        header=dict(batch.header_snapshot or {})
        before=workflow_snapshot(batch)
        correction_id=digest({"batch":batch.id,"input":change["after_input"],"render_dates":change["render_dates"]})
        corrections=dict(header.get(CORRECTION_KEY) or {})
        corrections[correction_id]={**change,"before_input":header["generation_input"],
            "after_sha256":digest(change["after_input"])}
        header.update({"generation_input":change["after_input"],CORRECTION_KEY:corrections})
        batch.header_snapshot=header
        batch.row_version+=1
        audit_workflow_change(session,action="invoice.presentation.corrected",record=batch,
            object_type="invoice_batch",before=before,actor_account_id=None,source="invoice_presentation_repair",
            metadata={"correction_id":correction_id,"before_sha256":change["before_sha256"],
                "after_sha256":corrections[correction_id]["after_sha256"],"slot_ids":[s["id"] for s in change["slots"]]})
    session.flush()
    return preview


def correction_slots(session,batch,correction_id):
    correction=((batch.header_snapshot or {}).get(CORRECTION_KEY) or {}).get(correction_id)
    if (not correction or correction["confirmed_version"]!=batch.confirmed_version
            or digest((batch.header_snapshot or {}).get("generation_input"))!=correction["after_sha256"]
            or (batch.header_snapshot or {}).get("generation_template")!=correction["template"]):
        raise ValueError("历史文件修复输入已改变，请重新核对")
    return correction
