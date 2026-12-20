from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerConflict,
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.auth import AuthSessionOutput
from mu_contract_api.modules.platform.auth_dependency import require_operator
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.shipments.invoice_line_removal import InvoiceLineDeleteRequest, remove_invoice_line
from mu_contract_api.modules.shipments.invoice_numbers import InvoiceNumberConflictError
from mu_contract_api.modules.shipments.invoice_freight_table import FreightTableSave, preview_freight_table, save_freight_table
from mu_contract_api.modules.shipments.invoice_documents import (
    download_invoice_batch_file,
    generate_invoice_batch_files,
    list_invoice_batch_files,
    replace_invoice_batch_customer_packing_detail,
)
from mu_contract_api.modules.shipments.general_document_tasks import (
    GeneralDocumentsRequest, generate_general_documents, preview_general_documents,
)
from mu_contract_api.modules.shipments.line_images import ShipmentLineImagesRequest, ShipmentLineImagesSave, get_shipment_line_images, save_shipment_line_images, preview_shipment_line_images
from fastapi.responses import JSONResponse
from mu_contract_api.modules.customers.router import get_muledger_customer_client
from mu_contract_api.modules.customers.profiles import CustomerProfileError
from mu_contract_api.modules.sync.muledger_client import MULEDGERClient
from mu_contract_api.modules.shipments.invoice_customer_profiles import (
    InvoiceCustomerPrepareRequest, InvoiceCustomerTextUpdate, prepare_invoice_customer_profiles, save_invoice_customer_text,
)
from mu_contract_api.modules.shipments.invoice_batches import (
    InvoiceBatchConflictError,
    InvoiceBatchNotFoundError,
    InvoiceBatchValidationError,
    confirm_invoice_version,
    delete_invoice_batch,
    get_invoice_batch,
    list_invoice_batches,
    refresh_invoice_products,
    save_invoice_header,
    save_invoice_line,
    save_invoice_order,
    preview_invoice_order,
    preview_invoice_order_labels,
)
from mu_contract_api.modules.shipments.shipment_orders import (
    ShipmentOrderConflictError,
    ShipmentOrderNotFoundError,
    ShipmentOrderValidationError,
    add_worklist_rows_to_shipment,
    confirm_shipment_order,
    delete_shipment_line,
    delete_shipment_order,
    get_shipment_order,
    list_shipment_orders,
    preview_shipment_order_delete,
    save_shipment_header,
    save_shipment_group_order,
    preview_shipment_group_order,
    save_shipment_line,
)
from mu_contract_api.modules.shipments.workflow_schemas import (
    InvoiceBatchDeleteRequest,
    InvoiceBatchDetailRequest,
    InvoiceBatchFileDownloadRequest,
    InvoiceBatchFileListRequest,
    InvoiceBatchGenerateRequest,
    InvoiceBatchHeaderPatch,
    InvoiceBatchPageRequest,
    InvoiceBatchPackingDetailReplaceRequest,
    InvoiceConfirmRequest,
    InvoiceLinePatch,
    InvoiceOrderPatch,
    InvoiceOrderLabelsPatch,
    InvoiceProductRefreshRequest,
    ShipmentAddLinesRequest,
    ShipmentConfirmRequest,
    ShipmentDeleteRequest,
    ShipmentHeaderPatch,
    ShipmentGroupOrderPatch,
    ShipmentLineMutation,
    ShipmentLinePatch,
    ShipmentOrderDetailRequest,
    ShipmentOrderPageRequest,
    WorklistDeleteRequest,
    WorklistDuplicateRequest,
    WorklistForceCompleteRequest,
    WorklistForceToggleBatchRequest,
    WorklistGroupChildrenRequest,
    WorklistGroupDeleteRequest,
    WorklistGroupPageRequest,
    WorklistGroupPinRequest,
    WorklistCustomerSearchRequest,
    WorklistImportCandidateRequest,
    WorklistImportRequest,
    WorklistManualCreateRequest,
    WorklistPageRequest,
    WorklistRowPatch,
    WorklistSearchRequest,
    WorklistSelectionResolveRequest,
)
from mu_contract_api.modules.shipments.worklist_flow import (
    WorklistFlowConflictError,
    WorklistFlowNotFoundError,
    WorklistFlowValidationError,
    create_manual_worklist_row,
    delete_worklist_group,
    delete_worklist_row,
    duplicate_worklist_row,
    import_worklist_rows,
    list_import_candidates,
    list_worklist_customer_options,
    list_worklist_group_children,
    list_worklist_groups_page,
    list_worklist_page,
    resolve_worklist_selection,
    save_worklist_row,
    set_worklist_force_completed,
    set_worklist_group_pin,
    toggle_worklist_force_completed_batch,
)
from mu_contract_api.modules.shipments.worklist_search import search_worklist
from mu_contract_api.modules.shipments.carton_settings import (
    CartonSettingsDetailRequest, CartonSettingsRequest, carton_settings,
)


router = APIRouter(prefix="/shipments/workflow", tags=["shipment-workflow"])


@router.post("/carton-settings/detail")
@storage_access("database_read")
def shipment_carton_settings_detail(payload: CartonSettingsDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: carton_settings(payload, session_factory=session_factory, mode="detail"))


@router.post("/carton-settings/preview")
@storage_access("database_read")
def shipment_carton_settings_preview(payload: CartonSettingsRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: carton_settings(payload, session_factory=session_factory, mode="preview"))


@router.post("/carton-settings/save")
def shipment_carton_settings_save(payload: CartonSettingsRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: carton_settings(payload, session_factory=session_factory, mode="save"))


@router.post("/worklist/page")
@storage_access("database_read")
def shipment_workflow_worklist_page(
    payload: WorklistPageRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_worklist_page(payload, session_factory=session_factory))


@router.post("/worklist/import-candidates")
@storage_access("database_read")
def shipment_workflow_worklist_import_candidates(
    payload: WorklistImportCandidateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_import_candidates(payload, session_factory=session_factory))


@router.post("/worklist/customers/search")
@storage_access("database_read")
def shipment_workflow_worklist_customers_search(
    payload: WorklistCustomerSearchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> list[dict[str, Any]]:
    return [
        item.model_dump(mode="json")
        for item in list_worklist_customer_options(payload, session_factory=session_factory)
    ]


@router.post("/worklist/import")
def shipment_workflow_worklist_import(
    payload: WorklistImportRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: import_worklist_rows(payload, session_factory=session_factory))


@router.post("/worklist/rows/manual-create")
def shipment_workflow_worklist_manual_create(
    payload: WorklistManualCreateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: create_manual_worklist_row(payload, session_factory=session_factory))


@router.post("/worklist/groups/page")
@storage_access("database_read")
def shipment_workflow_worklist_groups_page(
    payload: WorklistGroupPageRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_worklist_groups_page(payload, session_factory=session_factory))


@router.post("/worklist/groups/children")
@storage_access("database_read")
def shipment_workflow_worklist_groups_children(
    payload: WorklistGroupChildrenRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_worklist_group_children(payload, session_factory=session_factory))


@router.post("/worklist/search")
@storage_access("database_read")
def shipment_workflow_worklist_search(
    payload: WorklistSearchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: search_worklist(payload, session_factory=session_factory))


@router.post("/worklist/selection/resolve")
@storage_access("database_read")
def shipment_workflow_worklist_selection_resolve(
    payload: WorklistSelectionResolveRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: resolve_worklist_selection(payload, session_factory=session_factory))


@router.post("/worklist/groups/delete")
def shipment_workflow_worklist_groups_delete(
    payload: WorklistGroupDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: delete_worklist_group(payload, session_factory=session_factory))


@router.post("/worklist/groups/pin")
def shipment_workflow_worklist_groups_pin(
    payload: WorklistGroupPinRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: set_worklist_group_pin(payload, session_factory=session_factory))


@router.post("/worklist/rows/save")
def shipment_workflow_worklist_row_save(
    payload: WorklistRowPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: save_worklist_row(payload, session_factory=session_factory))


@router.post("/worklist/rows/duplicate")
def shipment_workflow_worklist_row_duplicate(
    payload: WorklistDuplicateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: duplicate_worklist_row(payload, session_factory=session_factory))


@router.post("/worklist/rows/delete")
def shipment_workflow_worklist_row_delete(
    payload: WorklistDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: delete_worklist_row(payload, session_factory=session_factory))


@router.post("/worklist/rows/force-complete")
def shipment_workflow_worklist_row_force_complete(
    payload: WorklistForceCompleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: set_worklist_force_completed(payload, session_factory=session_factory))


@router.post("/worklist/rows/force-toggle-batch")
def shipment_workflow_worklist_rows_force_toggle_batch(
    payload: WorklistForceToggleBatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(
        lambda: toggle_worklist_force_completed_batch(
            payload,
            session_factory=session_factory,
        )
    )


@router.post("/orders/page")
@storage_access("database_read")
def shipment_workflow_orders_page(
    payload: ShipmentOrderPageRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_shipment_orders(payload, session_factory=session_factory))


@router.post("/orders/detail")
@storage_access("database_read")
def shipment_workflow_orders_detail(
    payload: ShipmentOrderDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: get_shipment_order(payload, session_factory=session_factory))


@router.post("/orders/delete-preview")
def shipment_workflow_orders_delete_preview(
    payload: ShipmentOrderDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: preview_shipment_order_delete(payload, session_factory=session_factory))


@router.post("/orders/add-lines")
def shipment_workflow_orders_add_lines(
    payload: ShipmentAddLinesRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: add_worklist_rows_to_shipment(payload, session_factory=session_factory))


@router.post("/orders/header/save")
def shipment_workflow_orders_header_save(
    payload: ShipmentHeaderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: save_shipment_header(payload, session_factory=session_factory))


@router.post("/orders/group-order/save")
def shipment_workflow_orders_group_order_save(
    payload: ShipmentGroupOrderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: save_shipment_group_order(payload, session_factory=session_factory))


@router.post("/orders/group-order/preview")
@storage_access("database_read")
def shipment_workflow_orders_group_order_preview(
    payload: ShipmentGroupOrderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: preview_shipment_group_order(payload, session_factory=session_factory))


@router.post("/orders/lines/save")
def shipment_workflow_orders_line_save(
    payload: ShipmentLinePatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: save_shipment_line(payload, session_factory=session_factory))


@router.post("/orders/lines/images")
@storage_access("database_read")
def shipment_workflow_orders_line_images(
    payload: ShipmentLineImagesRequest,
    response: Response,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return _call(lambda: get_shipment_line_images(payload, session_factory=session_factory))


@router.post("/orders/lines/images/save")
@storage_access("file_write")
def shipment_workflow_orders_line_images_save(
    payload: ShipmentLineImagesSave,
    actor: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: save_shipment_line_images(payload, actor_account_id=actor.account_id, session_factory=session_factory))


@router.post("/orders/lines/images/preview")
@storage_access("database_read")
def shipment_workflow_orders_line_images_preview(
    payload: ShipmentLineImagesSave,
    actor: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: preview_shipment_line_images(payload, actor_account_id=actor.account_id, session_factory=session_factory))


@router.post("/orders/lines/delete")
def shipment_workflow_orders_line_delete(
    payload: ShipmentLineMutation,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: delete_shipment_line(payload, session_factory=session_factory))


@router.post("/orders/confirm")
def shipment_workflow_orders_confirm(
    payload: ShipmentConfirmRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: confirm_shipment_order(payload, session_factory=session_factory))


@router.post("/orders/delete")
@storage_access("file_write")
def shipment_workflow_orders_delete(
    payload: ShipmentDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return _call(
        lambda: delete_shipment_order(
            payload,
            session_factory=session_factory,
            storage=storage,
            recovery_days=settings.file_recovery_days,
        )
    )


@router.post("/invoice-batches/page")
@storage_access("database_read")
def shipment_workflow_invoice_batches_page(
    payload: InvoiceBatchPageRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_invoice_batches(payload, session_factory=session_factory))


@router.post("/invoice-batches/detail")
@storage_access("database_read")
def shipment_workflow_invoice_batches_detail(
    payload: InvoiceBatchDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: get_invoice_batch(payload, session_factory=session_factory))


@router.post('/invoice-batches/order/preview')
@storage_access('database_read')
def shipment_workflow_invoice_order_preview(
    payload: InvoiceOrderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: preview_invoice_order(payload, session_factory=session_factory))


@router.post('/invoice-batches/order/save')
def shipment_workflow_invoice_order_save(
    payload: InvoiceOrderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: save_invoice_order(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/order-labels/preview")
@storage_access("database_read")
def shipment_workflow_invoice_order_labels_preview(
    payload: InvoiceOrderLabelsPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: preview_invoice_order_labels(payload, session_factory=session_factory))


@router.post("/invoice-batches/header/save")
def shipment_workflow_invoice_batches_header_save(
    payload: InvoiceBatchHeaderPatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: save_invoice_header(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/lines/save")
def shipment_workflow_invoice_batches_line_save(
    payload: InvoiceLinePatch,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: save_invoice_line(payload, session_factory=session_factory), session_factory)





@router.post("/invoice-batches/lines/delete-preview")
@storage_access("database_read")
def invoice_line_delete_preview(payload: InvoiceLineDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: remove_invoice_line(payload, session_factory=session_factory, preview=True))


@router.post("/invoice-batches/lines/delete")
def invoice_line_delete(payload: InvoiceLineDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _invoice_write_call(lambda: remove_invoice_line(payload, session_factory=session_factory), session_factory)

@router.post("/invoice-batches/lines/refresh-products")
def shipment_workflow_invoice_batches_lines_refresh_products(
    payload: InvoiceProductRefreshRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: refresh_invoice_products(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/customers/text")
@storage_access("database_write")
def shipment_workflow_invoice_customer_text(
    payload: InvoiceCustomerTextUpdate,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: save_invoice_customer_text(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/customers/prepare")
@storage_access("database_write")
async def shipment_workflow_invoice_customers_prepare(
    payload: InvoiceCustomerPrepareRequest,
    client: MULEDGERClient = Depends(get_muledger_customer_client),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> Any:
    try:
        return await prepare_invoice_customer_profiles(payload, client=client, session_factory=session_factory)
    except CustomerProfileError as exc:
        return JSONResponse({"error": exc.error}, status_code=exc.status)
    except (InvoiceBatchConflictError, InvoiceBatchValidationError, InvoiceBatchNotFoundError) as exc:
        return _call(lambda exc=exc: _raise_customer_profile_error(exc))


def _raise_customer_profile_error(exc):
    raise exc


@router.post("/invoice-batches/freight-table/preview")
@storage_access("database_read")
def invoice_freight_table_preview(payload: FreightTableSave,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: preview_freight_table(payload, session_factory=session_factory))


@router.post('/invoice-batches/order-conflicts/preview')
@storage_access('database_read')
def invoice_order_conflicts_preview(payload: InvoiceBatchDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings)):
    from mu_contract_api.modules.invoice_sync.order_conflicts import preview_order_conflicts
    try:
        return preview_order_conflicts(payload.invoice_batch_id, session_factory=session_factory, settings=settings)
    except InvoiceBatchNotFoundError as exc:
        raise HTTPException(404,detail=str(exc)) from exc


@router.post("/invoice-batches/freight-table/save")
def invoice_freight_table_save(payload: FreightTableSave,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _invoice_write_call(lambda: save_freight_table(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/confirm")
def shipment_workflow_invoice_batches_confirm(
    payload: InvoiceConfirmRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _invoice_write_call(lambda: confirm_invoice_version(payload, session_factory=session_factory), session_factory)


@router.post("/invoice-batches/delete-preview")
@storage_access("database_read")
def shipment_workflow_invoice_delete_preview(
    payload: InvoiceBatchDeleteRequest,
    settings: Settings = Depends(get_settings),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    from .invoice_deletion import preview_delete
    return _call(lambda: preview_delete(payload, session_factory=session_factory, settings=settings))


@router.post("/invoice-batches/delete")
@storage_access("file_write")
def shipment_workflow_invoice_batches_delete(
    payload: InvoiceBatchDeleteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return _call(
        lambda: delete_invoice_batch(
            payload,
            settings=settings,
            session_factory=session_factory,
            storage=storage,
            recovery_days=settings.file_recovery_days,
        )
    )


@router.post("/invoice-batches/prepayments/preview")
@storage_access("database_read")
def shipment_workflow_invoice_prepayments_preview(
    payload: InvoiceBatchDetailRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from mu_contract_api.modules.invoice_sync.prepayment_preview import preview_invoice_payments
    from mu_contract_api.modules.invoice_sync.prepayment_client import PrepaymentError
    try:
        return preview_invoice_payments(payload.invoice_batch_id, session_factory=session_factory, settings=settings)
    except PrepaymentError as exc:
        return {"enabled": True, "state": "unavailable", "message": exc.operator_message}
    except ValueError:
        # Unknown funds are not zero and do not block normal editing/autosave.
        return {"enabled": True, "state": "unavailable", "message": "暂时无法核对预付款，请稍后重试；明细仍可继续编辑"}


@router.post("/invoice-batches/generate")
@storage_access("file_write")
def shipment_workflow_invoice_batches_generate(
    payload: InvoiceBatchGenerateRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return _call(
        lambda: generate_invoice_batch_files(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            require_credit_insurance=settings.collaboration_enabled and settings.collaboration_credit_required,
            prepayment_enabled=settings.muledger_prepayment_enabled,
        )
    )


@router.post("/invoice-batches/files")
@storage_access("database_read")
def shipment_workflow_invoice_batches_files(
    payload: InvoiceBatchFileListRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(lambda: list_invoice_batch_files(payload, session_factory=session_factory))


@router.post("/invoice-batches/general-documents/preview")
@storage_access("database_read")
def invoice_general_documents_preview(payload: GeneralDocumentsRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: preview_general_documents(payload, session_factory=session_factory))


@router.post("/invoice-batches/general-documents/generate")
@storage_access("file_write")
def invoice_general_documents_generate(payload: GeneralDocumentsRequest,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    return _call(lambda: generate_general_documents(payload, session_factory=session_factory,
        actor_account_id=operator.account_id))


@router.post("/invoice-batches/packing-details/replace")
@storage_access("file_write")
def shipment_workflow_invoice_batches_packing_detail_replace(
    payload: InvoiceBatchPackingDetailReplaceRequest,
    operator: AuthSessionOutput = Depends(require_operator),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return _call(
        lambda: replace_invoice_batch_customer_packing_detail(
            payload,
            actor_account_id=operator.account_id,
            session_factory=session_factory,
        )
    )


@router.post("/invoice-batches/files/download")
@storage_access("file_read")
def shipment_workflow_invoice_batches_file_download(
    payload: InvoiceBatchFileDownloadRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    return _call(
        lambda: download_invoice_batch_file(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        )
    )


def _invoice_write_call(factory: Callable[[], Any], session_factory) -> dict[str, Any]:
    from mu_contract_api.modules.customers.mark_projections import invoice_detail
    # The mutator has committed and closed its session before the read-only
    # projection. Never put a remote master-data lookup inside its write lock.
    def project():
        result = factory()
        if session_factory.kw.get("info", {}).get("staff"):
            return result
        if hasattr(result, "detail"):
            return result.model_copy(update={"detail":invoice_detail(result.detail,session_factory=session_factory)})
        return invoice_detail(result,session_factory=session_factory)
    return _call(project)


def _call(factory: Callable[[], Any]) -> dict[str, Any]:
    from ..customers.master_marks import MasterMarkUnavailable

    try:
        result = factory()
    except MasterMarkUnavailable as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except CustomerProfileError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except (WorklistFlowNotFoundError, ShipmentOrderNotFoundError, InvoiceBatchNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (FileUploadStateConflict, FileLedgerConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (WorklistFlowConflictError, ShipmentOrderConflictError, InvoiceBatchConflictError, InvoiceNumberConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (WorklistFlowValidationError, ShipmentOrderValidationError, InvoiceBatchValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result.model_dump(mode="json")
