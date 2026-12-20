import base64
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha1
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.documents.execution import PersistedDocumentGenerationResult
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.schemas import AttachmentDocumentInput
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewCheckpointEvidence,
    ManualReviewEvidenceResult,
    ManualReviewEvidenceSubmitRequest,
    execute_manual_review_evidence,
)
from mu_contract_api.modules.platform.permissions import ExecutionActor
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.deletion_policy import DOWNSTREAM_DELETED_PRODUCT_MESSAGE
from mu_contract_api.modules.products.models import Product
from mu_contract_api.modules.sales.documents import execute_supplier_attachment_for_contract
from mu_contract_api.modules.sales.models import Contract, ContractItem, Inquiry, QuoteVersionRecord
from mu_contract_api.modules.sales.schemas import ContractStatus, CustomerContract
from mu_contract_api.modules.shipments.allocations import PersistedShipmentAllocationResult, execute_shipment_allocation
from mu_contract_api.modules.shipments.customer_freight import (
    PersistedCustomerFreightAllocationResult,
    execute_customer_freight_allocations,
    preview_cbm_freight_allocation,
)
from mu_contract_api.modules.shipments.documents import (
    execute_persisted_invoice_workbook_for_invoice_set,
    execute_persisted_total_packing_list_for_shipment,
)
from mu_contract_api.modules.shipments.invoices import PersistedInvoiceSetResult, execute_invoice_set_creation
from mu_contract_api.modules.shipments.materialization import (
    DetailMaterializationResult,
    execute_details_materialization_for_contract,
)
from mu_contract_api.modules.shipments.models import (
    CustomerFreightAllocationRecord,
    InvoiceSet,
    PackingDetailFileRecord,
    PackingSchemeRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.official_exports import execute_persisted_official_export_zip
from mu_contract_api.modules.shipments.packing_details import (
    PersistedPackingDetailResult,
    execute_packing_detail_replacement,
)
from mu_contract_api.modules.shipments.schemas import (
    CbmFreightAllocationPreviewRequest,
    CbmFreightAllocationRow,
    CustomerAllocationInput,
    InvoiceHeader,
)


class BusinessWorkflowError(ValueError):
    pass


class BusinessWorkflowIdFactory:
    """Centralized business workflow id prefixes.

    These helpers intentionally preserve the existing prefixes; the value is
    in making future business document ids harder to mistype.
    """

    def document_job(self, purpose: str) -> str:
        return _new_id(f"job-business-{purpose}")

    def generated_file(self, purpose: str) -> str:
        return _new_id(f"generated-file-business-{purpose}")

    def storage_object(self, purpose: str) -> str:
        return _new_id(f"storage-object-business-{purpose}")

    def audit(self, purpose: str) -> str:
        return _new_id(f"audit-business-{purpose}")

    def shipment_allocation(self) -> str:
        return _new_id("shipment-allocation-business")

    def notification(self, purpose: str) -> str:
        return _new_id(f"notification-business-{purpose}")

    def manual_review_evidence(self, prefix: str) -> str:
        return _new_id(prefix, max_length=64)

    def manual_review_audit(self, prefix: str) -> str:
        return _new_id(f"audit-{prefix}")


BUSINESS_IDS = BusinessWorkflowIdFactory()


class BusinessManualConfirmation(BaseModel):
    confirmed: bool
    confirmed_by_account_id: str = "ops-1"
    confirmed_at: str
    adjustment_notes: str | None = None


class BusinessAttachmentExecuteRequest(BaseModel):
    purchase_order_id: str
    document_number: str
    supplier_name: str
    special_terms: list[str] = Field(default_factory=list)
    manual_confirmation: BusinessManualConfirmation
    requested_by_account_id: str = "ops-1"
    now: str
    version_number: int = 1
    include_content_base64: bool = False


class BusinessAttachmentExecuteResult(BaseModel):
    purchase_order_id: str
    contract_id: str
    document_number: str
    manual_review_evidence_id: str
    generated_file: dict[str, Any]
    document_job: dict[str, Any]
    audit_record_id: str
    storage_object_id: str
    notification_event_id: str
    content_base64: str | None = None


class BusinessShipmentLineActual(BaseModel):
    source_worklist_row_id: str | None = None
    item_no: str
    actual_quantity: Decimal | None = None
    actual_cartons: Decimal | None = None
    max_quantity: Decimal | None = None
    gross_weight_override: Decimal | None = None
    net_weight_override: Decimal | None = None
    cbm_override: Decimal | None = None


class BusinessShipmentAllocationExecuteRequest(BaseModel):
    purchase_order_id: str
    shipment_id: str
    shipment_no: str
    invoice_no: str | None = None
    container_no: str | None = None
    total_freight: Decimal | None = None
    freight_currency: str | None = None
    consignee: str | None = None
    shipped_at: str | None = None
    actual_quantity: Decimal | None = None
    actual_cartons: Decimal | None = None
    line_actuals: list[BusinessShipmentLineActual] = Field(default_factory=list)
    manual_confirmation: BusinessManualConfirmation
    requested_by_account_id: str = "ops-1"
    now: str


class BusinessShipmentAllocationExecuteResult(BaseModel):
    purchase_order_id: str
    contract_id: str
    contract_ids: list[str] = Field(default_factory=list)
    shipment_id: str
    detail_materialization: DetailMaterializationResult
    manual_review_evidence_ids: list[str]
    allocations: list[PersistedShipmentAllocationResult]

    @property
    def allocation(self) -> dict[str, Any] | None:
        if not self.allocations:
            return None
        return self.allocations[0].allocation.model_dump(mode="json")

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        dumped = super().model_dump(*args, **kwargs)
        dumped["allocation"] = self.allocation
        return dumped


class BusinessCommercialInvoiceExecuteRequest(BaseModel):
    shipment_id: str
    invoice_number_prefix: str
    total_freight: Decimal
    currency: str = "USD"
    container_no: str | None = None
    consignee: str | None = None
    customer_id: str | None = None
    customer_name: str | None = None
    order_no: str | None = None
    customer_merge_key: str | None = None
    mark: str | None = None
    mark_image_url: str | None = None
    paid_amount: Decimal | None = None
    paid_currency: str | None = None
    destination_port: str | None = None
    invoice_date: str | None = None
    route: str | None = None
    manual_confirmation: BusinessManualConfirmation
    requested_by_account_id: str = "ops-1"
    now: str
    version_number: int = 1
    include_content_base64: bool = False


class BusinessCommercialInvoiceExecuteResult(BaseModel):
    shipment_id: str
    manual_review_evidence_ids: list[str]
    freight_allocation: PersistedCustomerFreightAllocationResult
    invoice_sets: list[PersistedInvoiceSetResult]
    packing_details: list[PersistedPackingDetailResult]
    invoice_workbooks: list[PersistedDocumentGenerationResult]
    total_packing_list: PersistedDocumentGenerationResult


class BusinessCommercialInvoiceFileListRequest(BaseModel):
    shipment_id: str
    include_content_base64: bool = True


class BusinessGeneratedFileListItem(BaseModel):
    generated_file_id: str
    generated_file: dict[str, Any]
    content_base64: str | None = None


class BusinessCommercialInvoiceFileListResult(BaseModel):
    shipment_id: str
    files: list[BusinessGeneratedFileListItem]


class BusinessOfficialExportExecuteRequest(BaseModel):
    shipment_id: str
    manual_confirmation: BusinessManualConfirmation
    requested_by_account_id: str = "ops-1"
    now: str
    version_number: int = 1
    include_content_base64: bool = False


class BusinessOfficialExportExecuteResult(BaseModel):
    shipment_id: str
    manual_review_evidence_id: str
    official_export_zip: PersistedDocumentGenerationResult


class BusinessValidationPreviewRequest(BaseModel):
    purchase_order_id: str | None = None
    shipment_id: str | None = None


class BusinessValidationIssue(BaseModel):
    step: str
    message: str
    object_id: str | None = None
    next_action: str


class BusinessValidationCheck(BaseModel):
    step: str
    status: Literal["pass", "warning", "error"]
    message: str
    count: int = 0
    next_action: str | None = None


class BusinessValidationPreviewResult(BaseModel):
    status: Literal["ready", "needs_attention"]
    purchase_order_id: str | None = None
    shipment_id: str | None = None
    checks: list[BusinessValidationCheck]
    errors: list[BusinessValidationIssue]
    warnings: list[BusinessValidationIssue]
    next_actions: list[str]


def preview_business_flow_validation(
    payload: BusinessValidationPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
) -> BusinessValidationPreviewResult:
    if not payload.purchase_order_id and not payload.shipment_id:
        raise BusinessWorkflowError("请至少提供采购订单 ID 或出货批次 ID")

    checks: list[BusinessValidationCheck] = []
    errors: list[BusinessValidationIssue] = []
    warnings: list[BusinessValidationIssue] = []
    purchase_order_id = payload.purchase_order_id
    shipment_id = payload.shipment_id

    with session_factory() as session:
        if purchase_order_id:
            _validate_purchase_order_flow(
                session=session,
                purchase_order_id=purchase_order_id,
                checks=checks,
                errors=errors,
            )
            if shipment_id is None:
                shipment_id = _shipment_id_from_purchase_order(session, purchase_order_id)

        if shipment_id:
            _validate_shipment_flow(
                session=session,
                shipment_id=shipment_id,
                checks=checks,
                errors=errors,
                warnings=warnings,
            )

    next_actions = _validation_next_actions(errors, warnings)
    return BusinessValidationPreviewResult(
        status="ready" if not errors else "needs_attention",
        purchase_order_id=purchase_order_id,
        shipment_id=shipment_id,
        checks=checks,
        errors=errors,
        warnings=warnings,
        next_actions=next_actions,
    )


def execute_business_attachment(
    payload: BusinessAttachmentExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
) -> BusinessAttachmentExecuteResult:
    _require_confirmed(payload.manual_confirmation)
    contract_id = _ensure_purchase_order_contract(payload.purchase_order_id, session_factory=session_factory)
    preview = _purchase_order_attachment_context(
        payload.purchase_order_id,
        document_number=payload.document_number,
        supplier_name=payload.supplier_name,
        special_terms=payload.special_terms,
        session_factory=session_factory,
    )
    evidence = _create_manual_evidence(
        session_factory=session_factory,
        confirmation=payload.manual_confirmation,
        gate_id="customer-visible-documents",
        object_type="contract",
        object_id=contract_id,
        checkpoint_ids=[
            "template-selection",
            "special-appendix-terms",
            "customer-visible-wording",
            "rendered-layout",
            "final-generated-file",
        ],
        preview_reference={
            "purchase_order_id": payload.purchase_order_id,
            "document_number": payload.document_number,
        },
        review_context={"business_step": "合同附页", "purchase_order_id": payload.purchase_order_id},
        now=payload.now,
        evidence_prefix="manual-review-business-attachment",
    )
    generated = execute_supplier_attachment_for_contract(
        contract=_contract_from_purchase_order_context(contract_id, preview),
        attachment=_attachment_input_from_context(contract_id, preview),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        actor=_ops_actor(),
        requested_by_account_id=payload.requested_by_account_id,
        now=payload.now,
        version_number=payload.version_number,
        manual_review_evidence_id=evidence.evidence_id,
        document_job_id=BUSINESS_IDS.document_job("attachment"),
        generated_file_id=BUSINESS_IDS.generated_file("attachment"),
        storage_object_id=BUSINESS_IDS.storage_object("attachment"),
        audit_record_id=BUSINESS_IDS.audit("attachment"),
        notification_event_id=BUSINESS_IDS.notification("attachment"),
        include_content_base64=payload.include_content_base64,
    )
    return BusinessAttachmentExecuteResult(
        purchase_order_id=payload.purchase_order_id,
        contract_id=contract_id,
        document_number=payload.document_number,
        manual_review_evidence_id=evidence.evidence_id,
        generated_file=generated.generated_file.model_dump(mode="json"),
        document_job=generated.document_job,
        audit_record_id=generated.audit_record_id,
        storage_object_id=generated.storage_object_id,
        notification_event_id=generated.notification_event_id,
        content_base64=generated.content_base64,
    )


def execute_business_shipment_allocation(
    payload: BusinessShipmentAllocationExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> BusinessShipmentAllocationExecuteResult:
    _require_confirmed(payload.manual_confirmation)
    actual_groups = _line_actuals_by_purchase_order(payload, session_factory=session_factory)
    _validate_deleted_product_actuals(actual_groups, session_factory=session_factory)
    shipment_evidence = _create_manual_evidence(
        session_factory=session_factory,
        confirmation=payload.manual_confirmation,
        gate_id="customer-visible-documents",
        object_type="shipment",
        object_id=payload.shipment_id,
        checkpoint_ids=["customer-visible-wording"],
        preview_reference={"shipment_id": payload.shipment_id, "purchase_order_id": payload.purchase_order_id},
        review_context={"business_step": "出货配货", "action": "actual allocation"},
        now=payload.now,
        evidence_prefix="manual-review-business-shipment",
    )
    detail_results: list[DetailMaterializationResult] = []
    manual_review_evidence_ids: list[str] = [shipment_evidence.evidence_id]
    contract_ids: list[str] = []
    allocations: list[PersistedShipmentAllocationResult] = []

    for purchase_order_id, line_actuals in actual_groups.items():
        contract_id = _ensure_purchase_order_contract(purchase_order_id, session_factory=session_factory)
        contract_ids.append(contract_id)
        detail_evidence = _create_manual_evidence(
            session_factory=session_factory,
            confirmation=payload.manual_confirmation,
            gate_id="customer-visible-documents",
            object_type="contract",
            object_id=contract_id,
            checkpoint_ids=["customer-visible-wording"],
            preview_reference={"purchase_order_id": purchase_order_id},
            review_context={"business_step": "出货配货", "action": "materialize details"},
            now=payload.now,
            evidence_prefix="manual-review-business-details",
        )
        manual_review_evidence_ids.append(detail_evidence.evidence_id)
        detail_ids = _detail_ids_by_contract_item_id(contract_id, session_factory=session_factory)
        detail_result = execute_details_materialization_for_contract(
            contract_id=contract_id,
            session_factory=session_factory,
            actor=_ops_actor(),
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=detail_evidence.evidence_id,
            detail_ids_by_contract_item_id=detail_ids,
            audit_record_id=BUSINESS_IDS.audit("details"),
        )
        detail_results.append(detail_result)
        actuals_by_item_no = _actuals_by_item_no(payload, detail_result, line_actuals=line_actuals)
        for detail in detail_result.details:
            actual = actuals_by_item_no.get(detail.item_no)
            if actual is None:
                continue
            allocations.append(
                execute_shipment_allocation(
                    detail_id=detail.id,
                    packing_scheme_id=_packing_scheme_id_for_detail(detail),
                    shipment_id=payload.shipment_id,
                    shipment_no=payload.shipment_no,
                    invoice_no=payload.invoice_no,
                    container_no=payload.container_no,
                    total_freight=payload.total_freight,
                    freight_currency=payload.freight_currency,
                    consignee=payload.consignee,
                    shipped_at=payload.shipped_at,
                    actual_quantity=actual.actual_quantity,
                    actual_cartons=actual.actual_cartons,
                    final_quantity_override=(
                        _quantity4(actual.actual_quantity)
                        if _has_explicit_quantity_and_cartons(actual)
                        else None
                    ),
                    final_cartons_override=(
                        _quantity4(actual.actual_cartons)
                        if _has_explicit_quantity_and_cartons(actual)
                        else None
                    ),
                    gross_weight_override=_quantity4(actual.gross_weight_override),
                    net_weight_override=_quantity4(actual.net_weight_override),
                    cbm_override=_quantity6(actual.cbm_override),
                    session_factory=session_factory,
                    actor=_ops_actor(),
                    requested_by_account_id=payload.requested_by_account_id,
                    now=payload.now,
                    manual_review_evidence_id=shipment_evidence.evidence_id,
                    allocation_id=BUSINESS_IDS.shipment_allocation(),
                    audit_record_id=BUSINESS_IDS.audit("allocation"),
                    remarks=f"业务工作台从采购订单 {purchase_order_id} 保存实际配货",
                )
            )
    if not detail_results:
        raise BusinessWorkflowError("没有可保存的出运明细")
    return BusinessShipmentAllocationExecuteResult(
        purchase_order_id=payload.purchase_order_id,
        contract_id=contract_ids[0],
        contract_ids=contract_ids,
        shipment_id=payload.shipment_id,
        detail_materialization=detail_results[0],
        manual_review_evidence_ids=manual_review_evidence_ids,
        allocations=allocations,
    )


def execute_business_commercial_invoice(
    payload: BusinessCommercialInvoiceExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
    recovery_days: int = 30,
) -> BusinessCommercialInvoiceExecuteResult:
    # This compatibility facade predates working/confirmed invoice batches.
    # A V2 shipment must use the versioned path so it cannot bypass its saved
    # customer input or regenerate an invoice from mutable master data.
    from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
    with session_scope(session_factory) as session:
        current_batch = session.scalar(select(InvoiceBatchRecord).where(InvoiceBatchRecord.shipment_id == payload.shipment_id))
        if current_batch and (current_batch.header_snapshot or {}).get("customer_identity_v2"):
            raise BusinessWorkflowError("本单使用固定客户资料版本，请通过发票目录确认并生成文件")
    _require_confirmed(payload.manual_confirmation)
    freight_rows = _freight_rows_from_shipment(payload.shipment_id, session_factory=session_factory)
    freight_preview = preview_cbm_freight_allocation(
        CbmFreightAllocationPreviewRequest(
            shipment_id=payload.shipment_id,
            total_freight=payload.total_freight,
            currency=payload.currency,
            rows=freight_rows,
        )
    )
    if not freight_preview.can_execute:
        raise BusinessWorkflowError("; ".join(freight_preview.blockers))
    freight_evidence = _create_manual_evidence(
        session_factory=session_factory,
        confirmation=payload.manual_confirmation,
        gate_id="customer-visible-documents",
        object_type="shipment",
        object_id=payload.shipment_id,
        checkpoint_ids=["customer-visible-wording"],
        preview_reference={"shipment_id": payload.shipment_id, "total_freight": str(payload.total_freight)},
        review_context={
            "business_step": "商业发票",
            "action": "freight allocation",
            "ledger_defaults": _commercial_invoice_payload_ledger_defaults(payload),
        },
        now=payload.now,
        evidence_prefix="manual-review-business-freight",
    )
    freight_result = execute_customer_freight_allocations(
        shipment_id=payload.shipment_id,
        rows=[
            CustomerAllocationInput(
                customer_id=row.customer_id,
                contract_ids=row.contract_ids,
                package_count=row.package_count,
                cbm=row.cbm,
                space=row.space,
                freight_allocation=row.freight_allocation,
                confirmed=True,
                remarks="业务工作台按 CBM 自动分摊运费，人工已确认。",
            )
            for row in freight_preview.rows
        ],
        session_factory=session_factory,
        actor=_ops_actor(),
        requested_by_account_id=payload.requested_by_account_id,
        now=payload.now,
        manual_review_evidence_id=freight_evidence.evidence_id,
        audit_record_id=BUSINESS_IDS.audit("freight"),
    )

    evidence_ids = [freight_evidence.evidence_id]
    invoice_sets: list[PersistedInvoiceSetResult] = []
    packing_details: list[PersistedPackingDetailResult] = []
    invoice_workbooks: list[PersistedDocumentGenerationResult] = []
    invoice_groups = _invoice_groups(payload.shipment_id, session_factory=session_factory)
    for index, group in enumerate(invoice_groups, start=1):
        invoice_number = _invoice_number(payload.invoice_number_prefix, index=index, total=len(invoice_groups))
        invoice_set_id = _stable_id(
            "invoice-set",
            f"{payload.shipment_id}:{group['customer_id']}:{','.join(group['contract_ids'])}",
        )
        invoice_evidence = _create_manual_evidence(
            session_factory=session_factory,
            confirmation=payload.manual_confirmation,
            gate_id="customer-visible-documents",
            object_type="invoice_set",
            object_id=invoice_set_id,
            checkpoint_ids=["customer-visible-wording"],
            preview_reference={"shipment_id": payload.shipment_id, "invoice_number": invoice_number},
            review_context={"business_step": "商业发票", "action": "invoice set"},
            now=payload.now,
            evidence_prefix="manual-review-business-invoice",
        )
        invoice_sets.append(
            execute_invoice_set_creation(
                invoice_set_id=invoice_set_id,
                invoice_number=invoice_number,
                shipment_id=payload.shipment_id,
                contract_id=str(group["contract_id"]),
                contract_ids=list(group["contract_ids"]),
                order_numbers=list(group["order_numbers"]),
                document_invoice_number=payload.invoice_number_prefix,
                customer_id=str(group["customer_id"]),
                header=InvoiceHeader(
                    invoice_date=payload.invoice_date or payload.now[:10],
                    currency=payload.currency,
                    trade_terms=str(group["trade_terms"]),
                    port=str(group["port"]),
                    route=payload.route,
                    container_no=payload.container_no or (str(group["container_no"]) if group["container_no"] else None),
                ),
                session_factory=session_factory,
                actor=_ops_actor(),
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                manual_review_evidence_id=invoice_evidence.evidence_id,
                audit_record_id=BUSINESS_IDS.audit("invoice-set"),
            )
        )
        evidence_ids.append(invoice_evidence.evidence_id)

        packing_evidence = _create_manual_evidence(
            session_factory=session_factory,
            confirmation=payload.manual_confirmation,
            gate_id="packing-details-final-layout",
            object_type="invoice_set",
            object_id=invoice_set_id,
            checkpoint_ids=["rendered-layout", "final-generated-file"],
            preview_reference={"invoice_set_id": invoice_set_id, "invoice_number": invoice_number},
            review_context={"business_step": "商业发票", "action": "packing details"},
            now=payload.now,
            evidence_prefix="manual-review-business-packing",
        )
        packing_details.append(
            execute_packing_detail_replacement(
                invoice_set_id=invoice_set_id,
                file_name=f"{invoice_set_id}-Packing Details.xlsx",
                content=f"Packing Details for {invoice_number}".encode("utf-8"),
                session_factory=session_factory,
                storage=storage,
                file_service=file_service,
                actor=_ops_actor(),
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                manual_review_evidence_id=packing_evidence.evidence_id,
                audit_record_id=BUSINESS_IDS.audit("packing"),
                reason="业务工作台生成商业发票前的 Packing Details 人工确认文件。",
                recovery_days=recovery_days,
            )
        )
        evidence_ids.append(packing_evidence.evidence_id)

        workbook_evidence = _create_manual_evidence(
            session_factory=session_factory,
            confirmation=payload.manual_confirmation,
            gate_id="customer-visible-documents",
            object_type="invoice_set",
            object_id=invoice_set_id,
            checkpoint_ids=["template-selection", "customer-visible-wording", "rendered-layout", "final-generated-file"],
            preview_reference={"invoice_set_id": invoice_set_id, "invoice_number": invoice_number},
            review_context={"business_step": "商业发票", "action": "invoice workbook"},
            now=payload.now,
            evidence_prefix="manual-review-business-workbook",
        )
        invoice_workbooks.append(
            execute_persisted_invoice_workbook_for_invoice_set(
                invoice_set_id=invoice_set_id,
                session_factory=session_factory,
                storage=storage,
                file_service=file_service,
                actor=_ops_actor(),
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                version_number=_next_generated_file_version(
                    session_factory=session_factory,
                    output_kind="invoice_xlsx",
                    object_type="invoice_set",
                    object_id=invoice_set_id,
                    requested_version=payload.version_number,
                ),
                manual_review_evidence_id=workbook_evidence.evidence_id,
                document_job_id=BUSINESS_IDS.document_job("invoice-workbook"),
                generated_file_id=BUSINESS_IDS.generated_file("invoice-workbook"),
                storage_object_id=BUSINESS_IDS.storage_object("invoice-workbook"),
                audit_record_id=BUSINESS_IDS.audit("invoice-workbook"),
                notification_event_id=BUSINESS_IDS.notification("invoice-workbook"),
                include_content_base64=payload.include_content_base64,
            )
        )
        evidence_ids.append(workbook_evidence.evidence_id)

    total_packing_evidence = _create_manual_evidence(
        session_factory=session_factory,
        confirmation=payload.manual_confirmation,
        gate_id="customer-visible-documents",
        object_type="shipment",
        object_id=payload.shipment_id,
        checkpoint_ids=["template-selection", "customer-visible-wording", "rendered-layout", "final-generated-file"],
        preview_reference={"shipment_id": payload.shipment_id, "invoice_number": payload.invoice_number_prefix},
        review_context={"business_step": "商业发票", "action": "total packing list"},
        now=payload.now,
        evidence_prefix="manual-review-business-total-pl",
    )
    total_packing_list = execute_persisted_total_packing_list_for_shipment(
        shipment_id=payload.shipment_id,
        invoice_number=payload.invoice_number_prefix,
        invoice_date=payload.invoice_date or payload.now[:10],
        currency=payload.currency,
        container_no=payload.container_no,
        consignee=payload.consignee,
        invoice_set_ids=[invoice_set.invoice_set_id for invoice_set in invoice_sets],
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        actor=_ops_actor(),
        requested_by_account_id=payload.requested_by_account_id,
        now=payload.now,
        version_number=_next_generated_file_version(
            session_factory=session_factory,
            output_kind="total_packing_list_xlsx",
            object_type="shipment",
            object_id=payload.shipment_id,
            requested_version=payload.version_number,
        ),
        manual_review_evidence_id=total_packing_evidence.evidence_id,
        document_job_id=BUSINESS_IDS.document_job("total-pl"),
        generated_file_id=BUSINESS_IDS.generated_file("total-pl"),
        storage_object_id=BUSINESS_IDS.storage_object("total-pl"),
        audit_record_id=BUSINESS_IDS.audit("total-pl"),
        notification_event_id=BUSINESS_IDS.notification("total-pl"),
        include_content_base64=payload.include_content_base64,
    )
    evidence_ids.append(total_packing_evidence.evidence_id)

    return BusinessCommercialInvoiceExecuteResult(
        shipment_id=payload.shipment_id,
        manual_review_evidence_ids=evidence_ids,
        freight_allocation=freight_result,
        invoice_sets=invoice_sets,
        packing_details=packing_details,
        invoice_workbooks=invoice_workbooks,
        total_packing_list=total_packing_list,
    )


def list_business_commercial_invoice_files(
    payload: BusinessCommercialInvoiceFileListRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
) -> BusinessCommercialInvoiceFileListResult:
    with session_factory() as session:
        invoice_set_ids = [
            row.id
            for row in session.scalars(
                select(InvoiceSet).where(InvoiceSet.shipment_id == payload.shipment_id)
            ).all()
        ]
        invoice_files = []
        if invoice_set_ids:
            invoice_files = session.scalars(
                select(GeneratedFileRecord)
                .where(
                    GeneratedFileRecord.output_kind == "invoice_xlsx",
                    GeneratedFileRecord.object_type == "invoice_set",
                    GeneratedFileRecord.object_id.in_(invoice_set_ids),
                )
                .order_by(desc(GeneratedFileRecord.created_at), desc(GeneratedFileRecord.version_number))
            ).all()
        total_files = session.scalars(
            select(GeneratedFileRecord)
            .where(
                GeneratedFileRecord.output_kind == "total_packing_list_xlsx",
                GeneratedFileRecord.object_type == "shipment",
                GeneratedFileRecord.object_id == payload.shipment_id,
            )
            .order_by(desc(GeneratedFileRecord.created_at), desc(GeneratedFileRecord.version_number))
        ).all()
        records = [*invoice_files, *total_files]

        files: list[BusinessGeneratedFileListItem] = []
        for record in records:
            content_base64 = None
            if payload.include_content_base64:
                try:
                    if record.version_id:
                        with file_service.open_verified(session, record.version_id) as source:
                            content = source.read()
                    else:
                        content = storage.read_file(record.storage_path)
                    content_base64 = base64.b64encode(content).decode("ascii")
                except FileNotFoundError:
                    content_base64 = None
            files.append(
                BusinessGeneratedFileListItem(
                    generated_file_id=record.id,
                    generated_file=_generated_file_record_payload(record),
                    content_base64=content_base64,
                )
            )
    return BusinessCommercialInvoiceFileListResult(shipment_id=payload.shipment_id, files=files)


def execute_business_official_export(
    payload: BusinessOfficialExportExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
) -> BusinessOfficialExportExecuteResult:
    _require_confirmed(payload.manual_confirmation)
    evidence = _create_manual_evidence(
        session_factory=session_factory,
        confirmation=payload.manual_confirmation,
        gate_id="customer-visible-documents",
        object_type="shipment",
        object_id=payload.shipment_id,
        checkpoint_ids=["customer-visible-wording", "rendered-layout", "final-generated-file"],
        preview_reference={"shipment_id": payload.shipment_id, "version_number": payload.version_number},
        review_context={"business_step": "最终交付包", "action": "official export zip"},
        now=payload.now,
        evidence_prefix="manual-review-business-official-export",
    )
    official_export_zip = execute_persisted_official_export_zip(
        shipment_id=payload.shipment_id,
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        actor=_ops_actor(),
        requested_by_account_id=payload.requested_by_account_id,
        now=payload.now,
        version_number=payload.version_number,
        manual_review_evidence_id=evidence.evidence_id,
        document_job_id=BUSINESS_IDS.document_job("official-export"),
        generated_file_id=BUSINESS_IDS.generated_file("official-export"),
        storage_object_id=BUSINESS_IDS.storage_object("official-export"),
        audit_record_id=BUSINESS_IDS.audit("official-export"),
        notification_event_id=BUSINESS_IDS.notification("official-export"),
        include_content_base64=payload.include_content_base64,
    )
    return BusinessOfficialExportExecuteResult(
        shipment_id=payload.shipment_id,
        manual_review_evidence_id=evidence.evidence_id,
        official_export_zip=official_export_zip,
    )


def _validate_purchase_order_flow(
    *,
    session: Session,
    purchase_order_id: str,
    checks: list[BusinessValidationCheck],
    errors: list[BusinessValidationIssue],
) -> None:
    order = session.get(PurchaseOrderRecord, purchase_order_id)
    if order is None:
        raise LookupError(f"采购订单不存在：{purchase_order_id}")

    lines = _purchase_order_lines(session, purchase_order_id)
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="采购订单",
        ok=bool(lines),
        pass_message=f"采购订单已有 {len(lines)} 行产品明细",
        fail_message="采购订单没有产品明细，不能继续生成合同附页和出货清单",
        object_id=purchase_order_id,
        next_action="回到采购订单页面，从 PI 明细确认并保存采购订单。",
    )

    missing_factory = [line.item_no for line in lines if not _validation_line_text(line, "factory", "production_factory", "default_factory")]
    if missing_factory:
        _add_validation_issue(
            checks=checks,
            issues=errors,
            step="采购订单",
            message=f"{len(missing_factory)} 行没有生产工厂：{', '.join(missing_factory[:5])}",
            object_id=purchase_order_id,
            next_action="在采购订单密集表格中补齐生产工厂；同一产品下次会复用。",
        )
    else:
        checks.append(
            BusinessValidationCheck(
                step="采购订单",
                status="pass",
                message="每行产品都已维护生产工厂",
                count=len(lines),
            )
        )

    missing_purchase_price = [
        line.item_no
        for line in lines
        if _validation_line_text(
            line,
            "purchaseUnitPrice",
            "purchase_unit_price",
            "default_purchase_unit_price",
            "purchasePrice",
            "purchase_price",
        )
        in {"", "0", "0.0", "0.00", "0.0000"}
    ]
    if missing_purchase_price:
        _add_validation_issue(
            checks=checks,
            issues=errors,
            step="采购订单",
            message=f"{len(missing_purchase_price)} 行没有采购单价：{', '.join(missing_purchase_price[:5])}",
            object_id=purchase_order_id,
            next_action="在采购订单或产品维护弹窗中补齐采购单价；同一产品下次会复用。",
        )
    else:
        checks.append(
            BusinessValidationCheck(
                step="采购订单",
                status="pass",
                message="每行产品都已维护采购单价",
                count=len(lines),
            )
        )

    contract_id = _stable_id("contract", purchase_order_id)
    attachment_files = session.scalars(
        select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.purchase_order_id == purchase_order_id)
    ).all()
    generated_attachment_files = session.scalars(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_type == "contract",
            GeneratedFileRecord.object_id == contract_id,
            GeneratedFileRecord.output_kind.in_(("attachment_pdf", "attachment_docx")),
        )
    ).all()
    attachment_file_count = len(attachment_files) + len(generated_attachment_files)
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="合同附页",
        ok=attachment_file_count > 0,
        pass_message=f"已生成 {attachment_file_count} 个合同附页文件",
        fail_message="采购订单还没有生成合同附页文件",
        object_id=purchase_order_id,
        next_action="进入合同附页页面，审查后点击确认并生成全部合同附页。",
    )

    batches = session.scalars(
        select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.purchase_order_id == purchase_order_id)
    ).all()
    checks.append(
        BusinessValidationCheck(
            step="合同附页清单",
            status="pass" if batches else "warning",
            message=f"合同附页清单批次 {len(batches)} 个" if batches else "合同附页清单还没有批次记录",
            count=len(batches),
            next_action=None if batches else "合同附页生成成功后会自动写入清单；如果没有，请重新生成附页。",
        )
    )

    worklist_rows = session.scalars(
        select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.purchase_order_id == purchase_order_id)
    ).all()
    downstream_shipment_id = _shipment_id_from_purchase_order(session, purchase_order_id)
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="出货清单",
        ok=bool(worklist_rows) or downstream_shipment_id is not None,
        pass_message=(
            f"已生成 {len(worklist_rows)} 行出货清单"
            if worklist_rows
            else f"已保存出运明细 {downstream_shipment_id}，出货清单步骤已继续向下游流转"
        ),
        fail_message="合同附页生成后没有自动形成出货清单",
        object_id=purchase_order_id,
        next_action="重新生成合同附页，或检查该采购订单是否已写入合同附页清单。",
    )


def _validate_shipment_flow(
    *,
    session: Session,
    shipment_id: str,
    checks: list[BusinessValidationCheck],
    errors: list[BusinessValidationIssue],
    warnings: list[BusinessValidationIssue],
) -> None:
    shipment = session.get(ShipmentRecord, shipment_id)
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="出运明细",
        ok=shipment is not None,
        pass_message="出货批次已经保存",
        fail_message=f"出货批次不存在：{shipment_id}",
        object_id=shipment_id,
        next_action="在出货配货页面勾选出货清单并保存出运明细。",
    )
    if shipment is None:
        return

    allocations = session.scalars(
        select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.shipment_id == shipment_id)
    ).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="出运明细",
        ok=bool(allocations),
        pass_message=f"已保存 {len(allocations)} 行实际出货明细",
        fail_message="出货批次还没有实际出货明细",
        object_id=shipment_id,
        next_action="在出运明细表格中维护实际数量、件数、毛重、净重和体积后保存。",
    )
    if not allocations:
        return

    customer_ids = {allocation.customer_id for allocation in allocations}
    freight_rows = session.scalars(
        select(CustomerFreightAllocationRecord).where(CustomerFreightAllocationRecord.shipment_id == shipment_id)
    ).all()
    confirmed_freight_rows = [row for row in freight_rows if row.confirmed]
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="运费分摊",
        ok=len(confirmed_freight_rows) == len(customer_ids),
        pass_message=f"已按 {len(confirmed_freight_rows)} 个客户确认运费分摊",
        fail_message=f"运费分摊未覆盖全部客户：需要 {len(customer_ids)} 个，当前 {len(confirmed_freight_rows)} 个",
        object_id=shipment_id,
        next_action="进入商业发票页面，维护总运费后生成商业发票，系统会按体积分摊。",
    )

    invoice_sets = session.scalars(select(InvoiceSet).where(InvoiceSet.shipment_id == shipment_id)).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="商业发票",
        ok=bool(invoice_sets),
        pass_message=f"已生成 {len(invoice_sets)} 个客户发票集合",
        fail_message="还没有按客户生成商业发票",
        object_id=shipment_id,
        next_action="进入商业发票页面，按本次出货生成商业发票和客户 Packing List。",
    )
    if not invoice_sets:
        return

    invoice_set_ids = [invoice_set.id for invoice_set in invoice_sets]
    packing_details = session.scalars(
        select(PackingDetailFileRecord).where(PackingDetailFileRecord.invoice_set_id.in_(invoice_set_ids))
    ).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="客户 Packing List",
        ok=len(packing_details) == len(invoice_sets),
        pass_message=f"已生成 {len(packing_details)} 个客户 Packing List",
        fail_message=f"客户 Packing List 不完整：需要 {len(invoice_sets)} 个，当前 {len(packing_details)} 个",
        object_id=shipment_id,
        next_action="重新生成商业发票，确保每个客户都有对应 Packing List。",
    )

    invoice_workbooks = session.scalars(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_type == "invoice_set",
            GeneratedFileRecord.object_id.in_(invoice_set_ids),
            GeneratedFileRecord.output_kind == "invoice_xlsx",
        )
    ).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="商业发票文件",
        ok=len(invoice_workbooks) == len(invoice_sets),
        pass_message=f"已生成 {len(invoice_workbooks)} 个商业发票文件",
        fail_message=f"商业发票文件不完整：需要 {len(invoice_sets)} 个，当前 {len(invoice_workbooks)} 个",
        object_id=shipment_id,
        next_action="重新生成商业发票，确认文件清单中每个客户都有下载项。",
    )

    total_packing_lists = session.scalars(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_type == "shipment",
            GeneratedFileRecord.object_id == shipment_id,
            GeneratedFileRecord.output_kind == "total_packing_list_xlsx",
        )
    ).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="总 Packing List",
        ok=bool(total_packing_lists),
        pass_message="已生成总 Packing List",
        fail_message="还没有生成总 Packing List",
        object_id=shipment_id,
        next_action="重新生成商业发票，总 Packing List 会随客户发票一起生成。",
    )

    official_exports = session.scalars(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_type == "shipment",
            GeneratedFileRecord.object_id == shipment_id,
            GeneratedFileRecord.output_kind == "official_export_zip",
        )
    ).all()
    _add_validation_check(
        checks=checks,
        issues=errors,
        step="文件清单下载",
        ok=bool(official_exports),
        pass_message="最终交付包已生成",
        fail_message="最终交付包还没有生成",
        object_id=shipment_id,
        next_action="在商业发票页面点击生成最终交付包，确认可以下载全部文件。",
    )

    if len(customer_ids) > 1 and len(invoice_sets) < len(customer_ids):
        _add_validation_issue(
            checks=checks,
            issues=warnings,
            step="商业发票",
            message="本次出货包含多个客户，但发票集合数量少于客户数量",
            object_id=shipment_id,
            next_action="检查客户合并键是否正确；同客户多 ORDER NO 应合并，不同客户不应合并。",
            status="warning",
        )


def _add_validation_check(
    *,
    checks: list[BusinessValidationCheck],
    issues: list[BusinessValidationIssue],
    step: str,
    ok: bool,
    pass_message: str,
    fail_message: str,
    object_id: str,
    next_action: str,
) -> None:
    checks.append(
        BusinessValidationCheck(
            step=step,
            status="pass" if ok else "error",
            message=pass_message if ok else fail_message,
            count=1 if ok else 0,
            next_action=None if ok else next_action,
        )
    )
    if not ok:
        issues.append(
            BusinessValidationIssue(
                step=step,
                message=fail_message,
                object_id=object_id,
                next_action=next_action,
            )
        )


def _add_validation_issue(
    *,
    checks: list[BusinessValidationCheck],
    issues: list[BusinessValidationIssue],
    step: str,
    message: str,
    object_id: str,
    next_action: str,
    status: Literal["warning", "error"] = "error",
) -> None:
    checks.append(
        BusinessValidationCheck(
            step=step,
            status=status,
            message=message,
            count=0,
            next_action=next_action,
        )
    )
    issues.append(
        BusinessValidationIssue(
            step=step,
            message=message,
            object_id=object_id,
            next_action=next_action,
        )
    )


def _validation_next_actions(
    errors: list[BusinessValidationIssue],
    warnings: list[BusinessValidationIssue],
) -> list[str]:
    seen: set[str] = set()
    actions: list[str] = []
    for issue in [*errors, *warnings]:
        if issue.next_action not in seen:
            seen.add(issue.next_action)
            actions.append(issue.next_action)
    return actions


def _validation_line_text(line: PurchaseOrderLineRecord, *keys: str) -> str:
    value = _snapshot_lookup(line.snapshot or {}, *keys)
    return str(value).strip() if value is not None else ""


def _shipment_id_from_purchase_order(session: Session, purchase_order_id: str) -> str | None:
    contract_id = _stable_id("contract", purchase_order_id)
    allocation = session.scalars(
        select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.contract_id == contract_id)
    ).first()
    return allocation.shipment_id if allocation is not None else None


def _require_confirmed(confirmation: BusinessManualConfirmation) -> None:
    if not confirmation.confirmed:
        raise BusinessWorkflowError("人工确认完成后才能正式执行")


def _create_manual_evidence(
    *,
    session_factory: sessionmaker[Session],
    confirmation: BusinessManualConfirmation,
    gate_id: str,
    object_type: str,
    object_id: str,
    checkpoint_ids: list[str],
    preview_reference: dict[str, Any],
    review_context: dict[str, Any],
    now: str,
    evidence_prefix: str,
) -> ManualReviewEvidenceResult:
    return execute_manual_review_evidence(
        ManualReviewEvidenceSubmitRequest(
            gate_id=gate_id,
            object_type=object_type,
            object_id=object_id,
            preview_reference=preview_reference,
            review_context={
                **review_context,
                "manual_review_checkpoints": [
                    {
                        "id": checkpoint_id,
                        "status": "confirmed",
                        "preview_reference": preview_reference,
                        "adjustment_notes": confirmation.adjustment_notes,
                        "confirmed": True,
                    }
                    for checkpoint_id in checkpoint_ids
                ],
            },
            review_checkpoints=[
                ManualReviewCheckpointEvidence(
                    id=checkpoint_id,
                    preview_reference=preview_reference,
                    adjustment_notes=confirmation.adjustment_notes,
                    confirmed=True,
                )
                for checkpoint_id in checkpoint_ids
            ],
            adjustment_notes=confirmation.adjustment_notes,
            confirmed=True,
            confirmed_by_account_id=confirmation.confirmed_by_account_id,
            confirmed_at=confirmation.confirmed_at,
            now=now,
            evidence_id=BUSINESS_IDS.manual_review_evidence(evidence_prefix),
            audit_record_id=BUSINESS_IDS.manual_review_audit(evidence_prefix),
        ),
        session_factory=session_factory,
    )


def _commercial_invoice_payload_ledger_defaults(payload: BusinessCommercialInvoiceExecuteRequest) -> dict[str, str]:
    return _clean_ledger_defaults(
        {
            "customer_id": payload.customer_id,
            "customer_name": payload.customer_name,
            "order_no": payload.order_no,
            "customer_merge_key": payload.customer_merge_key,
            "consignee": payload.consignee,
            "mark": payload.mark,
            "mark_image_url": payload.mark_image_url,
            "paid_amount": str(payload.paid_amount) if payload.paid_amount is not None else None,
            "paid_currency": payload.paid_currency,
            "destination_port": payload.destination_port,
        }
    )


def _next_generated_file_version(
    *,
    session_factory: sessionmaker[Session],
    output_kind: str,
    object_type: str,
    object_id: str,
    requested_version: int,
) -> int:
    with session_factory() as session:
        latest = session.scalar(
            select(GeneratedFileRecord.version_number)
            .where(
                GeneratedFileRecord.output_kind == output_kind,
                GeneratedFileRecord.object_type == object_type,
                GeneratedFileRecord.object_id == object_id,
            )
            .order_by(desc(GeneratedFileRecord.version_number))
            .limit(1)
        )
    if latest is None:
        return requested_version
    return max(requested_version, int(latest) + 1)


def _generated_file_record_payload(record: GeneratedFileRecord) -> dict[str, Any]:
    return {
        "output_kind": record.output_kind,
        "object_type": record.object_type,
        "object_id": record.object_id,
        "version_number": record.version_number,
        "file_name": record.file_name,
        "storage_path": record.storage_path,
        "mime_type": record.mime_type,
        "file_size": record.file_size,
        "file_hash": record.file_hash,
        "document_job_id": record.document_job_id,
        "snapshot": record.snapshot or {},
        "created_by_account_id": record.created_by_account_id,
        "created_at": record.created_at,
    }


def _purchase_order_ledger_defaults(order: PurchaseOrderRecord) -> dict[str, str]:
    snapshot = order.snapshot or {}
    defaults: dict[str, str] = {}
    existing = _snapshot_lookup(snapshot, "ledger_defaults")
    if isinstance(existing, dict):
        defaults.update(_clean_ledger_defaults(existing))
    aliases = {
        "order_no": ("order_no", "orderNo"),
        "customer_merge_key": ("customer_merge_key", "customerMergeKey"),
        "customer_id": ("customer_id", "customerId"),
        "customer_name": ("customer_name", "customerName"),
        "customer_address": ("customer_address", "customerAddress"),
        "customer_phone": ("customer_phone", "customerPhone"),
        "consignee": ("consignee",),
        "mark": ("mark", "mark_text", "markText"),
        "mark_image_url": ("mark_image_url", "markImageUrl"),
        "mark_image_path": ("mark_image_path", "markImagePath"),
        "trade_terms": ("trade_terms", "tradeTerms"),
        "payment_terms": ("payment_terms", "paymentTerms"),
        "shipment": ("shipment",),
        "destination_port": ("destination_port", "destinationPort"),
        "paid_amount": ("paid_amount", "paidAmount"),
        "paid_currency": ("paid_currency", "paidCurrency"),
    }
    for canonical, keys in aliases.items():
        for key in keys:
            value = _snapshot_lookup(snapshot, key)
            if value is not None and str(value).strip():
                defaults[canonical] = str(value).strip()
                break
    defaults.setdefault("customer_id", order.customer_id)
    if order.customer_name:
        defaults.setdefault("customer_name", order.customer_name)
    defaults.setdefault("trade_terms", order.trade_terms)
    defaults.setdefault("payment_terms", order.payment_terms)
    if not defaults.get("order_no"):
        defaults["order_no"] = order.purchase_order_no
    if not defaults.get("mark_image_path") and defaults.get("mark_image_url"):
        defaults["mark_image_path"] = defaults["mark_image_url"]
    return _clean_ledger_defaults(defaults)


def _clean_ledger_defaults(values: dict[Any, Any]) -> dict[str, str]:
    return {
        str(key): str(value).strip()
        for key, value in values.items()
        if value is not None and str(value).strip()
    }


def _snapshot_lookup(value: Any, *keys: str) -> Any:
    if isinstance(value, dict):
        for key in keys:
            if key in value:
                return value[key]
        for nested in value.values():
            found = _snapshot_lookup(nested, *keys)
            if found is not None:
                return found
    if isinstance(value, list):
        for nested in value:
            found = _snapshot_lookup(nested, *keys)
            if found is not None:
                return found
    return None


def _ensure_purchase_order_contract(purchase_order_id: str, *, session_factory: sessionmaker[Session]) -> str:
    with session_scope(session_factory) as session:
        order = session.get(PurchaseOrderRecord, purchase_order_id)
        if order is None:
            raise BusinessWorkflowError(f"采购订单 {purchase_order_id} 不存在")
        lines = _purchase_order_lines(session, purchase_order_id)
        if not lines:
            raise BusinessWorkflowError("采购订单没有产品行，不能继续执行")

        ledger_defaults = _purchase_order_ledger_defaults(order)
        order_numbers = [ledger_defaults.get("order_no") or order.purchase_order_no]
        inquiry_id = _stable_id("inquiry", purchase_order_id)
        quote_id = _stable_id("quote", order.source_pi_id or purchase_order_id)
        contract_id = _stable_id("contract", purchase_order_id)
        if session.get(Inquiry, inquiry_id) is None:
            session.add(
                Inquiry(
                    id=inquiry_id,
                    customer_id=order.customer_id,
                    created_by_account_id=None,
                    status="confirmed",
                    remarks="业务工作台从采购订单自动建立后续执行上下文。",
                    submitted_at=order.confirmed_at,
                )
            )
        if session.get(QuoteVersionRecord, quote_id) is None:
            session.add(
                QuoteVersionRecord(
                    id=quote_id,
                    inquiry_id=inquiry_id,
                    customer_id=order.customer_id,
                    version_number=1,
                    status="confirmed",
                    sent_at=order.confirmed_at,
                    customer_comment=None,
                    snapshot=order.snapshot,
                )
            )
        # The contract depends on this synthetic quote context; flush before later detail-level flushes.
        session.flush()
        if session.get(Contract, contract_id) is None:
            session.add(
                Contract(
                    id=contract_id,
                    customer_id=order.customer_id,
                    quote_version_id=quote_id,
                    status=ContractStatus.CUSTOMER_SIGNED.value,
                    delivery_date=order.delivery_date or "",
                    payment_terms=order.payment_terms,
                    trade_terms=order.trade_terms,
                    port=_port_from_trade_terms(order.trade_terms),
                    remarks="业务工作台从采购订单自动建立后续执行上下文。",
                    snapshot={
                        "contract_no": order.purchase_order_no,
                        "purchase_order_id": order.id,
                        "purchase_order_no": order.purchase_order_no,
                        "order_no": order_numbers[0],
                        "order_numbers": order_numbers,
                        "source_pi_id": order.source_pi_id,
                        "ledger_defaults": ledger_defaults,
                        "items": [
                            {
                                "contract_item_id": _contract_item_id(line.id),
                                "product_id": line.product_id,
                                "item_no": line.item_no,
                                "quantity": str(line.quantity),
                                "unit": line.unit,
                                "snapshot": line.snapshot,
                            }
                            for line in lines
                        ],
                    },
                )
            )
        for line in lines:
            contract_item_id = _contract_item_id(line.id)
            packing_scheme_id = _ensure_packing_scheme(session, line)
            item_snapshot = {
                **(line.snapshot or {}),
                "product_name": line.product_name,
                "packing": line.packing,
                "contract_item_id": contract_item_id,
                "purchase_order_line_id": line.id,
                "packing_scheme_id": packing_scheme_id,
                "ledger_defaults": ledger_defaults,
            }
            contract_item = session.get(ContractItem, contract_item_id)
            if contract_item is None:
                session.add(
                    ContractItem(
                        id=contract_item_id,
                        contract_id=contract_id,
                        product_id=line.product_id,
                        item_no=line.item_no,
                        quantity=line.quantity,
                        unit=line.unit,
                        unit_price=line.unit_price,
                        currency=line.currency,
                        snapshot=item_snapshot,
                    )
                )
            else:
                contract_item.product_id = line.product_id
                contract_item.snapshot = {**(contract_item.snapshot or {}), **item_snapshot}
        return contract_id


def _purchase_order_lines(session: Session, purchase_order_id: str) -> list[PurchaseOrderLineRecord]:
    return list(
        session.scalars(
            select(PurchaseOrderLineRecord)
            .where(PurchaseOrderLineRecord.purchase_order_id == purchase_order_id)
            .order_by(PurchaseOrderLineRecord.id)
        )
    )


def _purchase_order_attachment_context(
    purchase_order_id: str,
    *,
    document_number: str,
    supplier_name: str,
    special_terms: list[str],
    session_factory: sessionmaker[Session],
) -> dict[str, Any]:
    with session_factory() as session:
        order = session.get(PurchaseOrderRecord, purchase_order_id)
        if order is None:
            raise BusinessWorkflowError(f"采购订单 {purchase_order_id} 不存在")
        lines = _purchase_order_lines(session, purchase_order_id)
        return {
            "order": order,
            "lines": lines,
            "document_number": document_number,
            "supplier_name": supplier_name,
            "special_terms": special_terms,
        }


def _contract_from_purchase_order_context(contract_id: str, context: dict[str, Any]) -> CustomerContract:
    order: PurchaseOrderRecord = context["order"]
    ledger_defaults = _purchase_order_ledger_defaults(order)
    order_no = ledger_defaults.get("order_no") or order.purchase_order_no
    return CustomerContract(
        id=contract_id,
        customer_id=order.customer_id,
        quote_version_id=_stable_id("quote", order.source_pi_id or order.id),
        status=ContractStatus.CUSTOMER_SIGNED,
        delivery_date=order.delivery_date or "",
        payment_terms=order.payment_terms,
        trade_terms=order.trade_terms,
        port=_port_from_trade_terms(order.trade_terms),
        remarks=order.remarks,
        snapshot={
            "contract_no": context["document_number"],
            "purchase_order_id": order.id,
            "purchase_order_no": order.purchase_order_no,
            "order_no": order_no,
            "order_numbers": [order_no],
            "ledger_defaults": ledger_defaults,
        },
    )


def _attachment_input_from_context(contract_id: str, context: dict[str, Any]) -> AttachmentDocumentInput:
    order: PurchaseOrderRecord = context["order"]
    lines: list[PurchaseOrderLineRecord] = context["lines"]
    return AttachmentDocumentInput(
        contract_id=contract_id,
        contract_no=context["document_number"],
        supplier_name=context["supplier_name"],
        customer_name=order.customer_name or order.customer_id,
        template_category="standard_items",
        signed_contract_required=False,
        generated_by_account_id="ops-1",
        items=[
            {
                "item_no": line.item_no,
                "product_id": line.product_id,
                "product_name": line.product_name or line.item_no,
                "specification": line.packing,
                "quantity": line.quantity,
                "unit": line.unit,
                "unit_price": line.unit_price,
                "packing": line.packing,
                "visible_remark": "；".join(context["special_terms"]),
            }
            for line in lines
        ],
    )


def _ensure_packing_scheme(session: Session, line: PurchaseOrderLineRecord) -> str:
    scheme_id = _packing_scheme_id_for_purchase_line(line)
    if session.get(PackingSchemeRecord, scheme_id) is not None:
        return scheme_id
    product = session.get(Product, line.product_id) if line.product_id else None
    source_product_deleted = _snapshot_lookup(line.snapshot or {}, "source_product_deleted") is True
    conversion_value = (
        product.outer_capacity
        if product and product.outer_capacity > 0
        else _positive_snapshot_decimal(line.snapshot, "outer_capacity", "conversion_value")
    )
    carton_volume = (
        product.outer_volume
        if product and product.outer_volume > 0
        else _positive_snapshot_decimal(line.snapshot, "outer_volume", "carton_volume")
    )
    carton_gross_weight = (
        product.outer_gross_weight
        if product and product.outer_gross_weight > 0
        else _positive_snapshot_decimal(line.snapshot, "outer_gross_weight", "carton_gross_weight")
    )
    carton_net_weight = (
        product.outer_net_weight
        if product and product.outer_net_weight > 0
        else _positive_snapshot_decimal(line.snapshot, "outer_net_weight", "carton_net_weight")
    )
    session.add(
        PackingSchemeRecord(
            id=scheme_id,
            product_id=line.product_id,
            customer_id=None,
            supplier_id=None,
            name="已删除产品历史配货参数" if source_product_deleted else "业务默认包装",
            is_product_default=not source_product_deleted,
            conversion_value=conversion_value,
            carton_unit="CTN",
            carton_length=Decimal("1"),
            carton_width=Decimal("1"),
            carton_height=Decimal("1"),
            carton_volume=carton_volume,
            carton_gross_weight=carton_gross_weight,
            carton_net_weight=carton_net_weight,
            is_active=True,
        )
    )
    session.flush()
    return scheme_id


def _positive_snapshot_decimal(snapshot: Any, *keys: str) -> Decimal:
    value = _snapshot_lookup(snapshot, *keys)
    try:
        parsed = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return Decimal("1")
    return parsed if parsed > 0 else Decimal("1")


def _quantity4(value: Decimal | None) -> Decimal | None:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if value is not None else None


def _quantity6(value: Decimal | None) -> Decimal | None:
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP) if value is not None else None


def _has_explicit_quantity_and_cartons(actual: BusinessShipmentLineActual) -> bool:
    return actual.actual_quantity is not None and actual.actual_cartons is not None


def _detail_ids_by_contract_item_id(contract_id: str, *, session_factory: sessionmaker[Session]) -> dict[str, str]:
    with session_factory() as session:
        items = session.scalars(select(ContractItem).where(ContractItem.contract_id == contract_id)).all()
        return {item.id: _stable_id("detail", item.id) for item in items}


def _line_actuals_by_purchase_order(
    payload: BusinessShipmentAllocationExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> dict[str, list[BusinessShipmentLineActual]]:
    if not payload.line_actuals:
        return {payload.purchase_order_id: []}

    row_ids = {
        actual.source_worklist_row_id.strip()
        for actual in payload.line_actuals
        if actual.source_worklist_row_id is not None and actual.source_worklist_row_id.strip()
    }
    row_purchase_order_ids: dict[str, str] = {}
    if row_ids:
        with session_factory() as session:
            rows = session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(row_ids))
            ).all()
            row_purchase_order_ids = {row.id: row.purchase_order_id for row in rows}
        missing_row_ids = sorted(row_ids - row_purchase_order_ids.keys())
        if missing_row_ids:
            raise BusinessWorkflowError(f"出货清单行不存在：{', '.join(missing_row_ids)}")

    grouped: dict[str, list[BusinessShipmentLineActual]] = {}
    for actual in payload.line_actuals:
        row_id = actual.source_worklist_row_id.strip() if actual.source_worklist_row_id else ""
        purchase_order_id = row_purchase_order_ids.get(row_id) or payload.purchase_order_id
        grouped.setdefault(purchase_order_id, []).append(actual)
    return grouped


def _validate_deleted_product_actuals(
    actual_groups: dict[str, list[BusinessShipmentLineActual]],
    *,
    session_factory: sessionmaker[Session],
) -> None:
    required_fields = (
        ("actual_quantity", "实际出货数量"),
        ("actual_cartons", "实际件数"),
        ("gross_weight_override", "实际毛重"),
        ("net_weight_override", "实际净重"),
        ("cbm_override", "实际体积"),
    )
    missing_labels: list[str] = []
    with session_factory() as session:
        row_ids = {
            actual.source_worklist_row_id.strip()
            for actuals in actual_groups.values()
            for actual in actuals
            if actual.source_worklist_row_id and actual.source_worklist_row_id.strip()
        }
        rows_by_id = {
            row.id: row
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(row_ids))
            ).all()
        } if row_ids else {}
        purchase_lines_by_order = {
            purchase_order_id: _purchase_order_lines(session, purchase_order_id)
            for purchase_order_id in actual_groups
        }
        for purchase_order_id, actuals in actual_groups.items():
            for actual in actuals:
                row_id = actual.source_worklist_row_id.strip() if actual.source_worklist_row_id else ""
                row = rows_by_id.get(row_id)
                row_deleted = bool(
                    row
                    and _snapshot_lookup(row.snapshot or {}, "source_product_deleted") is True
                )
                line_deleted = any(
                    line.item_no == actual.item_no
                    and _snapshot_lookup(line.snapshot or {}, "source_product_deleted") is True
                    for line in purchase_lines_by_order[purchase_order_id]
                )
                if not row_deleted and not line_deleted:
                    continue
                for field_name, label in required_fields:
                    value = getattr(actual, field_name)
                    if (value is None or value <= 0) and label not in missing_labels:
                        missing_labels.append(label)
    if missing_labels:
        raise BusinessWorkflowError("请先补充以下出货信息：" + "、".join(missing_labels))


def _actuals_by_item_no(
    payload: BusinessShipmentAllocationExecuteRequest,
    detail_result: DetailMaterializationResult,
    *,
    line_actuals: list[BusinessShipmentLineActual] | None = None,
) -> dict[str, BusinessShipmentLineActual]:
    detail_by_item_no = {detail.item_no: detail for detail in detail_result.details}
    actual_inputs = payload.line_actuals if line_actuals is None else line_actuals
    if actual_inputs:
        actuals: dict[str, BusinessShipmentLineActual] = {}
        for actual in actual_inputs:
            detail = detail_by_item_no.get(actual.item_no)
            if detail is None:
                raise BusinessWorkflowError(f"出运明细中货号 {actual.item_no} 不属于当前采购订单")
            if actual.item_no in actuals:
                raise BusinessWorkflowError(f"出运明细中货号 {actual.item_no} 重复，请合并后再保存")
            _validate_actual_quantity_limit(actual, detail)
            actuals[actual.item_no] = actual
        return actuals
    if len(detail_result.details) != 1:
        raise BusinessWorkflowError("多产品采购订单需要逐行填写实际出货数量或件数")
    detail = detail_result.details[0]
    if payload.actual_quantity is None and payload.actual_cartons is None:
        raise BusinessWorkflowError("请填写实际出货数量或实际件数")
    actual = BusinessShipmentLineActual(
        item_no=detail.item_no,
        actual_quantity=payload.actual_quantity,
        actual_cartons=payload.actual_cartons,
    )
    _validate_actual_quantity_limit(actual, detail)
    return {detail.item_no: actual}


def _validate_actual_quantity_limit(
    actual: BusinessShipmentLineActual,
    detail: Any,
) -> None:
    limit = actual.max_quantity if actual.max_quantity is not None else detail.planned_quantity
    if limit < Decimal("0"):
        raise BusinessWorkflowError(f"货号 {actual.item_no} 的可出数量不能为负数")
    if actual.actual_quantity is not None and actual.actual_quantity > limit:
        raise BusinessWorkflowError(
            f"货号 {actual.item_no} 本次出货数量 {actual.actual_quantity} 不能超过可出数量 {limit}"
        )


def _freight_rows_from_shipment(
    shipment_id: str,
    *,
    session_factory: sessionmaker[Session],
) -> list[CbmFreightAllocationRow]:
    groups: dict[str, dict[str, Any]] = {}
    with session_factory() as session:
        records = session.scalars(
            select(ShipmentAllocationRecord)
            .where(ShipmentAllocationRecord.shipment_id == shipment_id)
            .order_by(
                ShipmentAllocationRecord.customer_id,
                ShipmentAllocationRecord.contract_id,
                ShipmentAllocationRecord.item_no,
                ShipmentAllocationRecord.id,
            )
        ).all()
        if not records:
            raise BusinessWorkflowError(f"出货批次 {shipment_id} 没有已保存的配货记录")
        for record in records:
            key = record.customer_id
            group = groups.setdefault(
                key,
                {
                    "customer_id": record.customer_id,
                    "contract_ids": set(),
                    "package_count": Decimal("0"),
                    "cbm": Decimal("0"),
                    "space": Decimal("0"),
                },
            )
            group["contract_ids"].add(record.contract_id)
            group["package_count"] += record.actual_cartons
            group["cbm"] += record.cbm
            group["space"] += record.cbm
    return [
        CbmFreightAllocationRow(
            customer_id=str(group["customer_id"]),
            contract_ids=sorted(group["contract_ids"]),
            package_count=group["package_count"],
            cbm=group["cbm"],
            space=group["space"],
            confirmed=True,
        )
        for group in groups.values()
    ]


def _invoice_groups(shipment_id: str, *, session_factory: sessionmaker[Session]) -> list[dict[str, Any]]:
    with session_factory() as session:
        records = session.scalars(
            select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.shipment_id == shipment_id)
        ).all()
        groups: dict[str, dict[str, Any]] = {}
        for record in records:
            contract = session.get(Contract, record.contract_id)
            shipment_container = record.shipment_id
            key = record.customer_id
            group = groups.setdefault(
                key,
                {
                    "customer_id": record.customer_id,
                    "contract_id": record.contract_id,
                    "contract_ids": [],
                    "order_numbers": [],
                    "trade_terms": contract.trade_terms if contract else "FOB Ningbo",
                    "port": contract.port if contract else "Ningbo",
                    "container_no": _container_no(session, shipment_container),
                },
            )
            if record.contract_id not in group["contract_ids"]:
                group["contract_ids"].append(record.contract_id)
            if contract is not None:
                for order_no in _contract_order_numbers(contract):
                    if order_no not in group["order_numbers"]:
                        group["order_numbers"].append(order_no)
        return list(groups.values())


def _container_no(session: Session, shipment_id: str) -> str | None:
    from mu_contract_api.modules.shipments.models import ShipmentRecord

    shipment = session.get(ShipmentRecord, shipment_id)
    return shipment.container_no if shipment else None


def _invoice_number(prefix: str, *, index: int, total: int) -> str:
    if total == 1:
        return prefix
    return f"{prefix}-{index}"


def _contract_item_id(line_id: str) -> str:
    return _stable_id("ci", line_id)


def _packing_scheme_id_for_purchase_line(line: PurchaseOrderLineRecord) -> str:
    source_identity = (
        line.product_id
        or _snapshot_lookup(line.snapshot or {}, "deleted_product_id")
        or line.id
    )
    return _stable_id("scheme", str(source_identity))


def _packing_scheme_id_for_detail(detail: Any) -> str:
    explicit_id = _snapshot_lookup(detail.snapshot, "packing_scheme_id")
    if explicit_id is not None and str(explicit_id).strip():
        return str(explicit_id).strip()
    source_identity = detail.product_id or _snapshot_lookup(detail.snapshot, "deleted_product_id")
    if source_identity is None or not str(source_identity).strip():
        raise BusinessWorkflowError(
            DOWNSTREAM_DELETED_PRODUCT_MESSAGE
        )
    return _stable_id("scheme", str(source_identity))


def _port_from_trade_terms(trade_terms: str) -> str:
    parts = trade_terms.split()
    return parts[-1] if parts else "Ningbo"


def _contract_order_numbers(contract: Contract) -> list[str]:
    explicit_order_numbers = contract.snapshot.get("order_numbers")
    if isinstance(explicit_order_numbers, list):
        return _unique_text_values([str(value) for value in explicit_order_numbers])
    return _unique_text_values(
        [
            str(value)
            for value in (
                contract.snapshot.get("order_no"),
                contract.snapshot.get("purchase_order_no"),
                contract.snapshot.get("contract_no"),
            )
            if value is not None
        ]
    )


def _unique_text_values(values: list[str]) -> list[str]:
    unique: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in unique:
            unique.append(text)
    return unique


def _ops_actor() -> ExecutionActor:
    return ExecutionActor(
        account_id="ops-1",
        account_kind="internal",
        internal_role="sales",
        permissions=[
            "contract.supplier_attachment.execute",
            "shipment.details.materialize",
            "shipment.allocation.execute",
            "invoice.set.create",
            "shipment.customer_freight.allocate",
            "invoice.packing_detail.replace",
            "invoice.workbook.execute",
            "shipment.official_export.read",
            "shipment.official_export.execute",
        ],
    )


def _stable_id(prefix: str, source: str) -> str:
    digest = sha1(source.encode("utf-8")).hexdigest()[:16]
    value = f"{prefix}-{digest}"
    return value[:36]


def _new_id(prefix: str, *, max_length: int = 36) -> str:
    return new_compact_id(prefix, max_length=max_length)
