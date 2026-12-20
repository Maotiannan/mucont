from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.business.service import (
    BusinessAttachmentExecuteRequest,
    BusinessCommercialInvoiceExecuteRequest,
    BusinessCommercialInvoiceFileListRequest,
    BusinessOfficialExportExecuteRequest,
    BusinessShipmentAllocationExecuteRequest,
    BusinessValidationPreviewRequest,
    BusinessWorkflowError,
    execute_business_attachment,
    execute_business_commercial_invoice,
    execute_business_official_export,
    execute_business_shipment_allocation,
    list_business_commercial_invoice_files,
    preview_business_flow_validation,
)
from mu_contract_api.modules.documents.execution import DocumentExecutionError
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceError
from mu_contract_api.modules.platform.permissions import DocumentExecutionPermissionError
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(prefix="/business", tags=["business"])


@router.post("/validation/preview")
@storage_access("database_read")
def business_validation_preview(
    payload: BusinessValidationPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return preview_business_flow_validation(payload, session_factory=session_factory).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BusinessWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contract-attachments/from-purchase-order/execute")
@storage_access("file_write")
def business_contract_attachment_execute(
    payload: BusinessAttachmentExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return execute_business_attachment(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BusinessWorkflowError, ManualReviewEvidenceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DocumentExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/shipments/from-purchase-order/allocate/execute")
def business_shipment_allocation_execute(
    payload: BusinessShipmentAllocationExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    try:
        return execute_business_shipment_allocation(payload, session_factory=session_factory).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BusinessWorkflowError, ManualReviewEvidenceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/commercial-invoices/from-shipment/execute")
@storage_access("file_write")
def business_commercial_invoice_execute(
    payload: BusinessCommercialInvoiceExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return execute_business_commercial_invoice(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BusinessWorkflowError, ManualReviewEvidenceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (DocumentExecutionError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/commercial-invoices/from-shipment/files")
@storage_access("file_read")
def business_commercial_invoice_files(
    payload: BusinessCommercialInvoiceFileListRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return list_business_commercial_invoice_files(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/official-exports/from-shipment/execute")
@storage_access("file_write")
def business_official_export_execute(
    payload: BusinessOfficialExportExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, object]:
    try:
        return execute_business_official_export(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (BusinessWorkflowError, ManualReviewEvidenceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (DocumentExecutionError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
