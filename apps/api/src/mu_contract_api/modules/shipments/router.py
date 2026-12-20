import base64
import binascii
from decimal import Decimal
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.documents.execution import DocumentExecutionError
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerConflict,
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.schemas import ReplicaUnavailableError
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceError
from mu_contract_api.modules.platform.permissions import (
    DocumentExecutionPermissionError,
    ExecutionActor,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.shipments.invoice_numbers import InvoiceNumberConflictError
from mu_contract_api.modules.sales.schemas import CustomerContract
from mu_contract_api.modules.shipments.allocations import (
    ShipmentAllocationConflictError,
    ShipmentAllocationNotFoundError,
    ShipmentAllocationPersistenceError,
    execute_shipment_allocation,
)
from mu_contract_api.modules.shipments.customer_freight import (
    CustomerFreightAllocationNotFoundError,
    CustomerFreightAllocationPersistenceError,
    PersistedOfficialGateNotFoundError,
    execute_customer_freight_allocations,
    preview_cbm_freight_allocation,
    preview_persisted_multi_customer_official_gate,
)
from mu_contract_api.modules.shipments.official_exports import (
    OfficialExportGenerationConflictError,
    OfficialExportGenerationError,
    OfficialExportChecklistNotFoundError,
    OfficialExportChecklistPersistenceError,
    OfficialExportPackingDetailFileMissingError,
    OfficialExportZipFileNotFoundError,
    execute_persisted_official_export_zip,
    get_official_export_zip_file,
    preview_persisted_official_export_checklist,
)
from mu_contract_api.modules.shipments.documents import (
    InvoiceWorkbookNotFoundError,
    ShipmentDocumentGenerationError,
    execute_invoice_workbook_for_invoice_set,
    execute_persisted_invoice_workbook_for_invoice_set,
    generate_invoice_workbook_for_invoice_set,
)
from mu_contract_api.modules.shipments.editing_records import (
    ShipmentEditingRecordConflictError,
    ShipmentEditingRecordResponse,
    ShipmentEditingRecordUpsertRequest,
    ShipmentEditingStage,
    get_latest_shipment_editing_record,
    save_shipment_editing_record,
)
from mu_contract_api.modules.shipments.invoices import (
    InvoiceSetConflictError,
    InvoiceSetNotFoundError,
    InvoiceSetPersistenceError,
    execute_invoice_set_creation,
)
from mu_contract_api.modules.shipments.materialization import (
    ContractItemForDetailInput,
    DetailMaterializationNotFoundError,
    ShipmentDetailMaterializationError,
    execute_details_materialization_for_contract,
    preview_details_from_contract_items,
)
from mu_contract_api.modules.shipments.packing_details import (
    PackingDetailNotFoundError,
    PackingDetailPersistenceError,
    execute_packing_detail_replacement,
)
from mu_contract_api.modules.shipments.schemas import (
    CbmFreightAllocationPreviewRequest,
    CustomerAllocationInput,
    DetailRow,
    InvoiceHeader,
    InvoiceSetSnapshot,
    ShipmentAllocation,
    ShipmentAllocationInput,
    ShipmentWorklistListRequest,
    ShipmentWorklistRowDuplicateRequest,
    ShipmentWorklistRowUpdateRequest,
)
from mu_contract_api.modules.shipments.service import (
    ShipmentCalculationError,
    calculate_shipment_allocation,
    can_generate_official_multi_customer_exports,
    create_invoice_set_snapshot,
)
from mu_contract_api.modules.shipments.worklist import (
    ShipmentWorklistNotFoundError,
    ShipmentWorklistValidationError,
    duplicate_shipment_worklist_row,
    list_shipment_worklist_rows,
    update_shipment_worklist_row,
)

router = APIRouter(prefix="/shipments", tags=["shipments"])


@router.put("/editing-records/{stage}/{shipment_id}")
def shipment_editing_record_save(
    stage: ShipmentEditingStage,
    shipment_id: str,
    payload: ShipmentEditingRecordUpsertRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        record = save_shipment_editing_record(
            stage=stage,
            shipment_id=shipment_id,
            payload=payload,
            session_factory=session_factory,
        )
    except ShipmentEditingRecordConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ShipmentEditingRecordResponse(record=record).model_dump(mode="json")


@router.get("/editing-records/{stage}/latest")
def shipment_editing_record_latest(
    stage: ShipmentEditingStage,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return ShipmentEditingRecordResponse(
        record=get_latest_shipment_editing_record(stage=stage, session_factory=session_factory)
    ).model_dump(mode="json")


@router.post("/worklist/list")
@storage_access("database_read")
def shipment_worklist_list(
    payload: ShipmentWorklistListRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_shipment_worklist_rows(payload, session_factory=session_factory).model_dump(mode="json")


@router.post("/worklist/rows/update")
def shipment_worklist_row_update(
    payload: ShipmentWorklistRowUpdateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return update_shipment_worklist_row(payload, session_factory=session_factory).model_dump(mode="json")
    except ShipmentWorklistNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ShipmentWorklistValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/worklist/rows/duplicate")
def shipment_worklist_row_duplicate(
    payload: ShipmentWorklistRowDuplicateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return duplicate_shipment_worklist_row(payload, session_factory=session_factory).model_dump(mode="json")
    except ShipmentWorklistNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ShipmentWorklistValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class InvoicePreviewRequest(BaseModel):
    invoice_number: str
    contract_id: str
    customer_id: str
    header: InvoiceHeader
    allocations: list[ShipmentAllocation]
    unit_prices_by_item_no: dict[str, Decimal]


class InvoiceExecuteRequest(BaseModel):
    invoice_set_id: str
    invoice_number: str
    shipment_id: str
    contract_id: str
    customer_id: str
    header: InvoiceHeader
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    manual_review_evidence_id: str | None = None
    invoice_line_ids_by_item_no: dict[str, str] = Field(default_factory=dict)
    packing_list_line_ids_by_item_no: dict[str, str] = Field(default_factory=dict)
    audit_record_id: str | None = None


class PackingDetailReplaceExecuteRequest(BaseModel):
    invoice_set_id: str
    file_name: str
    content_base64: str | None = None
    version_id: str | None = None
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    manual_review_evidence_id: str | None = None
    packing_detail_file_id: str | None = None
    replacement_audit_record_id: str | None = None
    audit_record_id: str | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def validate_file_source(self) -> "PackingDetailReplaceExecuteRequest":
        if bool(self.content_base64) == bool(self.version_id):
            raise ValueError("provide exactly one of content_base64 or version_id")
        return self


class MultiCustomerGatePreviewRequest(BaseModel):
    rows: list[CustomerAllocationInput]


class PersistedMultiCustomerGatePreviewRequest(BaseModel):
    shipment_id: str
    actor: ExecutionActor
    requested_by_account_id: str


class OfficialExportExecutePreviewRequest(BaseModel):
    shipment_id: str
    actor: ExecutionActor
    requested_by_account_id: str


class OfficialExportExecuteRequest(BaseModel):
    shipment_id: str
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    version_number: int = 1
    manual_review_evidence_id: str | None = None
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


class OfficialExportFileRequest(BaseModel):
    shipment_id: str
    actor: ExecutionActor
    requested_by_account_id: str
    version_number: int | None = None


class CustomerFreightAllocationReplaceExecuteRequest(BaseModel):
    shipment_id: str
    rows: list[CustomerAllocationInput]
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    manual_review_evidence_id: str | None = None
    allocation_ids_by_customer_id: dict[str, str] = Field(default_factory=dict)
    audit_record_id: str | None = None


class DetailsMaterializePreviewRequest(BaseModel):
    contract: CustomerContract
    items: list[ContractItemForDetailInput]
    detail_ids_by_contract_item_id: dict[str, str] = {}


class DetailsMaterializeExecuteRequest(BaseModel):
    contract_id: str
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    manual_review_evidence_id: str | None = None
    detail_ids_by_contract_item_id: dict[str, str] = {}
    audit_record_id: str | None = None


class ShipmentAllocationExecuteRequest(BaseModel):
    detail_id: str
    packing_scheme_id: str
    shipment_id: str
    shipment_no: str
    container_no: str | None = None
    shipped_at: str | None = None
    actual_quantity: Decimal | None = None
    actual_cartons: Decimal | None = None
    final_quantity_override: Decimal | None = None
    final_cartons_override: Decimal | None = None
    gross_weight_override: Decimal | None = None
    net_weight_override: Decimal | None = None
    cbm_override: Decimal | None = None
    remarks: str | None = None
    actor: ExecutionActor
    requested_by_account_id: str
    now: str
    manual_review_evidence_id: str | None = None
    allocation_id: str | None = None
    audit_record_id: str | None = None


class InvoiceGeneratePreviewRequest(BaseModel):
    invoice_set_id: str
    customer_name: str
    snapshot: InvoiceSetSnapshot
    product_names_by_item_no: dict[str, str]
    requested_by_account_id: str
    now: str
    version_number: int = 1


class InvoiceGenerateExecuteRequest(BaseModel):
    invoice_set_id: str
    customer_name: str | None = None
    snapshot: InvoiceSetSnapshot | None = None
    product_names_by_item_no: dict[str, str] = Field(default_factory=dict)
    requested_by_account_id: str
    now: str
    version_number: int = 1
    actor: ExecutionActor
    manual_review_evidence_id: str | None = None
    document_job_id: str | None = None
    generated_file_id: str | None = None
    storage_object_id: str | None = None
    audit_record_id: str | None = None
    notification_event_id: str | None = None
    include_content_base64: bool = False


@router.post("/allocations/calculate/preview")
def allocation_calculate_preview(payload: ShipmentAllocationInput) -> dict[str, Any]:
    return calculate_shipment_allocation(payload).model_dump(mode="json")


@router.post("/allocations/calculate/execute")
def allocation_calculate_execute(
    payload: ShipmentAllocationExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = execute_shipment_allocation(
            detail_id=payload.detail_id,
            packing_scheme_id=payload.packing_scheme_id,
            shipment_id=payload.shipment_id,
            shipment_no=payload.shipment_no,
            container_no=payload.container_no,
            shipped_at=payload.shipped_at,
            actual_quantity=payload.actual_quantity,
            actual_cartons=payload.actual_cartons,
            final_quantity_override=payload.final_quantity_override,
            final_cartons_override=payload.final_cartons_override,
            gross_weight_override=payload.gross_weight_override,
            net_weight_override=payload.net_weight_override,
            cbm_override=payload.cbm_override,
            remarks=payload.remarks,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            allocation_id=payload.allocation_id,
            audit_record_id=payload.audit_record_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ShipmentAllocationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ShipmentAllocationConflictError, InvoiceNumberConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ShipmentCalculationError, ShipmentAllocationPersistenceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/invoices/preview")
def invoice_preview(payload: InvoicePreviewRequest) -> dict[str, Any]:
    snapshot = create_invoice_set_snapshot(
        invoice_number=payload.invoice_number,
        contract_id=payload.contract_id,
        customer_id=payload.customer_id,
        header=payload.header,
        allocations=payload.allocations,
        unit_prices_by_item_no=payload.unit_prices_by_item_no,
    )
    return snapshot.model_dump(mode="json")


@router.post("/invoices/execute")
def invoice_execute(
    payload: InvoiceExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = execute_invoice_set_creation(
            invoice_set_id=payload.invoice_set_id,
            invoice_number=payload.invoice_number,
            shipment_id=payload.shipment_id,
            contract_id=payload.contract_id,
            customer_id=payload.customer_id,
            header=payload.header,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            invoice_line_ids_by_item_no=payload.invoice_line_ids_by_item_no,
            packing_list_line_ids_by_item_no=payload.packing_list_line_ids_by_item_no,
            audit_record_id=payload.audit_record_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except InvoiceSetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvoiceSetConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except InvoiceSetPersistenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/invoices/packing-details/replace/execute")
@storage_access("file_write")
def packing_detail_replace_execute(
    payload: PackingDetailReplaceExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    content = None
    if payload.content_base64 is not None:
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="content_base64 must be valid base64") from exc

    try:
        result = execute_packing_detail_replacement(
            invoice_set_id=payload.invoice_set_id,
            file_name=payload.file_name,
            content=content,
            uploaded_version_id=payload.version_id,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            packing_detail_file_id=payload.packing_detail_file_id,
            replacement_audit_record_id=payload.replacement_audit_record_id,
            audit_record_id=payload.audit_record_id,
            reason=payload.reason,
            recovery_days=settings.file_recovery_days,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except PackingDetailNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PackingDetailPersistenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/multi-customer/official-gate/preview")
def multi_customer_official_gate_preview(payload: MultiCustomerGatePreviewRequest) -> dict[str, bool]:
    return {"can_generate_official_exports": can_generate_official_multi_customer_exports(payload.rows)}


@router.post("/freight/cbm-allocation/preview")
def cbm_freight_allocation_preview(payload: CbmFreightAllocationPreviewRequest) -> dict[str, Any]:
    return preview_cbm_freight_allocation(payload).model_dump(mode="json")


@router.post("/multi-customer/official-gate/persisted/preview")
def persisted_multi_customer_official_gate_preview(
    payload: PersistedMultiCustomerGatePreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = preview_persisted_multi_customer_official_gate(
            shipment_id=payload.shipment_id,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except PersistedOfficialGateNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CustomerFreightAllocationPersistenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/multi-customer/official-export/execute/preview")
def official_export_execute_preview(
    payload: OfficialExportExecutePreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = preview_persisted_official_export_checklist(
            shipment_id=payload.shipment_id,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OfficialExportChecklistNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OfficialExportChecklistPersistenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/multi-customer/official-export/execute")
@storage_access("file_write")
def official_export_execute(
    payload: OfficialExportExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        result = execute_persisted_official_export_zip(
            shipment_id=payload.shipment_id,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            version_number=payload.version_number,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            document_job_id=payload.document_job_id,
            generated_file_id=payload.generated_file_id,
            storage_object_id=payload.storage_object_id,
            audit_record_id=payload.audit_record_id,
            notification_event_id=payload.notification_event_id,
            include_content_base64=payload.include_content_base64,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OfficialExportChecklistNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OfficialExportGenerationConflictError, DocumentExecutionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OfficialExportPackingDetailFileMissingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OfficialExportGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/multi-customer/official-export/files/metadata")
@storage_access("file_read")
def official_export_files_metadata(
    payload: OfficialExportFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        result = get_official_export_zip_file(
            shipment_id=payload.shipment_id,
            version_number=payload.version_number,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            include_content_base64=False,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OfficialExportZipFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/multi-customer/official-export/files/download")
@storage_access("file_read")
def official_export_files_download(
    payload: OfficialExportFileRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        result = get_official_export_zip_file(
            shipment_id=payload.shipment_id,
            version_number=payload.version_number,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            include_content_base64=True,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OfficialExportZipFileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/multi-customer/freight-allocations/replace/execute")
def multi_customer_freight_allocations_replace_execute(
    payload: CustomerFreightAllocationReplaceExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = execute_customer_freight_allocations(
            shipment_id=payload.shipment_id,
            rows=payload.rows,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            allocation_ids_by_customer_id=payload.allocation_ids_by_customer_id,
            audit_record_id=payload.audit_record_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CustomerFreightAllocationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CustomerFreightAllocationPersistenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/details/materialize/preview")
def details_materialize_preview(payload: DetailsMaterializePreviewRequest) -> list[dict[str, Any]]:
    try:
        rows: list[DetailRow] = preview_details_from_contract_items(
            contract=payload.contract,
            items=payload.items,
            detail_ids_by_contract_item_id=payload.detail_ids_by_contract_item_id,
        )
        return [row.model_dump(mode="json") for row in rows]
    except ShipmentDetailMaterializationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/details/materialize/execute")
def details_materialize_execute(
    payload: DetailsMaterializeExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        result = execute_details_materialization_for_contract(
            contract_id=payload.contract_id,
            session_factory=session_factory,
            actor=payload.actor,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            manual_review_evidence_id=payload.manual_review_evidence_id,
            detail_ids_by_contract_item_id=payload.detail_ids_by_contract_item_id,
            audit_record_id=payload.audit_record_id,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DetailMaterializationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ShipmentDetailMaterializationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/invoices/generate/preview")
def invoice_generate_preview(payload: InvoiceGeneratePreviewRequest) -> dict[str, Any]:
    try:
        with TemporaryDirectory() as root:
            result = generate_invoice_workbook_for_invoice_set(
                invoice_set_id=payload.invoice_set_id,
                customer_name=payload.customer_name,
                snapshot=payload.snapshot,
                product_names_by_item_no=payload.product_names_by_item_no,
                storage=LocalStorageService(root=root),
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                version_number=payload.version_number,
            )
            return result.model_dump(mode="json")
    except ShipmentDocumentGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/invoices/generate/execute")
@storage_access("file_write")
def invoice_generate_execute(
    payload: InvoiceGenerateExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        if payload.snapshot is None:
            result = execute_persisted_invoice_workbook_for_invoice_set(
                invoice_set_id=payload.invoice_set_id,
                session_factory=session_factory,
                storage=storage,
                file_service=file_service,
                actor=payload.actor,
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                version_number=payload.version_number,
                manual_review_evidence_id=payload.manual_review_evidence_id,
                document_job_id=payload.document_job_id,
                generated_file_id=payload.generated_file_id,
                storage_object_id=payload.storage_object_id,
                audit_record_id=payload.audit_record_id,
                notification_event_id=payload.notification_event_id,
                include_content_base64=payload.include_content_base64,
            )
        else:
            if payload.customer_name is None:
                raise ShipmentDocumentGenerationError(
                    "customer_name is required when snapshot is provided"
                )
            result = execute_invoice_workbook_for_invoice_set(
                invoice_set_id=payload.invoice_set_id,
                customer_name=payload.customer_name,
                snapshot=payload.snapshot,
                product_names_by_item_no=payload.product_names_by_item_no,
                session_factory=session_factory,
                storage=storage,
                file_service=file_service,
                actor=payload.actor,
                requested_by_account_id=payload.requested_by_account_id,
                now=payload.now,
                version_number=payload.version_number,
                manual_review_evidence_id=payload.manual_review_evidence_id,
                document_job_id=payload.document_job_id,
                generated_file_id=payload.generated_file_id,
                storage_object_id=payload.storage_object_id,
                audit_record_id=payload.audit_record_id,
                notification_event_id=payload.notification_event_id,
                include_content_base64=payload.include_content_base64,
            )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except InvoiceWorkbookNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DocumentExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManualReviewEvidenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ShipmentDocumentGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
