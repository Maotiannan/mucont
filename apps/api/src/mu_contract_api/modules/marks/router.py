from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import get_storage_service
from mu_contract_api.modules.marks.schemas import MarkGenerateRequest
from mu_contract_api.modules.marks.service import (
    MarkImageGenerationError,
    MarkImageService,
    normalize_mark_storage_path,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(prefix="/marks", tags=["marks"])
MARK_IMAGE_CACHE_HEADERS = {
    "Cache-Control": "public, max-age=604800, stale-while-revalidate=86400",
}


@router.post("/generate")
@storage_access("file_write")
def mark_generate(
    payload: MarkGenerateRequest,
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        return MarkImageService(storage=storage, settings=settings).generate(
            payload.mark_text,
            kind=payload.kind,
        ).model_dump(mode="json")
    except MarkImageGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/image")
@storage_access("file_read")
def mark_image(
    text: str = Query(min_length=1, max_length=80),
    kind: str = Query(default="main", min_length=1, max_length=32),
    storage: LocalStorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    try:
        service = MarkImageService(storage=storage, settings=settings)
        return Response(
            content=service.render_for_read(text, kind=kind),
            media_type="image/png",
            headers=MARK_IMAGE_CACHE_HEADERS,
        )
    except MarkImageGenerationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/file")
@storage_access("file_read")
def mark_file(
    storage_path: str,
    storage: LocalStorageService = Depends(get_storage_service),
) -> Response:
    try:
        normalized = normalize_mark_storage_path(storage_path)
        content = storage.read_file(normalized)
    except (ValueError, MarkImageGenerationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="唛头图片不存在")
    return Response(content=content, media_type="image/png", headers=MARK_IMAGE_CACHE_HEADERS)
