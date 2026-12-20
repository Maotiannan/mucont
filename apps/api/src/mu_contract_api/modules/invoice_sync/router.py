from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.dependencies import get_database_session_factory, get_durable_file_service
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.invoice_sync.auth import require_invoice_read_token
from mu_contract_api.modules.invoice_sync.metadata import metadata_query
from mu_contract_api.modules.invoice_sync.feed import latest_generated, snapshot_page
from mu_contract_api.modules.collaboration.invoices import transit_dates_by_number
from mu_contract_api.modules.collaboration import bill_of_lading
from mu_contract_api.modules.file_storage.schemas import build_content_disposition

router = APIRouter(prefix="/integrations/muledger", tags=["invoice-generation-v1"])
Database = Annotated[sessionmaker[Session], Depends(get_database_session_factory)]
Identity = Annotated[str, Depends(require_invoice_read_token)]
BatchId = Annotated[str, Field(min_length=1, max_length=128)]


class MetadataQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoiceBatchIds: list[BatchId] = Field(min_length=1, max_length=100)


class TransitDatesQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoiceNos: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(min_length=1, max_length=100)


@router.post("/invoices/transit-dates")
@storage_access("database_read")
def query_transit_dates(payload: TransitDatesQuery, token: Identity, factory: Database):
    with factory() as session:
        return {"items": transit_dates_by_number(session, payload.invoiceNos)}


@router.get("/invoices/{batch_id}/latest-generated")
@storage_access("database_read")
def latest(batch_id: str, token: Identity, factory: Database):
    with factory() as session:
        return latest_generated(session, batch_id)


@router.get("/invoice-snapshot")
@storage_access("database_read")
def historical(request: Request, token: Identity, factory: Database,
               after: Annotated[str | None, Query(max_length=512)] = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 50):
    with factory() as session:
        return snapshot_page(session, after=after, limit=limit,
                             secret=request.app.state.settings.muledger_invoice_read_token)


@router.post("/invoices/metadata-query")
@storage_access("database_read")
def query_metadata(payload: MetadataQuery, token: Identity, factory: Database):
    with factory() as session:
        return metadata_query(session, payload.invoiceBatchIds)


@router.get("/invoices/{batch_id}/bill-of-lading/current/content")
@storage_access("file_read")
def current_bl(batch_id: str, token: Identity, factory: Database,
               service: Annotated[DurableFileService, Depends(get_durable_file_service)]):
    with factory() as session:
        batch = session.get(InvoiceBatchRecord, batch_id)
        if batch is None:
            raise HTTPException(404, detail={"code": "source_unavailable", "message": "Source invoice no longer exists"})
        pointer = (batch.header_snapshot or {}).get("bill_of_lading_copy") or {}
        version_id = pointer.get("versionId")
        if not version_id:
            raise HTTPException(404, detail={"code": "BILL_OF_LADING_NOT_FOUND", "message": "No B/L has been uploaded"})
        # Resolve once; a concurrent replacement cannot change this download.
        content, file = bill_of_lading.content(session, service, batch_id, version_id)
    return Response(content, media_type=file["contentType"], headers={
        "Content-Disposition": build_content_disposition("attachment", file["fileName"]),
        "X-Mucont-File-Version": version_id, "X-Content-SHA256": file["contentHash"].removeprefix("sha256:"),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get("/invoices/{batch_id}/deletion-evidence")
@storage_access("database_read")
def invoice_deletion_evidence(batch_id: str, token: Identity, factory: Database, response: Response):
    from .deletion_evidence import deletion_evidence

    response.headers["Cache-Control"] = "no-store"
    with factory() as session:
        return deletion_evidence(session, batch_id)
