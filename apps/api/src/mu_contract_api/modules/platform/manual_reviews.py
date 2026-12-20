from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.models import ManualReviewEvidenceRecord
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput


class ManualReviewGate(BaseModel):
    id: str
    title: str
    reason: str
    owner: str = "operator"
    status: str = "required"


class ManualReviewCheckpoint(BaseModel):
    id: str
    title: str
    reason: str
    owner: str = "operator"
    status: str = "required"


class ManualReviewInterventionStep(BaseModel):
    id: str
    workflow_id: str | None = None
    gate_id: str
    title: str
    timing: str
    trigger: str
    blocking_point: str
    required_output: str
    owner: str = "operator"
    checkpoint_ids: list[str] = Field(default_factory=list)
    automation_boundary: str
    status: str = "required"


class ManualReviewCheckpointEvidence(BaseModel):
    id: str
    status: str = "confirmed"
    preview_reference: dict[str, Any] = Field(default_factory=dict)
    adjustment_notes: str | None = None
    confirmed: bool


class ManualReviewEvidenceSubmitRequest(BaseModel):
    gate_id: str
    object_type: str
    object_id: str
    template_profile_id: str | None = None
    template_source: str | None = None
    preview_reference: dict[str, Any] = Field(default_factory=dict)
    review_context: dict[str, Any] = Field(default_factory=dict)
    review_checkpoints: list[ManualReviewCheckpointEvidence] = Field(default_factory=list)
    adjustment_notes: str | None = None
    confirmed: bool
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    now: str
    evidence_id: str | None = None
    audit_record_id: str | None = None


class ManualReviewEvidencePrefillRequest(BaseModel):
    workflow_id: str
    object_id: str
    template_profile_id: str | None = None
    template_source: str | None = None
    preview_reference: dict[str, Any] = Field(default_factory=dict)
    review_context: dict[str, Any] = Field(default_factory=dict)
    adjustment_notes: str | None = None
    confirmed: bool = False
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    now: str
    evidence_id: str | None = None
    audit_record_id: str | None = None


class ManualReviewEvidence(BaseModel):
    id: str
    gate_id: str
    status: str
    object_type: str
    object_id: str
    template_profile_id: str | None = None
    template_source: str | None = None
    preview_reference: dict[str, Any] = Field(default_factory=dict)
    review_context: dict[str, Any] = Field(default_factory=dict)
    adjustment_notes: str | None = None
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    created_at: str
    updated_at: str


class ManualReviewEvidenceResult(BaseModel):
    evidence_id: str
    audit_record_id: str
    evidence: ManualReviewEvidence
    audit_event: AuditEvent


class ManualReviewEvidencePrefillResult(BaseModel):
    workflow_id: str
    required_checkpoint_ids: list[str]
    payload: ManualReviewEvidenceSubmitRequest


class ManualReviewEvidenceRequirement(BaseModel):
    gate_id: str
    object_type: str
    object_id: str
    required_checkpoint_ids: list[str] = Field(default_factory=list)


class ManualReviewEvidenceReference(BaseModel):
    evidence_id: str
    gate_id: str
    object_type: str
    object_id: str
    template_profile_id: str | None = None
    template_source: str | None = None
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    checkpoint_ids: list[str] = Field(default_factory=list)


class ManualReviewEvidenceError(ValueError):
    pass


MANUAL_REVIEW_GATES: tuple[ManualReviewGate, ...] = (
    ManualReviewGate(
        id="packing-details-final-layout",
        title="Packing Details final layout",
        reason=(
            "Formal Packing Details files can include customer/product-specific attached "
            "sheets and images; AI output must remain editable and human-confirmed before "
            "customer delivery."
        ),
    ),
    ManualReviewGate(
        id="customer-visible-documents",
        title="Customer-visible wording and terms",
        reason=(
            "Supplier attachments, invoices, official export files, and special terms require "
            "human review for wording, template choice, customer-specific clauses, and final "
            "visible content."
        ),
    ),
    ManualReviewGate(
        id="reference-case-layout-coverage",
        title="Reference-case rendered layout coverage",
        reason=(
            "Historical PI, INV, Contract attach, mark, and product examples have "
            "product-specific layouts; rendered samples must be visually checked when "
            "templates or layout logic change."
        ),
    ),
    ManualReviewGate(
        id="production-data-boundary",
        title="Production data and service boundary",
        reason=(
            "Release validation must use isolated SQLite/storage or dedicated test Docker "
            "services before touching existing customer data services."
        ),
    ),
)

_GATES_BY_ID = {gate.id: gate for gate in MANUAL_REVIEW_GATES}

MANUAL_REVIEW_CHECKPOINTS: tuple[ManualReviewCheckpoint, ...] = (
    ManualReviewCheckpoint(
        id="template-selection",
        title="Template family/profile selection",
        reason=(
            "AI recommendations must stay editable. The operator confirms the selected "
            "template profile or records a human override."
        ),
    ),
    ManualReviewCheckpoint(
        id="special-appendix-terms",
        title="Special appendix terms",
        reason=(
            "Product and customer appendices can carry special clauses, images, and "
            "attached sheets that need manual adjustment before delivery."
        ),
    ),
    ManualReviewCheckpoint(
        id="customer-visible-wording",
        title="Customer-visible wording",
        reason=(
            "Names, terms, amounts, remarks, and other visible text must be reviewed "
            "before a generated document is sent outside the company."
        ),
    ),
    ManualReviewCheckpoint(
        id="rendered-layout",
        title="Rendered layout and print area",
        reason=(
            "Excel, DOCX, PDF, mark, image, and packing layouts must be checked from "
            "a rendered preview because AI layout fidelity is not reliable enough."
        ),
    ),
    ManualReviewCheckpoint(
        id="final-generated-file",
        title="Final generated file confirmation",
        reason=(
            "The final workbook, document, PDF, ZIP, or uploaded formal file must be "
            "confirmed and traceable before release."
        ),
    ),
)

_CHECKPOINTS_BY_ID = {checkpoint.id: checkpoint for checkpoint in MANUAL_REVIEW_CHECKPOINTS}

MANUAL_REVIEW_INTERVENTION_PLAN: tuple[ManualReviewInterventionStep, ...] = (
    ManualReviewInterventionStep(
        id="product-import-before-execute",
        workflow_id="product_import_execute",
        gate_id="customer-visible-documents",
        title="Product import execution",
        timing="After product import preview, before product catalog write",
        trigger=(
            "Imported product names, product types, and customer-visible fields affect "
            "template selection and later generated documents."
        ),
        blocking_point="POST /products/import/execute",
        required_output="confirmed manual_review_evidence_id bound to product_import_run",
        checkpoint_ids=["customer-visible-wording", "template-selection"],
        automation_boundary=(
            "AI may normalize rows and show template impact; operator confirms product wording "
            "and product type before records are written."
        ),
    ),
    ManualReviewInterventionStep(
        id="template-profile-before-save",
        workflow_id="template_profile_upsert",
        gate_id="reference-case-layout-coverage",
        title="Template profile save",
        timing="After profile preview/reference audit, before template profile save",
        trigger=(
            "A template profile defines future document layout; missing, limited, or changed "
            "reference cases need human layout review."
        ),
        blocking_point="POST /products/template-profiles/upsert/execute",
        required_output="confirmed manual_review_evidence_id bound to template_profile",
        checkpoint_ids=["template-selection", "rendered-layout"],
        automation_boundary=(
            "AI may inspect reference signatures and prefill risk; operator confirms the rendered "
            "sample coverage and selected template family."
        ),
    ),
    ManualReviewInterventionStep(
        id="template-rule-before-save",
        workflow_id="template_rule_upsert",
        gate_id="reference-case-layout-coverage",
        title="Template rule save",
        timing="After rule preview, before product-template rule save",
        trigger=(
            "Product ID/product type matching rules decide which template a product receives; "
            "the mapping must be checked before it affects future drafts."
        ),
        blocking_point="POST /products/template-rules/upsert/execute",
        required_output="confirmed manual_review_evidence_id bound to template_rule",
        checkpoint_ids=["template-selection", "rendered-layout"],
        automation_boundary=(
            "AI may propose a rule from product metadata; operator confirms match scope, priority, "
            "and reference coverage before saving."
        ),
    ),
    ManualReviewInterventionStep(
        id="product-template-document-before-execute",
        workflow_id="product_template_document_execute",
        gate_id="customer-visible-documents",
        title="Product template draft execution",
        timing="After editable XLSX/PDF preview, before persisted draft execution",
        trigger=(
            "Generated customer-visible product drafts need template, appendix terms, wording, "
            "rendered layout, and final file review."
        ),
        blocking_point="POST /products/template-documents/generate/execute",
        required_output="confirmed manual_review_evidence_id bound to product_template_document",
        checkpoint_ids=[
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        automation_boundary=(
            "AI may generate editable XLSX/PDF drafts and carry reference snapshots; operator "
            "confirms customer-visible delivery surfaces before execute."
        ),
    ),
    ManualReviewInterventionStep(
        id="shipment-details-before-materialize",
        workflow_id="shipment_details_materialize_execute",
        gate_id="customer-visible-documents",
        title="Shipment detail materialization",
        timing="After contract/detail preview, before persisted shipment detail write",
        trigger="Contract item details affect later allocation, invoice, packing list, and official export content.",
        blocking_point="POST /shipments/details/materialize/execute",
        required_output="confirmed manual_review_evidence_id bound to shipment_detail",
        checkpoint_ids=["customer-visible-wording", "final-generated-file"],
        automation_boundary=(
            "AI may calculate detail rows; operator confirms customer-visible item detail data before "
            "shipment detail records are written."
        ),
    ),
    ManualReviewInterventionStep(
        id="shipment-allocation-before-execute",
        workflow_id="shipment_allocation_execute",
        gate_id="customer-visible-documents",
        title="Shipment allocation execution",
        timing="After allocation preview, before persisted allocation write",
        trigger="Actual quantity, carton count, weights, CBM, and remarks are customer-visible downstream fields.",
        blocking_point="POST /shipments/allocations/execute",
        required_output="confirmed manual_review_evidence_id bound to shipment_allocation",
        checkpoint_ids=["customer-visible-wording", "rendered-layout", "final-generated-file"],
        automation_boundary=(
            "AI may compute allocation values; operator confirms quantities, carton math, and visible remarks "
            "before records are written."
        ),
    ),
    ManualReviewInterventionStep(
        id="invoice-set-before-create",
        workflow_id="invoice_set_create",
        gate_id="customer-visible-documents",
        title="Invoice set creation",
        timing="After invoice preview, before invoice set write",
        trigger="Invoice header, line prices, packing list lines, and totals are customer-visible.",
        blocking_point="POST /shipments/invoices/execute",
        required_output="confirmed manual_review_evidence_id bound to invoice_set",
        checkpoint_ids=["customer-visible-wording", "rendered-layout", "final-generated-file"],
        automation_boundary=(
            "AI may build invoice and packing list snapshots; operator confirms visible commercial values "
            "before invoice set records are written."
        ),
    ),
    ManualReviewInterventionStep(
        id="supplier-attachment-before-execute",
        workflow_id="supplier_attachment_execute",
        gate_id="customer-visible-documents",
        title="Supplier attachment execution",
        timing="After DOCX/PDF preview, before persisted supplier attachment execution",
        trigger="Supplier attachments contain product appendices, special terms, customer wording, and layout.",
        blocking_point="POST /documents/supplier-attachments/execute",
        required_output="confirmed manual_review_evidence_id bound to supplier_attachment_document",
        checkpoint_ids=[
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        automation_boundary=(
            "AI may generate editable DOCX/PDF previews; operator confirms template, terms, text, layout, "
            "and final file before persisted execution."
        ),
    ),
    ManualReviewInterventionStep(
        id="invoice-workbook-before-execute",
        workflow_id="invoice_workbook_execute",
        gate_id="customer-visible-documents",
        title="Invoice workbook and total Packing List execution",
        timing="After XLSX/PDF preview, before persisted invoice workbook or total Packing List execution",
        trigger="Commercial invoice workbooks and total Packing Lists are customer-visible and require final visible-content review.",
        blocking_point="POST /documents/invoice-workbooks/execute",
        required_output="confirmed manual_review_evidence_id bound to invoice_workbook_document",
        checkpoint_ids=["customer-visible-wording", "rendered-layout", "final-generated-file"],
        automation_boundary=(
            "AI may generate editable XLSX/PDF previews; operator confirms wording, layout, print area, "
            "and final file before persisted execution."
        ),
    ),
    ManualReviewInterventionStep(
        id="customer-freight-before-execute",
        workflow_id="customer_freight_allocation_execute",
        gate_id="customer-visible-documents",
        title="Customer freight allocation execution",
        timing="After freight/space split is prepared, before persisted freight allocation write",
        trigger="Customer freight and space allocation affect official export readiness and customer-facing cost split.",
        blocking_point="POST /shipments/customer-freight/execute",
        required_output="confirmed manual_review_evidence_id bound to customer_freight_allocation",
        checkpoint_ids=["customer-visible-wording", "final-generated-file"],
        automation_boundary=(
            "AI may validate totals and groupings; operator confirms customer-level freight and space split "
            "before records are written."
        ),
    ),
    ManualReviewInterventionStep(
        id="official-export-before-execute",
        workflow_id="official_export_execute",
        gate_id="customer-visible-documents",
        title="Official export ZIP execution",
        timing="After checklist/ZIP preview, before persisted official export ZIP execution",
        trigger="Official export bundles contain final customer-visible workbooks, PDFs, and Packing Details files.",
        blocking_point="POST /shipments/official-export/execute",
        required_output="confirmed manual_review_evidence_id bound to official_export_zip",
        checkpoint_ids=["customer-visible-wording", "rendered-layout", "final-generated-file"],
        automation_boundary=(
            "AI may prepare checklist and bundle manifest; operator confirms visible bundle contents and "
            "final file set before execution."
        ),
    ),
    ManualReviewInterventionStep(
        id="packing-details-before-replace",
        workflow_id="packing_detail_replace_execute",
        gate_id="packing-details-final-layout",
        title="Packing Details formal replacement",
        timing="After formal file is loaded, before replacement execute",
        trigger=(
            "Packing Details often contain customer/product-specific sheets, images, and print "
            "areas that require manual final-layout approval."
        ),
        blocking_point="POST /shipments/invoices/packing-details/replace/execute",
        required_output="confirmed manual_review_evidence_id bound to invoice_set or shipment object",
        checkpoint_ids=["rendered-layout", "final-generated-file"],
        automation_boundary=(
            "AI may validate file metadata; operator confirms visible layout and final replacement "
            "file before the current formal file is changed."
        ),
    ),
    ManualReviewInterventionStep(
        id="customer-visible-documents-before-delivery",
        gate_id="customer-visible-documents",
        title="Customer-visible document delivery",
        timing="After generated draft/PDF/ZIP preview, before persisted execution or customer delivery",
        trigger=(
            "Supplier attachments, invoices, official exports, and customer terms leave the "
            "internal system and need human confirmation."
        ),
        blocking_point="document and shipment execute endpoints that require manual_review_evidence_id",
        required_output="confirmed manual_review_evidence_id bound to the exact generated object",
        checkpoint_ids=[
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        automation_boundary=(
            "AI may render drafts and collect preview references; operator confirms customer-visible "
            "text, terms, layout, and final file."
        ),
    ),
    ManualReviewInterventionStep(
        id="reference-case-layout-before-release",
        gate_id="reference-case-layout-coverage",
        title="Reference-case layout coverage",
        timing="Before releasing template/layout changes",
        trigger=(
            "Reference samples can differ per file family and product; layout changes need rendered "
            "coverage before they are considered release-ready."
        ),
        blocking_point="scripts/release-readiness.py manual gate",
        required_output="manual confirmation that reference-case layout coverage was reviewed",
        checkpoint_ids=["rendered-layout"],
        automation_boundary=(
            "AI may audit files, signatures, and PDF previews; operator confirms visual coverage "
            "where signatures are limited or outputs are customer-facing."
        ),
    ),
    ManualReviewInterventionStep(
        id="production-data-boundary-before-live-run",
        gate_id="production-data-boundary",
        title="Production data boundary",
        timing="Before touching existing data services or live customer data",
        trigger=(
            "Automated tests must prove behavior in isolated SQLite/storage or dedicated test Docker "
            "services before existing data services are touched."
        ),
        blocking_point="release readiness and deployment handoff",
        required_output="release readiness evidence plus explicit production-data boundary confirmation",
        checkpoint_ids=[],
        automation_boundary=(
            "AI may run isolated API/browser/Docker checks; operator confirms target service and data "
            "boundary before any live run."
        ),
    ),
)

_MANUAL_REVIEW_PREFILL_WORKFLOWS: dict[str, dict[str, Any]] = {
    "product_import_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "product_import_run",
        "required_checkpoint_ids": ["customer-visible-wording", "template-selection"],
        "template_profile_from_object": False,
    },
    "template_profile_upsert": {
        "gate_id": "reference-case-layout-coverage",
        "object_type": "template_profile",
        "required_checkpoint_ids": ["template-selection", "rendered-layout"],
        "template_profile_from_object": True,
    },
    "template_rule_upsert": {
        "gate_id": "reference-case-layout-coverage",
        "object_type": "template_rule",
        "required_checkpoint_ids": ["template-selection", "rendered-layout"],
        "template_profile_from_object": False,
    },
    "product_template_document_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "product_template_document",
        "required_checkpoint_ids": [
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        "template_profile_from_object": False,
    },
    "shipment_details_materialize_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "shipment_detail",
        "required_checkpoint_ids": ["customer-visible-wording", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "shipment_allocation_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "shipment_allocation",
        "required_checkpoint_ids": ["customer-visible-wording", "rendered-layout", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "invoice_set_create": {
        "gate_id": "customer-visible-documents",
        "object_type": "invoice_set",
        "required_checkpoint_ids": ["customer-visible-wording", "rendered-layout", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "supplier_attachment_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "supplier_attachment_document",
        "required_checkpoint_ids": [
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        "template_profile_from_object": False,
    },
    "invoice_workbook_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "invoice_workbook_document",
        "required_checkpoint_ids": ["customer-visible-wording", "rendered-layout", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "customer_freight_allocation_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "customer_freight_allocation",
        "required_checkpoint_ids": ["customer-visible-wording", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "official_export_execute": {
        "gate_id": "customer-visible-documents",
        "object_type": "official_export_zip",
        "required_checkpoint_ids": ["customer-visible-wording", "rendered-layout", "final-generated-file"],
        "template_profile_from_object": False,
    },
    "packing_detail_replace_execute": {
        "gate_id": "packing-details-final-layout",
        "object_type": "packing_detail_file",
        "required_checkpoint_ids": ["rendered-layout", "final-generated-file"],
        "template_profile_from_object": False,
    },
}


def list_manual_review_gates() -> list[ManualReviewGate]:
    return list(MANUAL_REVIEW_GATES)


def list_manual_review_checkpoints() -> list[ManualReviewCheckpoint]:
    return list(MANUAL_REVIEW_CHECKPOINTS)


def list_manual_review_intervention_plan(
    *,
    workflow_id: str | None = None,
    gate_id: str | None = None,
) -> list[ManualReviewInterventionStep]:
    normalized_workflow_id = _optional_text(workflow_id)
    normalized_gate_id = _optional_text(gate_id)
    steps = list(MANUAL_REVIEW_INTERVENTION_PLAN)
    if normalized_workflow_id is not None:
        steps = [step for step in steps if step.workflow_id == normalized_workflow_id]
    if normalized_gate_id is not None:
        steps = [step for step in steps if step.gate_id == normalized_gate_id]
    return steps


def build_manual_review_evidence(
    payload: ManualReviewEvidenceSubmitRequest,
) -> ManualReviewEvidenceResult:
    gate = _validate_gate(payload.gate_id)
    if not payload.confirmed:
        raise ValueError("manual confirmation is required before recording review evidence")
    review_context = dict(payload.review_context)
    normalized_checkpoints = _normalize_review_checkpoints(payload.review_checkpoints)
    if normalized_checkpoints:
        review_context["manual_review_checkpoints"] = normalized_checkpoints

    evidence_id = payload.evidence_id or _new_id("manual-review")
    audit_record_id = payload.audit_record_id or _new_id("audit", max_length=36)
    evidence = ManualReviewEvidence(
        id=evidence_id,
        gate_id=gate.id,
        status="confirmed",
        object_type=payload.object_type,
        object_id=payload.object_id,
        template_profile_id=_optional_text(payload.template_profile_id),
        template_source=_optional_text(payload.template_source),
        preview_reference=payload.preview_reference,
        review_context=review_context,
        adjustment_notes=_optional_text(payload.adjustment_notes),
        confirmed_by_account_id=_optional_text(payload.confirmed_by_account_id),
        confirmed_at=payload.confirmed_at,
        created_at=payload.now,
        updated_at=payload.now,
    )
    audit_event = record_audit_event(
        AuditEventInput(
            actor_account_id=evidence.confirmed_by_account_id,
            action="manual_review.confirmed",
            object_type=evidence.object_type,
            object_id=evidence.object_id,
            before=None,
            after=evidence.model_dump(mode="json"),
            metadata={
                "gate_id": gate.id,
                "gate_title": gate.title,
                "template_profile_id": evidence.template_profile_id,
                "template_source": evidence.template_source,
                "preview_reference": evidence.preview_reference,
                "review_context": evidence.review_context,
                "adjustment_notes": evidence.adjustment_notes,
            },
            correlation_id=audit_record_id,
        ),
        now=payload.now,
    )
    return ManualReviewEvidenceResult(
        evidence_id=evidence_id,
        audit_record_id=audit_record_id,
        evidence=evidence,
        audit_event=audit_event,
    )


def build_manual_review_evidence_prefill(
    payload: ManualReviewEvidencePrefillRequest,
) -> ManualReviewEvidencePrefillResult:
    workflow_id = _required_text(payload.workflow_id, "manual review workflow id")
    workflow = _MANUAL_REVIEW_PREFILL_WORKFLOWS.get(workflow_id)
    if workflow is None:
        raise ValueError(f"unknown manual review workflow: {workflow_id}")

    gate = _validate_gate(str(workflow["gate_id"]))
    object_id = _required_text(payload.object_id, "manual review object id")
    checkpoint_ids = list(workflow["required_checkpoint_ids"])
    for checkpoint_id in checkpoint_ids:
        if checkpoint_id not in _CHECKPOINTS_BY_ID:
            raise ValueError(f"unknown manual review checkpoint: {checkpoint_id}")

    template_profile_id = _optional_text(payload.template_profile_id)
    if template_profile_id is None and workflow.get("template_profile_from_object"):
        template_profile_id = object_id

    review_context = dict(payload.review_context)
    review_context["workflow_id"] = workflow_id
    review_context["manual_review_prefill"] = {
        "gate_id": gate.id,
        "object_type": workflow["object_type"],
        "object_id": object_id,
        "required_checkpoint_ids": checkpoint_ids,
    }
    if "human_intervention_plan" not in review_context:
        intervention_plan = list_manual_review_intervention_plan(workflow_id=workflow_id)
        if not intervention_plan:
            intervention_plan = list_manual_review_intervention_plan(gate_id=gate.id)
        review_context["human_intervention_plan"] = [
            step.model_dump(mode="json") for step in intervention_plan
        ]

    checkpoint_notes = _optional_text(payload.adjustment_notes) or f"{workflow_id} manually reviewed."
    review_checkpoints = [
        ManualReviewCheckpointEvidence(
            id=checkpoint_id,
            status="confirmed",
            preview_reference=payload.preview_reference,
            adjustment_notes=checkpoint_notes,
            confirmed=payload.confirmed,
        )
        for checkpoint_id in checkpoint_ids
    ]
    evidence_payload = ManualReviewEvidenceSubmitRequest(
        gate_id=gate.id,
        object_type=str(workflow["object_type"]),
        object_id=object_id,
        template_profile_id=template_profile_id,
        template_source=_optional_text(payload.template_source),
        preview_reference=payload.preview_reference,
        review_context=review_context,
        review_checkpoints=review_checkpoints,
        adjustment_notes=_optional_text(payload.adjustment_notes),
        confirmed=payload.confirmed,
        confirmed_by_account_id=_optional_text(payload.confirmed_by_account_id),
        confirmed_at=payload.confirmed_at,
        now=payload.now,
        evidence_id=_optional_text(payload.evidence_id),
        audit_record_id=_optional_text(payload.audit_record_id),
    )
    return ManualReviewEvidencePrefillResult(
        workflow_id=workflow_id,
        required_checkpoint_ids=checkpoint_ids,
        payload=evidence_payload,
    )


def execute_manual_review_evidence(
    payload: ManualReviewEvidenceSubmitRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ManualReviewEvidenceResult:
    result = build_manual_review_evidence(payload)
    with session_scope(session_factory) as session:
        session.add(
            ManualReviewEvidenceRecord(
                id=result.evidence.id,
                gate_id=result.evidence.gate_id,
                status=result.evidence.status,
                object_type=result.evidence.object_type,
                object_id=result.evidence.object_id,
                template_profile_id=result.evidence.template_profile_id,
                template_source=result.evidence.template_source,
                preview_reference=result.evidence.preview_reference,
                review_context=result.evidence.review_context,
                adjustment_notes=result.evidence.adjustment_notes,
                confirmed_by_account_id=result.evidence.confirmed_by_account_id,
                confirmed_at=result.evidence.confirmed_at,
                created_at=result.evidence.created_at,
                updated_at=result.evidence.updated_at,
            )
        )
        persist_audit_event(session, result.audit_event, record_id=result.audit_record_id)
        session.flush()
    return result


def require_manual_review_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    requirement: ManualReviewEvidenceRequirement,
) -> ManualReviewEvidenceReference:
    normalized_evidence_id = _optional_text(evidence_id)
    if normalized_evidence_id is None:
        raise ManualReviewEvidenceError("manual review evidence id is required before persisted document execution")

    _validate_gate(requirement.gate_id)
    record = session.get(ManualReviewEvidenceRecord, normalized_evidence_id)
    if record is None:
        raise ManualReviewEvidenceError(f"manual review evidence {normalized_evidence_id} was not found")
    if record.status != "confirmed":
        raise ManualReviewEvidenceError(f"manual review evidence {normalized_evidence_id} is not confirmed")
    if record.gate_id != requirement.gate_id:
        raise ManualReviewEvidenceError(
            f"manual review evidence {normalized_evidence_id} gate mismatch: expected {requirement.gate_id}"
        )
    if record.object_type != requirement.object_type or record.object_id != requirement.object_id:
        raise ManualReviewEvidenceError(
            "manual review evidence "
            f"{normalized_evidence_id} object mismatch: expected {requirement.object_type}/{requirement.object_id}"
        )

    checkpoint_ids = _confirmed_checkpoint_ids(record.review_context)
    missing_checkpoints = sorted(set(requirement.required_checkpoint_ids) - checkpoint_ids)
    if missing_checkpoints:
        raise ManualReviewEvidenceError(
            "manual review evidence "
            f"{normalized_evidence_id} is missing confirmed checkpoints: {', '.join(missing_checkpoints)}"
        )

    return ManualReviewEvidenceReference(
        evidence_id=record.id,
        gate_id=record.gate_id,
        object_type=record.object_type,
        object_id=record.object_id,
        template_profile_id=record.template_profile_id,
        template_source=record.template_source,
        confirmed_by_account_id=record.confirmed_by_account_id,
        confirmed_at=record.confirmed_at,
        checkpoint_ids=sorted(checkpoint_ids),
    )


def _validate_gate(gate_id: str) -> ManualReviewGate:
    gate = _GATES_BY_ID.get(gate_id)
    if gate is None:
        raise ValueError(f"unknown manual review gate: {gate_id}")
    return gate


def _normalize_review_checkpoints(
    checkpoints: list[ManualReviewCheckpointEvidence | dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw_checkpoint in checkpoints:
        checkpoint = (
            raw_checkpoint
            if isinstance(raw_checkpoint, ManualReviewCheckpointEvidence)
            else ManualReviewCheckpointEvidence.model_validate(raw_checkpoint)
        )
        catalog_item = _CHECKPOINTS_BY_ID.get(checkpoint.id)
        if catalog_item is None:
            raise ValueError(f"unknown manual review checkpoint: {checkpoint.id}")
        if not checkpoint.confirmed:
            raise ValueError(f"manual review checkpoint {checkpoint.id} must be confirmed")
        normalized.append(
            {
                "id": catalog_item.id,
                "title": catalog_item.title,
                "status": _optional_text(checkpoint.status) or "confirmed",
                "preview_reference": checkpoint.preview_reference,
                "adjustment_notes": _optional_text(checkpoint.adjustment_notes),
                "confirmed": checkpoint.confirmed,
            }
        )
    return normalized


def _confirmed_checkpoint_ids(review_context: dict[str, Any]) -> set[str]:
    raw_checkpoints = review_context.get("manual_review_checkpoints")
    if not isinstance(raw_checkpoints, list):
        return set()
    confirmed_ids: set[str] = set()
    for raw_checkpoint in raw_checkpoints:
        if not isinstance(raw_checkpoint, dict):
            continue
        checkpoint_id = _optional_text(raw_checkpoint.get("id"))
        if checkpoint_id is None:
            continue
        if raw_checkpoint.get("confirmed") is not True:
            continue
        status = _optional_text(raw_checkpoint.get("status")) or "confirmed"
        if status != "confirmed":
            continue
        confirmed_ids.add(checkpoint_id)
    return confirmed_ids


def _optional_text(value: Any) -> str | None:
    normalized = str(value).strip() if value is not None else ""
    return normalized or None


def _required_text(value: Any, field_name: str) -> str:
    normalized = _optional_text(value)
    if normalized is None:
        raise ValueError(f"{field_name} is required")
    return normalized


def _new_id(prefix: str, *, max_length: int | None = None) -> str:
    generated = uuid4()
    identifier = f"{prefix}-{generated}"
    if max_length is None or len(identifier) <= max_length:
        return identifier
    suffix_length = max_length - len(prefix) - 1
    if suffix_length < 8:
        raise ValueError(f"max_length is too small for {prefix} ids")
    return f"{prefix}-{generated.hex[:suffix_length]}"
