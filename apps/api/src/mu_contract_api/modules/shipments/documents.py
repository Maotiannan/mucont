from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.documents.execution import (
    PersistedDocumentGenerateRequest,
    PersistedDocumentGenerationResult,
    execute_document_generation,
)
from mu_contract_api.modules.documents.schemas import (
    GeneratedFileMetadata,
    GenerateDocumentRequest,
    InvoiceFreightAllocationSummary,
    InvoiceWorkbookInput,
    InvoiceWorkbookLine,
    TotalPackingListCustomerGroup,
    TotalPackingListLine,
    TotalPackingListWorkbookInput,
)
from mu_contract_api.modules.documents.service import generate_document_to_storage
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.permissions import (
    INVOICE_WORKBOOK_EXECUTE_PERMISSION,
    ExecutionActor,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEvent,
    AuditEventInput,
    NotificationEvent,
    NotificationRenderRequest,
    NotificationTemplate,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.sales.models import Contract, ContractItem
from mu_contract_api.modules.shipments.models import (
    CustomerFreightAllocationRecord,
    InvoiceSet,
    PackingDetailFileRecord,
    ShipmentRecord,
)
from mu_contract_api.modules.shipments.schemas import InvoiceSetSnapshot, PackingDetailFile


class ShipmentDocumentGenerationError(ValueError):
    pass


class InvoiceWorkbookNotFoundError(LookupError):
    pass


class InvoiceWorkbookGenerationResult(BaseModel):
    generated_file: GeneratedFileMetadata
    document_job: dict
    audit_event: AuditEvent
    notification_event: NotificationEvent
    content_base64: str | None = None


class PersistedInvoiceWorkbookContext(BaseModel):
    invoice_set_id: str
    customer_name: str
    snapshot: InvoiceSetSnapshot
    product_names_by_item_no: dict[str, str]
    product_packings_by_item_no: dict[str, str]
    order_numbers: list[str]
    container_no: str | None = None
    consignee: str | None = None
    shipping_mark: str | None = None
    paid_amount: Decimal | None = None
    paid_currency: str | None = None
    freight_charge: Decimal | None = None
    freight_allocations: list[InvoiceFreightAllocationSummary] = Field(default_factory=list)


class PersistedTotalPackingListContext(BaseModel):
    shipment_id: str
    invoice_number: str
    invoice_date: str
    currency: str
    container_no: str | None = None
    consignee: str | None = None
    invoice_set_ids: list[str]


def generate_invoice_workbook_for_invoice_set(
    *,
    invoice_set_id: str,
    customer_name: str,
    snapshot: InvoiceSetSnapshot,
    product_names_by_item_no: dict[str, str],
    product_packings_by_item_no: dict[str, str] | None = None,
    order_numbers: list[str] | None = None,
    container_no: str | None = None,
    consignee: str | None = None,
    shipping_mark: str | None = None,
    paid_amount: Decimal | None = None,
    paid_currency: str | None = None,
    freight_charge: Decimal | None = None,
    freight_allocations: list[InvoiceFreightAllocationSummary] | None = None,
    storage: LocalStorageService,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    job_id: str | None = None,
) -> InvoiceWorkbookGenerationResult:
    _validate_invoice_generation_ready(snapshot)
    workbook_input = build_invoice_workbook_input(
        invoice_set_id,
        customer_name,
        snapshot,
        product_names_by_item_no,
        product_packings_by_item_no=product_packings_by_item_no,
        order_numbers=order_numbers,
        container_no=container_no,
        consignee=consignee,
        shipping_mark=shipping_mark,
        paid_amount=paid_amount,
        paid_currency=paid_currency,
        freight_charge=freight_charge,
        freight_allocations=freight_allocations,
    )
    generation = generate_document_to_storage(
        _invoice_workbook_document_request(
            invoice_set_id=invoice_set_id,
            workbook_input=workbook_input,
            requested_by_account_id=requested_by_account_id,
            now=now,
            version_number=version_number,
        ),
        storage=storage,
        job_id=job_id,
        include_content_base64=True,
    )
    audit_event = _invoice_workbook_audit_event(
        invoice_set_id=invoice_set_id,
        snapshot=snapshot,
        requested_by_account_id=requested_by_account_id,
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        now=now,
    )
    notification_event = _invoice_workbook_notification_event(
        invoice_set_id=invoice_set_id,
        snapshot=snapshot,
    )
    return InvoiceWorkbookGenerationResult(
        generated_file=generation.generated_file,
        document_job=generation.document_job,
        audit_event=audit_event,
        notification_event=notification_event,
        content_base64=generation.content_base64,
    )


def execute_persisted_invoice_workbook_for_invoice_set(
    *,
    invoice_set_id: str,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    manual_review_evidence_id: str | None = None,
    document_job_id: str | None = None,
    generated_file_id: str | None = None,
    storage_object_id: str | None = None,
    audit_record_id: str | None = None,
    notification_event_id: str | None = None,
    include_content_base64: bool = False,
) -> PersistedDocumentGenerationResult:
    context = load_persisted_invoice_workbook_context(
        invoice_set_id=invoice_set_id,
        session_factory=session_factory,
    )
    return execute_invoice_workbook_for_invoice_set(
        invoice_set_id=context.invoice_set_id,
        customer_name=context.customer_name,
        snapshot=context.snapshot,
        product_names_by_item_no=context.product_names_by_item_no,
        product_packings_by_item_no=context.product_packings_by_item_no,
        order_numbers=context.order_numbers,
        container_no=context.container_no,
        consignee=context.consignee,
        shipping_mark=context.shipping_mark,
        paid_amount=context.paid_amount,
        paid_currency=context.paid_currency,
        freight_charge=context.freight_charge,
        freight_allocations=context.freight_allocations,
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        actor=actor,
        requested_by_account_id=requested_by_account_id,
        now=now,
        version_number=version_number,
        manual_review_evidence_id=manual_review_evidence_id,
        document_job_id=document_job_id,
        generated_file_id=generated_file_id,
        storage_object_id=storage_object_id,
        audit_record_id=audit_record_id,
        notification_event_id=notification_event_id,
        include_content_base64=include_content_base64,
    )


def execute_invoice_workbook_for_invoice_set(
    *,
    invoice_set_id: str,
    customer_name: str,
    snapshot: InvoiceSetSnapshot,
    product_names_by_item_no: dict[str, str],
    product_packings_by_item_no: dict[str, str] | None = None,
    order_numbers: list[str] | None = None,
    container_no: str | None = None,
    consignee: str | None = None,
    shipping_mark: str | None = None,
    paid_amount: Decimal | None = None,
    paid_currency: str | None = None,
    freight_charge: Decimal | None = None,
    freight_allocations: list[InvoiceFreightAllocationSummary] | None = None,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    manual_review_evidence_id: str | None = None,
    document_job_id: str | None = None,
    generated_file_id: str | None = None,
    storage_object_id: str | None = None,
    audit_record_id: str | None = None,
    notification_event_id: str | None = None,
    include_content_base64: bool = False,
) -> PersistedDocumentGenerationResult:
    require_document_execution_permission(
        actor=actor,
        requested_by_account_id=requested_by_account_id,
        action=INVOICE_WORKBOOK_EXECUTE_PERMISSION,
        target_customer_id=snapshot.customer_id,
        object_type="invoice_set",
        object_id=invoice_set_id,
    )
    _validate_invoice_generation_ready(snapshot)
    manual_review_evidence = _require_invoice_workbook_manual_review_evidence(
        session_factory,
        evidence_id=manual_review_evidence_id,
        invoice_set_id=invoice_set_id,
    )
    workbook_input = build_invoice_workbook_input(
        invoice_set_id,
        customer_name,
        snapshot,
        product_names_by_item_no,
        product_packings_by_item_no=product_packings_by_item_no,
        order_numbers=order_numbers,
        container_no=container_no,
        consignee=consignee,
        shipping_mark=shipping_mark,
        paid_amount=paid_amount,
        paid_currency=paid_currency,
        freight_charge=freight_charge,
        freight_allocations=freight_allocations,
    )
    generation_request = _invoice_workbook_document_request(
        invoice_set_id=invoice_set_id,
        workbook_input=workbook_input,
        requested_by_account_id=requested_by_account_id,
        now=now,
        version_number=version_number,
    )
    return execute_document_generation(
        PersistedDocumentGenerateRequest(
            generation=generation_request,
            document_job_id=document_job_id,
            generated_file_id=generated_file_id,
            storage_object_id=storage_object_id,
            audit_record_id=audit_record_id,
            notification_event_id=notification_event_id,
            include_content_base64=include_content_base64,
        ),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=lambda _generation, generated_file, document_job: _invoice_workbook_audit_event(
            invoice_set_id=invoice_set_id,
            snapshot=snapshot,
            requested_by_account_id=requested_by_account_id,
            generated_file=generated_file,
            document_job=document_job,
            now=now,
            manual_review_evidence=manual_review_evidence,
        ),
        notification_event_factory=lambda _generation, _generated_file: _invoice_workbook_notification_event(
            invoice_set_id=invoice_set_id,
            snapshot=snapshot,
        ),
    )


def execute_persisted_total_packing_list_for_shipment(
    *,
    shipment_id: str,
    invoice_number: str,
    invoice_date: str,
    currency: str,
    container_no: str | None = None,
    consignee: str | None = None,
    invoice_set_ids: list[str],
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    version_number: int = 1,
    manual_review_evidence_id: str | None = None,
    document_job_id: str | None = None,
    generated_file_id: str | None = None,
    storage_object_id: str | None = None,
    audit_record_id: str | None = None,
    notification_event_id: str | None = None,
    include_content_base64: bool = False,
) -> PersistedDocumentGenerationResult:
    require_document_execution_permission(
        actor=actor,
        requested_by_account_id=requested_by_account_id,
        action=INVOICE_WORKBOOK_EXECUTE_PERMISSION,
        target_customer_id=None,
        object_type="shipment",
        object_id=shipment_id,
    )
    with session_factory() as session:
        manual_review_evidence = require_manual_review_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type="shipment",
                object_id=shipment_id,
                required_checkpoint_ids=[
                    "template-selection",
                    "customer-visible-wording",
                    "rendered-layout",
                    "final-generated-file",
                ],
            ),
        )

    workbook_input = build_total_packing_list_workbook_input(
        PersistedTotalPackingListContext(
            shipment_id=shipment_id,
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            currency=currency,
            container_no=container_no,
            consignee=consignee,
            invoice_set_ids=invoice_set_ids,
        ),
        session_factory=session_factory,
    )
    generation_request = GenerateDocumentRequest(
        output_kind="total_packing_list_xlsx",
        object_type="shipment",
        object_id=shipment_id,
        version_number=version_number,
        requested_by_account_id=requested_by_account_id,
        now=now,
        total_packing_list=workbook_input,
    )
    return execute_document_generation(
        PersistedDocumentGenerateRequest(
            generation=generation_request,
            document_job_id=document_job_id,
            generated_file_id=generated_file_id,
            storage_object_id=storage_object_id,
            audit_record_id=audit_record_id,
            notification_event_id=notification_event_id,
            include_content_base64=include_content_base64,
        ),
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        audit_event_factory=lambda generation, generated_file, document_job: _total_packing_list_audit_event(
            generation=generation,
            generated_file=generated_file,
            document_job=document_job,
            manual_review_evidence=manual_review_evidence,
        ),
        notification_event_factory=_total_packing_list_notification_event,
    )


def load_persisted_invoice_workbook_context(
    *,
    invoice_set_id: str,
    session_factory: sessionmaker[Session],
) -> PersistedInvoiceWorkbookContext:
    with session_factory() as session:
        invoice_set = session.get(InvoiceSet, invoice_set_id)
        if invoice_set is None:
            raise InvoiceWorkbookNotFoundError(f"Invoice set {invoice_set_id} was not found")

        customer = session.get(Customer, invoice_set.customer_id)
        if customer is None:
            raise InvoiceWorkbookNotFoundError(f"Customer {invoice_set.customer_id} was not found")

        snapshot = InvoiceSetSnapshot.model_validate(invoice_set.snapshot)
        contract_ids = _invoice_set_contract_ids(invoice_set, snapshot)
        order_numbers = _invoice_set_order_numbers(
            session,
            invoice_set=invoice_set,
            snapshot=snapshot,
            contract_ids=contract_ids,
        )
        current_pd = session.scalar(
            select(PackingDetailFileRecord).where(
                PackingDetailFileRecord.invoice_set_id == invoice_set.id
            )
        )
        snapshot = snapshot.model_copy(
            update={
                "invoice_number": invoice_set.invoice_number,
                "contract_id": invoice_set.contract_id,
                "contract_ids": contract_ids,
                "order_numbers": order_numbers,
                "customer_id": invoice_set.customer_id,
                "packing_detail_file": _packing_detail_file_from_record(current_pd)
                if current_pd
                else None,
            }
        )
        item_nos = {line.item_no for line in snapshot.invoice_lines}
        shipment = session.get(ShipmentRecord, invoice_set.shipment_id) if invoice_set.shipment_id else None
        product_names_by_item_no = _product_names_by_item_no(
            session,
            contract_ids=contract_ids,
            item_nos=item_nos,
        )
        product_packings_by_item_no = _product_packings_by_item_no(
            session,
            contract_ids=contract_ids,
            item_nos=item_nos,
        )
        paid_amount, paid_currency = _paid_amount_for_contracts(
            session,
            contract_ids=contract_ids,
            currency=snapshot.header.currency,
        )
        return PersistedInvoiceWorkbookContext(
            invoice_set_id=invoice_set.id,
            customer_name=customer.legal_name,
            snapshot=snapshot,
            product_names_by_item_no=product_names_by_item_no,
            product_packings_by_item_no=product_packings_by_item_no,
            order_numbers=order_numbers,
            container_no=snapshot.header.container_no or (shipment.container_no if shipment else None),
            consignee=shipment.consignee if shipment else None,
            shipping_mark=_shipping_mark_for_contracts(session, contract_ids),
            paid_amount=paid_amount,
            paid_currency=paid_currency,
            freight_charge=_freight_charge_for_invoice_set(session, invoice_set),
            freight_allocations=_freight_allocations_for_shipment(session, invoice_set.shipment_id),
        )


def _invoice_workbook_document_request(
    *,
    invoice_set_id: str,
    workbook_input: InvoiceWorkbookInput,
    requested_by_account_id: str,
    now: str,
    version_number: int,
) -> GenerateDocumentRequest:
    return GenerateDocumentRequest(
        output_kind="invoice_xlsx",
        object_type="invoice_set",
        object_id=invoice_set_id,
        version_number=version_number,
        requested_by_account_id=requested_by_account_id,
        now=now,
        invoice=workbook_input,
    )


def _invoice_workbook_audit_event(
    *,
    invoice_set_id: str,
    snapshot: InvoiceSetSnapshot,
    requested_by_account_id: str,
    generated_file: GeneratedFileMetadata,
    document_job: dict,
    now: str,
    manual_review_evidence: ManualReviewEvidenceReference | None = None,
) -> AuditEvent:
    metadata = {
        "invoice_number": snapshot.invoice_number,
        "contract_id": snapshot.contract_id,
        "customer_id": snapshot.customer_id,
        "packing_detail_file_hash": snapshot.packing_detail_file.file_hash
        if snapshot.packing_detail_file
        else None,
    }
    if manual_review_evidence is not None:
        metadata["manual_review_evidence"] = manual_review_evidence.model_dump(mode="json")
    return record_audit_event(
        AuditEventInput(
            actor_account_id=requested_by_account_id,
            action="invoice.workbook_generated",
            object_type="invoice_set",
            object_id=invoice_set_id,
            before={"invoice_number": snapshot.invoice_number, "invoice_total": str(snapshot.invoice_total)},
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata=metadata,
        ),
        now=now,
    )


def _require_invoice_workbook_manual_review_evidence(
    session_factory: sessionmaker[Session],
    *,
    evidence_id: str | None,
    invoice_set_id: str,
) -> ManualReviewEvidenceReference:
    with session_factory() as session:
        return require_manual_review_evidence(
            session,
            evidence_id=evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type="invoice_set",
                object_id=invoice_set_id,
                required_checkpoint_ids=[
                    "template-selection",
                    "customer-visible-wording",
                    "rendered-layout",
                    "final-generated-file",
                ],
            ),
        )


def _invoice_workbook_notification_event(
    *,
    invoice_set_id: str,
    snapshot: InvoiceSetSnapshot,
) -> NotificationEvent:
    return render_notification_event(
        NotificationRenderRequest(
            template_key="invoice.generated",
            channel="in_app",
            preferred_language="en",
            variables={"invoice_no": snapshot.invoice_number},
            templates=[
                NotificationTemplate(
                    key="invoice.generated",
                    channel="in_app",
                    language="en",
                    body_template="Invoice {{invoice_no}} workbook has been generated.",
                    required_variables=["invoice_no"],
                )
            ],
            object_type="invoice_set",
            object_id=invoice_set_id,
        )
    )


def _total_packing_list_audit_event(
    *,
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
    document_job: dict,
    manual_review_evidence: ManualReviewEvidenceReference,
) -> AuditEvent:
    snapshot = generated_file.snapshot
    return record_audit_event(
        AuditEventInput(
            actor_account_id=generation.requested_by_account_id,
            action="shipment.total_packing_list_generated",
            object_type="shipment",
            object_id=generation.object_id,
            before=None,
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata={
                "invoice_number": snapshot.get("invoice_number"),
                "customer_count": snapshot.get("customer_count"),
                "package_total": snapshot.get("package_total"),
                "cbm_total": snapshot.get("cbm_total"),
                "manual_review_evidence": manual_review_evidence.model_dump(mode="json"),
            },
        ),
        now=generation.now,
    )


def _total_packing_list_notification_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
) -> NotificationEvent:
    return render_notification_event(
        NotificationRenderRequest(
            template_key="shipment.total_packing_list.generated",
            channel="in_app",
            preferred_language="en",
            variables={"invoice_no": generated_file.snapshot.get("invoice_number") or generation.object_id},
            templates=[
                NotificationTemplate(
                    key="shipment.total_packing_list.generated",
                    channel="in_app",
                    language="en",
                    body_template="Total Packing List for invoice {{invoice_no}} has been generated.",
                    required_variables=["invoice_no"],
                )
            ],
            object_type="shipment",
            object_id=generation.object_id,
        )
    )


def _validate_invoice_generation_ready(snapshot: InvoiceSetSnapshot) -> None:
    if not snapshot.invoice_lines:
        raise ShipmentDocumentGenerationError("Invoice generation requires invoice lines")
    if not snapshot.packing_list_lines:
        raise ShipmentDocumentGenerationError("Invoice generation requires packing list lines")
    if snapshot.invoice_total <= 0:
        raise ShipmentDocumentGenerationError("Invoice generation requires a positive invoice total")
    if snapshot.packing_detail_file is None:
        raise ShipmentDocumentGenerationError("Packing Details file is required before invoice generation")


def build_invoice_workbook_input(
    invoice_set_id: str,
    customer_name: str,
    snapshot: InvoiceSetSnapshot,
    product_names_by_item_no: dict[str, str],
    *,
    product_packings_by_item_no: dict[str, str] | None = None,
    order_numbers: list[str] | None = None,
    container_no: str | None = None,
    consignee: str | None = None,
    shipping_mark: str | None = None,
    paid_amount: Decimal | None = None,
    paid_currency: str | None = None,
    freight_charge: Decimal | None = None,
    freight_allocations: list[InvoiceFreightAllocationSummary] | None = None,
) -> InvoiceWorkbookInput:
    product_packings_by_item_no = product_packings_by_item_no or {}
    packing_by_item = {line.item_no: line for line in snapshot.packing_list_lines}
    return InvoiceWorkbookInput(
        invoice_set_id=invoice_set_id,
        invoice_number=_document_invoice_number(snapshot),
        customer_name=customer_name,
        invoice_date=snapshot.header.invoice_date,
        currency=snapshot.header.currency,
        trade_terms=snapshot.header.trade_terms,
        port=snapshot.header.port,
        order_numbers=order_numbers or [],
        container_no=container_no or snapshot.header.container_no,
        consignee=consignee,
        shipping_mark=shipping_mark,
        packing_detail_file_name=snapshot.packing_detail_file.file_name
        if snapshot.packing_detail_file
        else None,
        paid_amount=paid_amount,
        paid_currency=paid_currency,
        freight_charge=freight_charge,
        freight_allocations=freight_allocations or [],
        lines=[
            InvoiceWorkbookLine(
                item_no=line.item_no,
                product_name=product_names_by_item_no.get(line.item_no, line.item_no),
                packing=product_packings_by_item_no.get(line.item_no),
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                amount=line.amount,
                packages=packing_by_item[line.item_no].packages,
                gross_weight=packing_by_item[line.item_no].gross_weight,
                net_weight=packing_by_item[line.item_no].net_weight,
                cbm=packing_by_item[line.item_no].cbm,
            )
            for line in snapshot.invoice_lines
        ],
    )


def _document_invoice_number(snapshot: InvoiceSetSnapshot) -> str:
    if snapshot.document_invoice_number and snapshot.document_invoice_number.strip():
        return snapshot.document_invoice_number.strip()
    return snapshot.invoice_number


def build_total_packing_list_workbook_input(
    context: PersistedTotalPackingListContext,
    *,
    session_factory: sessionmaker[Session],
) -> TotalPackingListWorkbookInput:
    with session_factory() as session:
        shipment = session.get(ShipmentRecord, context.shipment_id)
        if shipment is None:
            raise ShipmentDocumentGenerationError(f"Shipment {context.shipment_id} was not found")
        invoice_sets = _load_invoice_sets_for_total_packing_list(
            session,
            shipment_id=context.shipment_id,
            invoice_set_ids=context.invoice_set_ids,
        )
        if not invoice_sets:
            raise ShipmentDocumentGenerationError("Total Packing List requires invoice sets")

        customers: list[TotalPackingListCustomerGroup] = []
        for invoice_set in invoice_sets:
            customer = session.get(Customer, invoice_set.customer_id)
            if customer is None:
                raise ShipmentDocumentGenerationError(f"Customer {invoice_set.customer_id} was not found")
            original_snapshot = InvoiceSetSnapshot.model_validate(invoice_set.snapshot)
            contract_ids = _invoice_set_contract_ids(invoice_set, original_snapshot)
            order_numbers = _invoice_set_order_numbers(
                session,
                invoice_set=invoice_set,
                snapshot=original_snapshot,
                contract_ids=contract_ids,
            )
            snapshot = original_snapshot.model_copy(
                update={
                    "invoice_number": invoice_set.invoice_number,
                    "contract_id": invoice_set.contract_id,
                    "contract_ids": contract_ids,
                    "order_numbers": order_numbers,
                    "customer_id": invoice_set.customer_id,
                }
            )
            product_names = _product_names_by_item_no(
                session,
                contract_ids=contract_ids,
                item_nos={line.item_no for line in snapshot.invoice_lines},
            )
            product_packings = _product_packings_by_item_no(
                session,
                contract_ids=contract_ids,
                item_nos={line.item_no for line in snapshot.invoice_lines},
            )
            customers.append(
                _total_packing_customer_group(
                    customer_id=customer.id,
                    customer_name=customer.legal_name,
                    order_numbers=snapshot.order_numbers,
                    snapshot=snapshot,
                    product_names_by_item_no=product_names,
                    product_packings_by_item_no=product_packings,
                )
            )

        return TotalPackingListWorkbookInput(
            shipment_id=context.shipment_id,
            invoice_number=context.invoice_number,
            invoice_date=context.invoice_date,
            currency=context.currency,
            container_no=context.container_no or shipment.container_no,
            consignee=context.consignee or shipment.consignee,
            customers=customers,
        )


def _packing_detail_file_from_record(record: PackingDetailFileRecord) -> PackingDetailFile:
    return PackingDetailFile(
        file_name=record.file_name,
        storage_path=record.storage_path,
        file_size=record.file_size,
        file_hash=record.file_hash,
    )


def _freight_charge_for_invoice_set(session: Session, invoice_set: InvoiceSet) -> Decimal | None:
    if invoice_set.shipment_id is None:
        return None
    record = session.scalar(
        select(CustomerFreightAllocationRecord).where(
            CustomerFreightAllocationRecord.shipment_id == invoice_set.shipment_id,
            CustomerFreightAllocationRecord.customer_id == invoice_set.customer_id,
        )
    )
    if record is None:
        return None
    return record.freight_allocation


def _freight_allocations_for_shipment(
    session: Session,
    shipment_id: str | None,
) -> list[InvoiceFreightAllocationSummary]:
    if shipment_id is None:
        return []
    records = list(
        session.scalars(
            select(CustomerFreightAllocationRecord)
            .where(CustomerFreightAllocationRecord.shipment_id == shipment_id)
            .order_by(CustomerFreightAllocationRecord.customer_id)
        )
    )
    if len(records) < 2:
        return []
    allocations: list[InvoiceFreightAllocationSummary] = []
    for record in records:
        order_numbers: list[str] = []
        for contract_id in record.contract_ids:
            order_numbers.extend(_order_numbers_from_contract(session.get(Contract, contract_id)))
        order_text = "/".join(sorted(_unique_text_values(order_numbers))) or record.customer_id
        allocations.append(
            InvoiceFreightAllocationSummary(
                order=order_text,
                freight_charge=record.freight_allocation,
                volume=record.cbm,
                packages=record.package_count,
            )
        )
    return allocations


def _paid_amount_for_contracts(
    session: Session,
    *,
    contract_ids: list[str],
    currency: str,
) -> tuple[Decimal | None, str | None]:
    total = Decimal("0")
    paid_currency: str | None = None
    for contract_id in contract_ids:
        contract = session.get(Contract, contract_id)
        if contract is None:
            continue
        defaults = contract.snapshot.get("ledger_defaults") if isinstance(contract.snapshot, dict) else None
        if not isinstance(defaults, dict):
            continue
        amount = _decimal_from_mapping(defaults, "paid_amount")
        if amount is None or amount <= 0:
            continue
        current_currency = str(defaults.get("paid_currency") or currency).strip() or currency
        if current_currency.upper() != currency.upper():
            continue
        total += amount
        paid_currency = current_currency
    if total <= 0:
        return None, None
    return total, paid_currency or currency


def _shipping_mark_for_contracts(session: Session, contract_ids: list[str]) -> str | None:
    for contract_id in contract_ids:
        contract = session.get(Contract, contract_id)
        if contract is None or not isinstance(contract.snapshot, dict):
            continue
        defaults = contract.snapshot.get("ledger_defaults")
        values = defaults if isinstance(defaults, dict) else contract.snapshot
        for key in ("mark", "mark_text", "shipping_mark"):
            value = values.get(key) if isinstance(values, dict) else None
            if value is not None and str(value).strip():
                return str(value).strip()
    return None


def _decimal_from_mapping(values: dict, key: str) -> Decimal | None:
    value = values.get(key)
    if value is None or not str(value).strip():
        return None
    try:
        return Decimal(str(value).strip())
    except Exception:
        return None


def _product_names_by_item_no(
    session: Session,
    *,
    contract_ids: list[str],
    item_nos: set[str],
) -> dict[str, str]:
    if not item_nos:
        return {}

    records = session.scalars(
        select(ContractItem)
        .where(ContractItem.contract_id.in_(contract_ids), ContractItem.item_no.in_(item_nos))
        .order_by(ContractItem.item_no, ContractItem.contract_id, ContractItem.id)
    )
    names: dict[str, str] = {}
    for record in records:
        names.setdefault(record.item_no, _product_name_from_contract_item(record))
    return names


def _product_packings_by_item_no(
    session: Session,
    *,
    contract_ids: list[str],
    item_nos: set[str],
) -> dict[str, str]:
    if not item_nos:
        return {}

    records = session.scalars(
        select(ContractItem)
        .where(ContractItem.contract_id.in_(contract_ids), ContractItem.item_no.in_(item_nos))
        .order_by(ContractItem.item_no, ContractItem.contract_id, ContractItem.id)
    )
    packings: dict[str, str] = {}
    for record in records:
        value = record.snapshot.get("packing")
        if record.item_no not in packings and isinstance(value, str) and value.strip():
            packings[record.item_no] = value.strip()
    return packings


def _product_name_from_contract_item(record: ContractItem) -> str:
    for key in ("product_name", "english_name", "name"):
        value = record.snapshot.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return record.item_no


def _load_invoice_sets_for_total_packing_list(
    session: Session,
    *,
    shipment_id: str,
    invoice_set_ids: list[str],
) -> list[InvoiceSet]:
    query = select(InvoiceSet).where(InvoiceSet.shipment_id == shipment_id)
    if invoice_set_ids:
        query = query.where(InvoiceSet.id.in_(invoice_set_ids))
    records = list(session.scalars(query.order_by(InvoiceSet.customer_id, InvoiceSet.contract_id, InvoiceSet.id)))
    if invoice_set_ids:
        order = {invoice_set_id: index for index, invoice_set_id in enumerate(invoice_set_ids)}
        records.sort(key=lambda record: order.get(record.id, len(order)))
    return records


def _total_packing_customer_group(
    *,
    customer_id: str,
    customer_name: str,
    order_numbers: list[str],
    snapshot: InvoiceSetSnapshot,
    product_names_by_item_no: dict[str, str],
    product_packings_by_item_no: dict[str, str],
) -> TotalPackingListCustomerGroup:
    packing_by_item = {line.item_no: line for line in snapshot.packing_list_lines}
    lines: list[TotalPackingListLine] = []
    fallback_order_no = snapshot.contract_id
    order_no = "/".join(order_numbers) if order_numbers else fallback_order_no
    for invoice_line in snapshot.invoice_lines:
        packing = packing_by_item[invoice_line.item_no]
        lines.append(
            TotalPackingListLine(
                order_no=order_no,
                item_no=invoice_line.item_no,
                product_name=product_names_by_item_no.get(invoice_line.item_no, invoice_line.item_no),
                packing=product_packings_by_item_no.get(invoice_line.item_no),
                quantity=invoice_line.quantity,
                unit=invoice_line.unit,
                packages=packing.packages,
                gross_weight=packing.gross_weight,
                net_weight=packing.net_weight,
                cbm=packing.cbm,
            )
        )
    return TotalPackingListCustomerGroup(
        customer_id=customer_id,
        customer_name=customer_name,
        order_numbers=order_numbers or [fallback_order_no],
        package_total=sum((line.packages for line in lines), Decimal("0")),
        gross_weight_total=sum((line.gross_weight for line in lines), Decimal("0")),
        net_weight_total=sum((line.net_weight for line in lines), Decimal("0")),
        cbm_total=sum((line.cbm for line in lines), Decimal("0")),
        lines=lines,
    )


def _order_numbers_from_contract(contract: Contract | None) -> list[str]:
    if contract is None:
        return []
    explicit_order_numbers = contract.snapshot.get("order_numbers")
    if isinstance(explicit_order_numbers, list):
        return [
            str(value).strip()
            for value in explicit_order_numbers
            if str(value).strip()
        ]
    candidates = [
        contract.snapshot.get("order_no"),
        contract.snapshot.get("purchase_order_no"),
        contract.snapshot.get("contract_no"),
    ]
    order_numbers: list[str] = []
    for value in candidates:
        if isinstance(value, str) and value.strip() and value.strip() not in order_numbers:
            order_numbers.append(value.strip())
    return order_numbers


def _invoice_set_contract_ids(invoice_set: InvoiceSet, snapshot: InvoiceSetSnapshot) -> list[str]:
    if snapshot.contract_ids:
        return _unique_text_values(snapshot.contract_ids)
    return [invoice_set.contract_id]


def _invoice_set_order_numbers(
    session: Session,
    *,
    invoice_set: InvoiceSet,
    snapshot: InvoiceSetSnapshot,
    contract_ids: list[str],
) -> list[str]:
    if snapshot.order_numbers:
        return _unique_text_values(snapshot.order_numbers)
    order_numbers: list[str] = []
    for contract_id in contract_ids:
        order_numbers.extend(_order_numbers_from_contract(session.get(Contract, contract_id)))
    if order_numbers:
        return _unique_text_values(order_numbers)
    return []


def _unique_text_values(values: list[str]) -> list[str]:
    unique: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in unique:
            unique.append(text)
    return unique
