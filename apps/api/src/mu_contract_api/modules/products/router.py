import base64
import hashlib
import re
from urllib.parse import quote
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
    get_storage_service,
)
from mu_contract_api.modules.documents.execution import DocumentExecutionError
from mu_contract_api.modules.file_storage.repository import (
    ActiveFileVersion,
    FileLedgerConflict,
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
    get_active_version_by_storage_path,
)
from mu_contract_api.modules.file_storage.responses import serve_storage_path_response, serve_version_response
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.file_storage.schemas import (
    FileOwner,
    PublishRequest,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceError
from mu_contract_api.modules.platform.permissions import DocumentExecutionPermissionError
from mu_contract_api.modules.platform.storage import LocalStorageService, normalize_storage_path
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.platform.storage_runtime import StorageUnavailableError
from mu_contract_api.modules.products.catalog import (
    copy_product_for_manual_item_no,
    create_product_for_manual_item_no,
    delete_product_attachment_customization,
    get_product_maintenance_detail,
    list_product_attachment_customizations,
    list_product_catalog_categories,
    list_product_catalog,
    list_product_catalog_cursor_page,
    list_product_catalog_summary,
    update_product_maintenance,
    upsert_product_business_defaults,
)
from mu_contract_api.modules.products.category_attachment_defaults import (
    get_category_attachment_default,
    get_category_display_preference,
    save_category_attachment_default,
    save_category_display_preference,
)
from mu_contract_api.modules.products.attachment_assets import (
    AttachmentAssetError,
    AttachmentAssetResult,
    store_attachment_asset,
    store_attachment_asset_bytes,
)
from mu_contract_api.modules.products.image_thumbnails import (
    AttachmentAssetThumbnailError,
    attachment_asset_thumbnail_bytes,
    product_photo_thumbnail_bytes,
)
from mu_contract_api.modules.products.contract_graphics import (
    ContractGraphicAssetError,
    batch_contract_graphic_candidates,
    list_contract_graphic_assets,
    render_contract_graphic_preview_bytes,
    soft_delete_contract_graphic_asset,
    upsert_contract_attachment_template,
    upsert_contract_graphic_asset,
)
from mu_contract_api.modules.products.models import (
    ContractGraphicAsset,
    ContractGraphicAssetVersion,
    ProductPhoto,
)
from mu_contract_api.modules.products.transactions import get_product_transaction_history
from mu_contract_api.modules.products.deletion import execute_product_deletion, preview_product_deletion
from mu_contract_api.modules.products.schemas import (
    ProductCategoryAttachmentDefaultInput,
    ProductCategoryDisplayPreferenceInput,
    ProductDeleteBatchRequest,
    ProductMaintenanceUpdateInput,
    ProductOverrideInput,
)
from mu_contract_api.modules.products.schemas import ContractAttachmentTemplateInput, ContractGraphicAssetUpsertInput, ContractGraphicCandidatesInput
from mu_contract_api.modules.products.documents import (
    ProductTemplateDocumentDraftInput,
    ProductTemplateDocumentError,
    ProductTemplateDocumentExecuteInput,
    execute_product_template_document_generation,
    generate_product_template_document_pdf_preview,
    generate_product_template_document_preview,
)
from mu_contract_api.modules.products.field_dictionary import get_field_dictionary
from mu_contract_api.modules.products.readiness import (
    ProductReadinessBatchRequest,
    ProductReadinessRequest,
    preview_product_readiness,
    preview_product_readiness_batch,
)
from mu_contract_api.modules.products.sync import (
    build_product_sync_config_output,
)
from mu_contract_api.modules.products.translations import (
    ProductTranslationConfirmRequest,
    ProductTranslationExecuteRequest,
    ProductTranslationPreviewRequest,
    confirm_product_translations,
    execute_product_translations,
    preview_product_translations,
)
from mu_contract_api.modules.products.template_profiles import (
    TemplateProfileExecuteInput,
    TemplateProfileRecommendationError,
    TemplateProfileUpsertInput,
    TemplateRuleBatchExecuteInput,
    TemplateRuleBatchUpsertInput,
    TemplateRuleExecuteInput,
    TemplateRuleUpsertInput,
    execute_template_profile_upsert,
    execute_template_rule_batch_upsert,
    execute_template_rule_upsert,
    list_template_profiles,
    list_template_rules,
    preview_template_rule_batch_upsert,
    preview_template_profile_upsert,
    preview_template_rule_upsert,
    recommend_template_profile,
)

router = APIRouter(prefix="/products", tags=["products"])

PRODUCT_IMPORT_RETIRED_MESSAGE = "产品导入入口已停用，请通过产品库复制或新建后维护。"
PRODUCT_MAINTENANCE_IMPORT_RETIRED_MESSAGE = "产品维护 Excel 导入已停用，请在产品库中复制或新建后直接维护。"
PRODUCT_SYNC_RETIRED_MESSAGE = "产品同步导入已停用，请通过产品库复制或新建后维护。"


class TemplateProfileRecommendationRequest(BaseModel):
    product_id: str
    document_kind: str
    customer_id: str | None = None


class ProductAttachmentAssetUploadRequest(BaseModel):
    product_id: str
    file_name: str
    content_base64: str
    content_type: str = "image/png"
    kind: str = "attachment"


@router.post("/delete/preview")
@storage_access("database_read")
def product_delete_preview(
    payload: ProductDeleteBatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return preview_product_deletion(
            product_ids=payload.product_ids,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/delete/execute")
@storage_access("file_write")
def product_delete_execute(
    payload: ProductDeleteBatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return execute_product_deletion(
            product_ids=payload.product_ids,
            session_factory=session_factory,
            requested_by_account_id=payload.requested_by_account_id,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/field-dictionary")
def field_dictionary() -> dict[str, list[dict[str, Any]]]:
    return {"fields": [field.__dict__ for field in get_field_dictionary()]}


@router.get("/catalog")
def product_catalog(
    query: str | None = Query(default=None),
    category: str | None = Query(default=None),
    customer_key: str | None = Query(default=None),
    maintenance_filter: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_product_catalog(
        session_factory=session_factory,
        query=query,
        category=category,
        customer_key=customer_key,
        maintenance_filter=maintenance_filter,
        limit=limit,
        offset=offset,
    ).model_dump(mode="json")


@router.get("/catalog/page")
def product_catalog_page(
    query: str | None = Query(default=None),
    category: str | None = Query(default=None),
    customer_key: str | None = Query(default=None),
    maintenance_filter: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    search_scope: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_product_catalog_cursor_page(
        session_factory=session_factory,
        query=query,
        category=category,
        customer_key=customer_key,
        maintenance_filter=maintenance_filter,
        sort=sort,
        search_scope=search_scope,
        limit=limit,
        cursor=cursor,
    ).model_dump(mode="json")


@router.get("/catalog/summary")
def product_catalog_summary(
    query: str | None = Query(default=None),
    category: str | None = Query(default=None),
    customer_key: str | None = Query(default=None),
    maintenance_filter: str | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_product_catalog_summary(
        session_factory=session_factory,
        query=query,
        category=category,
        customer_key=customer_key,
        maintenance_filter=maintenance_filter,
    ).model_dump(mode="json")


@router.get("/catalog/categories")
def product_catalog_categories(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_product_catalog_categories(session_factory=session_factory).model_dump(mode="json")


@router.get("/attachment-standards")
@storage_access("database_read")
def owned_attachment_standards(session_factory: sessionmaker[Session] = Depends(get_database_session_factory)):
    from .standards import Standard, actor, can_edit
    with session_factory() as db:
        if not actor(db) or not can_edit(db.info["staff"]):
            raise HTTPException(403, "无权管理品类标准")
        return {"items": [{"id": row.id, "category": row.category, "scope": row.audience["mode"]}
                          for row in db.scalars(select(Standard).where(
                              Standard.owner_account_id == actor(db)).order_by(Standard.category))]}


@router.get("/contract-attachment-category-defaults/{category}")
def contract_attachment_category_default_get(
    category: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return get_category_attachment_default(
            session_factory=session_factory,
            category=category,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/contract-attachment-category-defaults/{category}")
def contract_attachment_category_default_update(
    category: str,
    payload: ProductCategoryAttachmentDefaultInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return save_category_attachment_default(
            session_factory=session_factory,
            category=category,
            payload=payload,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/category-display-preferences/{category}")
def category_display_preference_get(
    category: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return get_category_display_preference(
            session_factory=session_factory,
            category=category,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/category-display-preferences/{category}")
def category_display_preference_update(
    category: str,
    payload: ProductCategoryDisplayPreferenceInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return save_category_display_preference(
            session_factory=session_factory,
            category=category,
            payload=payload,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/maintenance-template.xlsx")
@storage_access("file_read")
def product_maintenance_template(
) -> StreamingResponse:
    raise HTTPException(status_code=410, detail=PRODUCT_MAINTENANCE_IMPORT_RETIRED_MESSAGE)


@router.post("/maintenance-import/preview")
def product_maintenance_import_preview(
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail=PRODUCT_MAINTENANCE_IMPORT_RETIRED_MESSAGE)


@router.post("/maintenance-import/confirm")
def product_maintenance_import_confirm(
) -> dict[str, Any]:
    raise HTTPException(status_code=410, detail=PRODUCT_MAINTENANCE_IMPORT_RETIRED_MESSAGE)


@router.put("/{product_id}/business-defaults")
def product_business_defaults_update(
    product_id: str,
    payload: ProductOverrideInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return upsert_product_business_defaults(
            session_factory=session_factory,
            product_id=product_id,
            payload=payload,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{product_id}/maintenance")
def product_maintenance_detail(
    product_id: str,
    customer_key: str | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return get_product_maintenance_detail(
            session_factory=session_factory,
            product_id=product_id,
            customer_key=customer_key,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{product_id}/attachment-customizations")
def product_attachment_customizations(
    product_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return list_product_attachment_customizations(
            session_factory=session_factory,
            product_id=product_id,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{product_id}/attachment-customizations")
def product_attachment_customization_delete(
    product_id: str,
    customer_key: str = Query(...),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return delete_product_attachment_customization(
            session_factory=session_factory,
            product_id=product_id,
            customer_key=customer_key,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{product_id}/transaction-history")
def product_transaction_history(
    product_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return get_product_transaction_history(
        session_factory=session_factory,
        product_id=product_id,
    ).model_dump(mode="json")


@router.put("/{product_id}/maintenance")
def product_maintenance_update(
    product_id: str,
    payload: ProductMaintenanceUpdateInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return update_product_maintenance(
            session_factory=session_factory,
            product_id=product_id,
            payload=payload,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{product_id}/copy")
def product_copy_for_manual_item_no(
    product_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return copy_product_for_manual_item_no(
            session_factory=session_factory,
            source_product_id=product_id,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/new")
def product_create_for_manual_item_no(
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return create_product_for_manual_item_no(
        session_factory=session_factory,
    ).model_dump(mode="json")


@router.delete("/{product_id}")
@storage_access("file_write")
def product_soft_delete(
    product_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return execute_product_deletion(
            product_ids=[product_id],
            session_factory=session_factory,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/attachment-assets/upload")
@storage_access("file_write")
def product_attachment_asset_upload(
    payload: ProductAttachmentAssetUploadRequest,
    request: Request,
    storage: LocalStorageService = Depends(get_storage_service),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="content_base64 must be valid base64") from exc
    try:
        stored = store_attachment_asset_bytes(
            content,
            file_name=payload.file_name,
            content_type=payload.content_type,
            product_id=payload.product_id,
            kind=payload.kind,
            storage=storage,
        )
        _publish_compatibility_attachment_asset(
            session_factory=session_factory,
            file_service=file_service,
            product_id=payload.product_id,
            kind=payload.kind,
            content_type=payload.content_type,
            content=content,
            stored=stored,
            actor_account_id=_request_actor_account_id(request),
        )
    except AttachmentAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc
    return {
        "storage_path": stored.storage_path,
        "file_name": stored.file_name,
        "file_size": stored.file_size,
        "file_hash": stored.file_hash,
        "asset_url": f"/products/attachment-assets/file?storage_path={stored.storage_path}",
    }


@router.post("/attachment-assets/upload-binary")
@storage_access("file_write")
def product_attachment_asset_binary_upload(
    request: Request,
    file: UploadFile = File(...),
    product_id: str = Form(...),
    kind: str = Form(default="attachment"),
    storage: LocalStorageService = Depends(get_storage_service),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        stored = store_attachment_asset(
            file,
            product_id,
            kind,
            storage,
            request_id=request.headers.get("x-request-id"),
        )
        _publish_compatibility_attachment_asset(
            session_factory=session_factory,
            file_service=file_service,
            product_id=product_id,
            kind=kind,
            content_type=file.content_type or "application/octet-stream",
            content=storage.read_file(stored.storage_path),
            stored=stored,
            actor_account_id=_request_actor_account_id(request),
        )
        return stored.model_dump(mode="json")
    except AttachmentAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ReplicaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=exc.reason_code) from exc


def _publish_compatibility_attachment_asset(
    *,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService,
    product_id: str,
    kind: str,
    content_type: str,
    content: bytes,
    stored: AttachmentAssetResult,
    actor_account_id: str | None,
) -> None:
    normalized_kind = kind.strip().lower().replace("_", "-")
    role = {
        "packing": "packing_image",
        "side-mark": "side_mark_image",
    }.get(normalized_kind, "product_image")
    owner_scope = hashlib.sha256(
        f"{product_id}:{normalized_kind}".encode("utf-8")
    ).hexdigest()
    with session_factory() as session:
        published = file_service.publish_bytes(
            session,
            request=PublishRequest(
                logical_path=stored.storage_path,
                file_name=stored.file_name,
                content_type=content_type,
                operation_scope=f"compat-product-attachment:{owner_scope}",
                idempotency_key=stored.file_hash,
                actor_account_id=actor_account_id,
                owner=FileOwner(
                    object_type="product",
                    object_id=product_id,
                    role=role,
                    link_key=f"content:{stored.file_hash}",
                ),
            ),
            content=content,
        )
        published.object.linked_object_type = "product"
        published.object.linked_object_id = product_id
        session.commit()


def _request_actor_account_id(request: Request) -> str | None:
    operator = getattr(request.state, "operator", None)
    account_id = getattr(operator, "account_id", None)
    return str(account_id) if account_id else None


@router.get("/contract-graphic-assets")
def product_contract_graphic_assets(
    query: str | None = Query(default=None),
    customer_key: str | None = Query(default=None),
    product_id: str | None = Query(default=None),
    item_no: str | None = Query(default=None),
    category: str | None = Query(default=None),
    module: str | None = Query(default=None),
    include_inactive: bool = Query(default=False),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return list_contract_graphic_assets(
        session_factory=session_factory,
        query=query,
        customer_key=customer_key,
        product_id=product_id,
        item_no=item_no,
        category=category,
        module=module,
        include_inactive=include_inactive,
    ).model_dump(mode="json")


@router.post("/contract-graphic-assets/candidates")
@storage_access("database_read")
def product_contract_graphic_candidates(
    payload: ContractGraphicCandidatesInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return batch_contract_graphic_candidates(session_factory=session_factory, payload=payload)


@router.post("/contract-graphic-assets/upsert")
@storage_access("file_write")
def product_contract_graphic_asset_upsert(
    payload: ContractGraphicAssetUpsertInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    try:
        return upsert_contract_graphic_asset(
            payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
        ).model_dump(mode="json")
    except ContractGraphicAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileLedgerNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileUploadOwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileUploadStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/contract-graphic-assets/{asset_id}")
@storage_access("file_write")
def product_contract_graphic_asset_soft_delete(
    asset_id: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return soft_delete_contract_graphic_asset(
            session_factory=session_factory,
            asset_id=asset_id,
            recovery_days=settings.file_recovery_days,
        ).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/contract-attachment-templates/upsert")
def product_contract_attachment_template_upsert(
    payload: ContractAttachmentTemplateInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return upsert_contract_attachment_template(
            payload,
            session_factory=session_factory,
        ).model_dump(mode="json")
    except ContractGraphicAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/contract-graphic-assets/file")
@storage_access("file_read")
def product_contract_graphic_asset_file(
    storage_path: str,
    request: Request,
    storage: LocalStorageService = Depends(get_storage_service),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
):
    try:
        normalized = normalize_storage_path(storage_path.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="storage_path 不是合同附页图形资产") from exc
    if not normalized.startswith("generated/contract-graphic-assets/"):
        raise HTTPException(status_code=400, detail="storage_path 不是合同附页图形资产")
    if session_factory.kw.get("info", {}).get("staff"):
        with session_factory() as session:
            reference = session.scalar(
                select(ContractGraphicAssetVersion).where(
                    (ContractGraphicAssetVersion.original_storage_path == normalized)
                    | (ContractGraphicAssetVersion.preview_storage_path == normalized)
                )
            )
            if not reference or not session.get(ContractGraphicAsset, reference.asset_id):
                raise HTTPException(404, "图形资产文件不存在")
    if "/original/" in normalized:
        return serve_storage_path_response(
            request=request,
            session_factory=session_factory,
            service=file_service,
            storage_path=normalized,
            disposition="inline",
            expires_seconds=settings.r2_presign_seconds,
        )
    with session_factory() as session:
        version = session.scalar(
            select(ContractGraphicAssetVersion).where(
                ContractGraphicAssetVersion.preview_storage_path == normalized
            )
        )
        asset = session.get(ContractGraphicAsset, version.asset_id) if version is not None else None
        if version is None or asset is None:
            raise HTTPException(status_code=404, detail="图形资产文件不存在")
        try:
            content = storage.read_file(normalized)
        except (FileNotFoundError, StorageUnavailableError):
            resolved = get_active_version_by_storage_path(session, version.original_storage_path)
            if resolved is None:
                raise HTTPException(status_code=404, detail="图形资产原文件版本不存在")
            try:
                with file_service.open_verified(session, resolved.version.id) as source:
                    original_content = source.read()
            except ReplicaUnavailableError as exc:
                raise HTTPException(status_code=503, detail="图形资产副本暂时不可用",
                                    headers={"X-MuCont-Storage": "replica"}) from exc
            content = render_contract_graphic_preview_bytes(
                original_content,
                version.content_type,
                display_name=asset.display_name,
            )
            try:
                storage.write_file(normalized, content, file_name=version.file_name)
            except StorageUnavailableError:
                pass
    return Response(
        content=content,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie, Authorization"},
    )


@router.get("/attachment-assets/file")
@storage_access("file_read")
def product_attachment_asset_file(
    storage_path: str,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
):
    try:
        normalized = normalize_storage_path(storage_path.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="storage_path is not an attachment asset") from exc
    if not normalized.startswith("generated/product-attachment-assets/"):
        raise HTTPException(status_code=400, detail="storage_path is not an attachment asset")
    return _product_original_response(
        request=request,
        session_factory=session_factory,
        service=file_service,
        storage_path=normalized,
        disposition="inline",
        expires_seconds=settings.r2_presign_seconds,
    )


@router.get("/attachment-assets/thumbnail")
@storage_access("file_read")
def product_attachment_asset_thumbnail(
    request: Request,
    storage_path: str,
    width: int = Query(default=640, ge=1, le=960),
    height: int = Query(default=640, ge=1, le=960),
    storage: LocalStorageService = Depends(get_storage_service),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> Response:
    try:
        normalized = normalize_storage_path(storage_path.strip())
        with session_factory() as session:
            resolved = get_active_version_by_storage_path(session, normalized)
            if staff := session.info.get("staff"):
                from ..accounts.files import check_file
                if not resolved:
                    raise HTTPException(403, "无法核实图片归属")
                check_file(session,staff,resolved.object.id,resolved.version.id)
            if not resolved and session.scalar(select(StorageObjectRecord.id).where(StorageObjectRecord.storage_path == normalized)):
                raise HTTPException(404, "Image binding unavailable", headers={"Cache-Control": "private, no-store"})
            if not normalized.startswith("generated/product-attachment-assets/"):
                raise HTTPException(status_code=400, detail="Invalid attachment asset")
            redirect, headers = _thumbnail_cache(request, resolved, normalized, width, height)
            if redirect is not None:
                return redirect
            content = attachment_asset_thumbnail_bytes(
                storage=storage,
                storage_path=normalized,
                width=width,
                height=height,
                source_sha256=resolved.version.sha256 if resolved else None,
                source_loader=(
                    lambda: _read_thumbnail_original(file_service, session, resolved.version.id)
                ) if resolved else None,
            )
    except (AttachmentAssetThumbnailError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="image/webp",
        headers=headers,
    )


@router.get("/photo-file")
@storage_access("file_read")
def product_photo_file_by_storage_path(
    storage_path: str,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
):
    normalized = _normalize_product_photo_storage_path(storage_path)
    return _product_original_response(
        request=request,
        session_factory=session_factory,
        service=file_service,
        storage_path=normalized,
        disposition="inline",
        expires_seconds=settings.r2_presign_seconds,
    )


@router.get("/photo-thumbnail-file")
@storage_access("file_read")
def product_photo_thumbnail_file_by_storage_path(
    request: Request,
    storage_path: str,
    width: int = Query(default=360, ge=80, le=1200),
    height: int = Query(default=360, ge=80, le=1200),
    storage: LocalStorageService = Depends(get_storage_service),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> Response:
    normalized = _normalize_product_photo_storage_path(storage_path)
    return _product_photo_thumbnail_response(
        normalized, request=request,
        width=width,
        height=height,
        storage=storage,
        session_factory=session_factory,
        file_service=file_service,
    )


@router.post("/translations/preview")
def product_translation_preview(
    payload: ProductTranslationPreviewRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return preview_product_translations(payload, session_factory=session_factory).model_dump(mode="json")


@router.post("/translations/execute")
def product_translation_execute(
    payload: ProductTranslationExecuteRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    return execute_product_translations(payload, session_factory=session_factory).model_dump(mode="json")


@router.post("/translations/confirm")
def product_translation_confirm(
    payload: ProductTranslationConfirmRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    try:
        return confirm_product_translations(payload, session_factory=session_factory).model_dump(mode="json")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/photos/{photo_id}")
@storage_access("file_read")
def product_photo_file(
    photo_id: str,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
):
    with session_factory() as session:
        photo = session.scalar(select(ProductPhoto).where(ProductPhoto.id == photo_id))
    if photo is None:
        raise HTTPException(status_code=404, detail="Product photo was not found")
    normalized = _normalize_product_photo_storage_path(photo.storage_path)
    return _product_original_response(
        request=request,
        session_factory=session_factory,
        service=file_service,
        storage_path=normalized,
        disposition="inline",
        expires_seconds=settings.r2_presign_seconds,
    )


@router.get("/photos/{photo_id}/thumbnail")
@storage_access("file_read")
def product_photo_thumbnail(
    request: Request,
    photo_id: str,
    width: int = Query(default=360, ge=80, le=1200),
    height: int = Query(default=360, ge=80, le=1200),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> Response:
    with session_factory() as session:
        photo = session.scalar(select(ProductPhoto).where(ProductPhoto.id == photo_id))
    if photo is None:
        raise HTTPException(status_code=404, detail="Product photo was not found")
    normalized = _normalize_product_photo_storage_path(photo.storage_path)
    return _product_photo_thumbnail_response(
        normalized, request=request,
        width=width,
        height=height,
        storage=storage,
        session_factory=session_factory,
        file_service=file_service,
    )


@router.get("/sync/config")
def product_sync_config(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return build_product_sync_config_output(
        enabled=settings.product_sync_enabled,
        daily_time=settings.product_sync_daily_time,
        timezone=settings.product_sync_timezone,
        user_id=settings.product_sync_user_id,
        source_database_url=settings.product_sync_source_database_url,
        product_xlsx_path=settings.product_sync_product_xlsx_path,
        photo_dir_path=settings.product_sync_photo_dir_path,
        photo_map_path=settings.product_sync_photo_map_path,
    ).model_dump(mode="json")


@router.get("/sync/scheduler/status")
def product_sync_scheduler_status(request: Request) -> dict[str, Any]:
    scheduler = getattr(request.app.state, "product_sync_scheduler", None)
    if scheduler is None:
        return {"enabled": False, "running": False, "last_error": PRODUCT_SYNC_RETIRED_MESSAGE}
    return scheduler.status()


@router.post("/sync/execute")
def product_sync_execute() -> dict[str, Any]:
    raise HTTPException(status_code=410, detail=PRODUCT_SYNC_RETIRED_MESSAGE)


@router.post("/readiness/preview")
@storage_access("file_read")
def product_readiness_preview(
    payload: ProductReadinessRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return preview_product_readiness(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/readiness/batch/preview")
@storage_access("file_read")
def product_readiness_batch_preview(
    payload: ProductReadinessBatchRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return preview_product_readiness_batch(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/preview")
def import_preview() -> dict[str, Any]:
    raise HTTPException(status_code=410, detail=PRODUCT_IMPORT_RETIRED_MESSAGE)


@router.post("/import/execute")
def import_execute() -> dict[str, Any]:
    raise HTTPException(status_code=410, detail=PRODUCT_IMPORT_RETIRED_MESSAGE)


@router.get("/template-profiles")
@storage_access("file_read")
def template_profiles(
    document_kind: str | None = Query(default=None),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return {
        "profiles": [
            profile.model_dump(mode="json")
            for profile in list_template_profiles(
                session_factory=session_factory,
                document_kind=document_kind,
                project_root=settings.project_root,
                reference_case_roots=settings.reference_case_roots,
            )
        ]
    }


@router.post("/template-profiles/upsert/preview")
def template_profile_upsert_preview(
    payload: TemplateProfileUpsertInput,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return preview_template_profile_upsert(
            payload,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-profiles/upsert/execute")
def template_profile_upsert_execute(
    payload: TemplateProfileExecuteInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return execute_template_profile_upsert(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/template-rules")
@storage_access("file_read")
def template_rules(
    document_kind: str | None = Query(default=None),
    include_inactive: bool = Query(default=False),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return {
        "rules": [
            rule.model_dump(mode="json")
            for rule in list_template_rules(
                session_factory=session_factory,
                document_kind=document_kind,
                include_inactive=include_inactive,
                project_root=settings.project_root,
                reference_case_roots=settings.reference_case_roots,
            )
        ]
    }


@router.post("/template-rules/upsert/preview")
def template_rule_upsert_preview(
    payload: TemplateRuleUpsertInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return preview_template_rule_upsert(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-rules/upsert/execute")
def template_rule_upsert_execute(
    payload: TemplateRuleExecuteInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return execute_template_rule_upsert(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-rules/batch/preview")
def template_rule_batch_preview(
    payload: TemplateRuleBatchUpsertInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return preview_template_rule_batch_upsert(
        payload,
        session_factory=session_factory,
        project_root=settings.project_root,
        reference_case_roots=settings.reference_case_roots,
    ).model_dump(mode="json")


@router.post("/template-rules/batch/execute")
def template_rule_batch_execute(
    payload: TemplateRuleBatchExecuteInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return execute_template_rule_batch_upsert(
            payload,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-profiles/recommend/preview")
def template_profile_recommendation_preview(
    payload: TemplateProfileRecommendationRequest,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        return recommend_template_profile(
            product_id=payload.product_id,
            document_kind=payload.document_kind,
            customer_id=payload.customer_id,
            session_factory=session_factory,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        ).model_dump(mode="json")
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/template-documents/generate/preview")
@storage_access("file_read")
def product_template_document_generate_preview(
    payload: ProductTemplateDocumentDraftInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        with TemporaryDirectory() as root:
            result = generate_product_template_document_preview(
                draft=payload,
                session_factory=session_factory,
                storage=LocalStorageService(root=root),
                project_root=settings.project_root,
                reference_case_roots=settings.reference_case_roots,
            )
            return result.model_dump(mode="json")
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProductTemplateDocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-documents/generate/pdf-preview")
@storage_access("file_read")
def product_template_document_generate_pdf_preview(
    payload: ProductTemplateDocumentDraftInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        with TemporaryDirectory() as root:
            result = generate_product_template_document_pdf_preview(
                draft=payload,
                session_factory=session_factory,
                storage=LocalStorageService(root=root),
                project_root=settings.project_root,
                reference_case_roots=settings.reference_case_roots,
            )
            return result.model_dump(mode="json")
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProductTemplateDocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template-documents/generate/execute")
@storage_access("file_write")
def product_template_document_generate_execute(
    payload: ProductTemplateDocumentExecuteInput,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    storage: LocalStorageService = Depends(get_storage_service),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        result = execute_product_template_document_generation(
            payload=payload,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            project_root=settings.project_root,
            reference_case_roots=settings.reference_case_roots,
        )
        return result.model_dump(mode="json")
    except DocumentExecutionPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except TemplateProfileRecommendationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DocumentExecutionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ManualReviewEvidenceError, ProductTemplateDocumentError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _normalize_product_photo_storage_path(storage_path: str) -> str:
    try:
        normalized = normalize_storage_path(storage_path.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Product photo path is invalid") from exc
    if not normalized.startswith("PRODUCTS/"):
        raise HTTPException(status_code=400, detail="Product photo path is invalid")
    return normalized


def _product_photo_thumbnail_response(
    storage_path: str,
    *,
    request: Request,
    width: int,
    height: int,
    storage: LocalStorageService,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService,
) -> Response:
    with session_factory() as session:
        if staff := session.info.get("staff"):
            from ..accounts.files import check_product_path
            check_product_path(session,staff,storage_path)
        resolved = get_active_version_by_storage_path(session, storage_path)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Product photo file was not found")
        try:
            redirect, headers = _thumbnail_cache(request, resolved, storage_path, width, height)
            if redirect is not None:
                return redirect
            content = product_photo_thumbnail_bytes(
                storage=storage,
                storage_path=storage_path,
                source_sha256=resolved.version.sha256,
                source_loader=lambda: _read_thumbnail_original(file_service, session, resolved.version.id),
                width=width,
                height=height,
            )
            return Response(content, media_type="image/webp", headers=headers)
        except AttachmentAssetThumbnailError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _read_thumbnail_original(
    file_service: DurableFileService, session: Session, version_id: str,
) -> bytes:
    with file_service.open_verified(session, version_id) as source:
        return source.read()


def _product_original_response(
    *, request: Request, session_factory: sessionmaker[Session], service: DurableFileService,
    storage_path: str, disposition: str, expires_seconds: int,
) -> Response:
    with session_factory() as session:
        if (staff := session.info.get("staff")) and not storage_path.startswith("generated/product-attachment-assets/"):
            from ..accounts.files import check_product_path
            check_product_path(session,staff,storage_path)
        resolved = get_active_version_by_storage_path(session, storage_path)
        if not resolved:
            raise HTTPException(404, "Image unavailable", headers={"Cache-Control": "private, no-store"})
        if staff and storage_path.startswith("generated/product-attachment-assets/"):
            from ..accounts.files import check_file
            check_file(session,staff,resolved.object.id,resolved.version.id)
        _validated_image_version(request, resolved)
        object_id, version_id = resolved.object.id, resolved.version.id
    response = serve_version_response(
        request=request, session_factory=session_factory, service=service,
        storage_object_id=object_id, version_id=version_id, disposition=disposition,
        expires_seconds=expires_seconds,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _validated_image_version(request: Request, resolved: ActiveFileVersion | None) -> str | None:
    volatile = {"Cache-Control": "private, no-store"}
    if resolved and resolved.version.storage_object_id != resolved.object.id:
        raise HTTPException(404, "Image binding unavailable", headers=volatile)
    digest = resolved.version.sha256 if resolved else ""
    expected = f"sha256-{digest}" if re.fullmatch(r"[0-9a-f]{64}", digest) else None
    supplied = request.query_params.get("v", "")
    if supplied.startswith("sha256-") and supplied != expected:
        raise HTTPException(409, "Image version changed", headers=volatile)
    return expected


def _thumbnail_cache(
    request: Request, resolved: ActiveFileVersion | None, path: str, width: int, height: int,
) -> tuple[Response | None, dict[str, str]]:
    """Only the exact, verified rendition may be reused without revalidation."""
    volatile = {"Cache-Control": "private, no-store"}
    expected = _validated_image_version(request, resolved)
    supplied = request.query_params.get("v", "")
    if path.startswith("generated/product-attachment-assets/") and getattr(request.state,"staff",None):
        return None, volatile
    if not expected or request.query_params.get("thumb") != "2":
        return None, volatile
    if supplied == expected:
        return None, {"Cache-Control": "private, max-age=31536000, immutable", "Vary": "Cookie, Authorization"}
    # A path-only reference is mutable. Never cache its resolution, only its bytes.
    endpoint = "attachment-assets/thumbnail" if path.startswith("generated/") else "photo-thumbnail-file"
    target = f"{endpoint}?storage_path={quote(path, safe='')}&width={width}&height={height}&thumb=2&v={expected}"
    scope = request.query_params.get("scope", "")
    if scope and re.fullmatch(r"[a-f0-9-]{1,64}", scope):
        target += f"&scope={scope}"
    prefix = request.url.path.rsplit("/products/", 1)[0]
    return RedirectResponse(f"{prefix}/products/{target}", headers=volatile), volatile


@router.post("/kaiyue/preview")
@storage_access("database_read")
def kaiyue_preview(
    file: UploadFile = File(...),
    corrections: str = Form("{}", max_length=600000),
    default_category: str = Form("", max_length=128),
    categories: str = Form("{}", max_length=600000),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from .kaiyue_import import process

    return process(file, session_factory, settings.auth_token_secret, corrections=corrections, default_category=default_category, categories=categories)


@router.post("/kaiyue/execute")
@storage_access("file_write")
def kaiyue_execute(
    file: UploadFile = File(...),
    corrections: str = Form("{}", max_length=600000),
    default_category: str = Form("", max_length=128),
    categories: str = Form("{}", max_length=600000),
    preview: str = Form(..., max_length=90),
    confirmed: bool = Form(...),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
    file_service: DurableFileService = Depends(get_durable_file_service),
) -> dict[str, Any]:
    from .kaiyue_import import process

    if not confirmed:
        raise HTTPException(400, "请先核对预览并确认")
    return process(file, session_factory, settings.auth_token_secret, file_service, preview, corrections, default_category, categories)
