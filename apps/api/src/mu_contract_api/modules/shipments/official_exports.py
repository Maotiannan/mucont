import base64
import hashlib
import json
from decimal import Decimal
from tempfile import SpooledTemporaryFile
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.documents.execution import (
    PersistedDocumentGenerationResult,
    PersistedRenderedDocumentGenerateRequest,
    execute_rendered_document_generation,
)
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.repository import get_latest_generated_file
from mu_contract_api.modules.documents.pdf import convert_office_document_to_pdf
from mu_contract_api.modules.documents.renderers import render_invoice_workbook_xlsx
from mu_contract_api.modules.documents.schemas import (
    GeneratedFileMetadata,
    GenerateDocumentRequest,
    RenderedDocument,
)
from mu_contract_api.modules.file_storage.schemas import ReplicaUnavailableError
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.file_storage.workspace import MaterializedWorkspace
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.notifications import render_notification_event
from mu_contract_api.modules.platform.permissions import (
    SHIPMENT_OFFICIAL_EXPORT_EXECUTE_PERMISSION,
    SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION,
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
from mu_contract_api.modules.shipments.customer_freight import (
    CustomerFreightAllocationPersistenceError,
    PersistedOfficialGateNotFoundError,
    preview_persisted_multi_customer_official_gate,
)
from mu_contract_api.modules.shipments.documents import (
    build_invoice_workbook_input,
    load_persisted_invoice_workbook_context,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceSet,
    PackingDetailFileRecord,
    ShipmentRecord,
)
from mu_contract_api.modules.shipments.schemas import (
    InvoiceSetSnapshot,
    OfficialExportChecklistResult,
    OfficialExportInvoiceChecklist,
)


class OfficialExportChecklistNotFoundError(LookupError):
    pass


class OfficialExportChecklistPersistenceError(ValueError):
    pass


class OfficialExportGenerationError(ValueError):
    pass


class OfficialExportGenerationConflictError(OfficialExportGenerationError):
    pass


class OfficialExportPackingDetailFileMissingError(OfficialExportGenerationError):
    pass


class OfficialExportZipFileNotFoundError(LookupError):
    pass


class OfficialExportZipFileResult(BaseModel):
    generated_file_id: str
    generated_file: GeneratedFileMetadata
    manifest: dict[str, Any]
    content_base64: str | None = None


def execute_persisted_official_export_zip(
    *,
    shipment_id: str,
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
        action=SHIPMENT_OFFICIAL_EXPORT_EXECUTE_PERMISSION,
        target_customer_id=None,
        object_type="shipment",
        object_id=shipment_id,
    )
    checklist = preview_persisted_official_export_checklist(
        shipment_id=shipment_id,
        session_factory=session_factory,
        actor=actor,
        requested_by_account_id=requested_by_account_id,
    )
    if not checklist.can_execute_official_export:
        blockers = checklist.blockers or ["Official export checklist is not ready"]
        raise OfficialExportGenerationConflictError("; ".join(blockers))
    with session_factory() as session:
        manual_review_evidence = require_manual_review_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="customer-visible-documents",
                object_type="shipment",
                object_id=shipment_id,
                required_checkpoint_ids=[
                    "customer-visible-wording",
                    "rendered-layout",
                    "final-generated-file",
                ],
            ),
        )

    rendered, manifest = _render_official_export_zip(
        checklist=checklist,
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
        now=now,
        version_number=version_number,
    )
    manifest["manual_review_evidence"] = manual_review_evidence.model_dump(mode="json")
    rendered = rendered.model_copy(update={"snapshot": manifest})
    generation = GenerateDocumentRequest(
        output_kind="official_export_zip",
        object_type="shipment",
        object_id=shipment_id,
        version_number=version_number,
        requested_by_account_id=requested_by_account_id,
        now=now,
        official_export=manifest,
    )
    return execute_rendered_document_generation(
        PersistedRenderedDocumentGenerateRequest(
            generation=generation,
            rendered=rendered,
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
        audit_event_factory=_official_export_audit_event,
        notification_event_factory=_official_export_notification_event,
    )


def get_official_export_zip_file(
    *,
    shipment_id: str,
    version_number: int | None,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    actor: ExecutionActor,
    requested_by_account_id: str,
    include_content_base64: bool = False,
) -> OfficialExportZipFileResult:
    with session_factory() as session:
        shipment = session.get(ShipmentRecord, shipment_id)
        if shipment is None:
            raise OfficialExportZipFileNotFoundError(f"Shipment {shipment_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION,
            target_customer_id=None,
            object_type="shipment",
            object_id=shipment_id,
        )
        record = _official_export_zip_record(
            session,
            shipment_id=shipment_id,
            version_number=version_number,
        )
        if record is None:
            raise OfficialExportZipFileNotFoundError(
                f"Official export ZIP for shipment {shipment_id} was not found"
            )
        generated_file_id = record.id
        generated_file = _generated_file_metadata_from_record(record)
        content: bytes | None = None
        if include_content_base64 and file_service is not None and record.version_id:
            try:
                with file_service.open_verified(session, record.version_id) as source:
                    content = source.read()
            except ReplicaUnavailableError as exc:
                raise OfficialExportZipFileNotFoundError(
                    f"Official export ZIP file {generated_file.file_name} was not found in storage"
                ) from exc

    content_base64 = None
    if include_content_base64:
        if content is None:
            try:
                content = storage.read_file(generated_file.storage_path)
            except FileNotFoundError as exc:
                raise OfficialExportZipFileNotFoundError(
                    f"Official export ZIP file {generated_file.file_name} was not found in storage"
                ) from exc
        content_base64 = base64.b64encode(content).decode("ascii")

    return OfficialExportZipFileResult(
        generated_file_id=generated_file_id,
        generated_file=generated_file,
        manifest=generated_file.snapshot,
        content_base64=content_base64,
    )


def preview_persisted_official_export_checklist(
    *,
    shipment_id: str,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
) -> OfficialExportChecklistResult:
    try:
        gate = preview_persisted_multi_customer_official_gate(
            shipment_id=shipment_id,
            session_factory=session_factory,
            actor=actor,
            requested_by_account_id=requested_by_account_id,
        )
    except PersistedOfficialGateNotFoundError as exc:
        raise OfficialExportChecklistNotFoundError(str(exc)) from exc
    except CustomerFreightAllocationPersistenceError as exc:
        raise OfficialExportChecklistPersistenceError(str(exc)) from exc

    with session_factory() as session:
        shipment = session.get(ShipmentRecord, gate.shipment_id)
        if shipment is None:
            raise OfficialExportChecklistNotFoundError(f"Shipment {shipment_id} was not found")

        invoice_sets, duplicate_pairs = _invoice_sets_by_customer_contract(
            session,
            shipment_id=shipment.id,
        )
        packing_detail_invoice_set_ids = _packing_detail_invoice_set_ids(
            session,
            invoice_set_ids={invoice_set.id for invoice_set in invoice_sets.values()},
        )

        checklists: list[OfficialExportInvoiceChecklist] = []
        for customer_id, contract_id in _expected_customer_contract_pairs(gate):
            invoice_set = invoice_sets.get((customer_id, contract_id))
            row = _invoice_checklist(
                session,
                customer_id=customer_id,
                contract_id=contract_id,
                invoice_set=invoice_set,
                has_duplicate_invoice_set=(customer_id, contract_id) in duplicate_pairs,
                packing_detail_invoice_set_ids=packing_detail_invoice_set_ids,
            )
            checklists.append(row)

    blockers = [*gate.blockers]
    for checklist in checklists:
        blockers.extend(checklist.blockers)

    return OfficialExportChecklistResult(
        shipment_id=gate.shipment_id,
        shipment_no=gate.shipment_no,
        can_execute_official_export=(
            gate.can_generate_official_exports
            and bool(checklists)
            and all(checklist.can_generate_workbook for checklist in checklists)
            and not blockers
        ),
        gate=gate,
        invoice_checklists=checklists,
        blockers=blockers,
    )


def _render_official_export_zip(
    *,
    checklist: OfficialExportChecklistResult,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None,
    now: str,
    version_number: int,
) -> tuple[RenderedDocument, dict[str, object]]:
    shipment_root = _safe_zip_segment(checklist.shipment_no)
    bundle_entries: list[dict[str, object]] = []
    zip_buffer = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")

    with MaterializedWorkspace() as workspace, ZipFile(zip_buffer, mode="w") as archive:
        processed_invoice_set_ids: set[str] = set()
        for row in checklist.invoice_checklists:
            if row.invoice_set_id is None:
                raise OfficialExportGenerationConflictError(
                    f"Invoice set is required for customer {row.customer_id} contract {row.contract_id}"
                )
            if row.invoice_set_id in processed_invoice_set_ids:
                continue
            processed_invoice_set_ids.add(row.invoice_set_id)

            context = load_persisted_invoice_workbook_context(
                invoice_set_id=row.invoice_set_id,
                session_factory=session_factory,
            )
            workbook_input = build_invoice_workbook_input(
                context.invoice_set_id,
                context.customer_name,
                context.snapshot,
                context.product_names_by_item_no,
                product_packings_by_item_no=context.product_packings_by_item_no,
                order_numbers=context.order_numbers,
                container_no=context.container_no,
                consignee=context.consignee,
                paid_amount=context.paid_amount,
                paid_currency=context.paid_currency,
                freight_charge=context.freight_charge,
                freight_allocations=context.freight_allocations,
            )
            workbook = render_invoice_workbook_xlsx(workbook_input)
            packing_detail = context.snapshot.packing_detail_file
            if packing_detail is None:
                raise OfficialExportGenerationConflictError(
                    f"Packing Details file is required for invoice set {context.invoice_set_id}"
                )

            with session_factory() as session:
                packing_record = session.scalar(
                    select(PackingDetailFileRecord).where(
                        PackingDetailFileRecord.invoice_set_id == context.invoice_set_id
                    )
                )
            try:
                packing_detail_content = _read_materialized_input(
                    session_factory=session_factory,
                    storage=storage,
                    file_service=file_service,
                    workspace=workspace,
                    version_id=packing_record.version_id if packing_record is not None else None,
                    storage_path=packing_detail.storage_path,
                )
            except (FileNotFoundError, OSError) as exc:
                raise OfficialExportPackingDetailFileMissingError(
                    f"Packing Details file {packing_detail.file_name} was not found in storage"
                ) from exc

            entry_prefix = "/".join(
                [
                    shipment_root,
                    _safe_zip_segment(row.customer_id),
                    _safe_zip_segment(row.contract_id),
                ]
            )
            workbook_entry = f"{entry_prefix}/{workbook.file_name}"
            workbook_pdf = convert_office_document_to_pdf(file_name=workbook.file_name, content=workbook.content)
            workbook_pdf_entry = f"{entry_prefix}/{workbook_pdf.file_name}"
            packing_detail_entry = f"{entry_prefix}/{packing_detail.file_name}"
            _write_zip_entry(archive, workbook_entry, workbook.content)
            _write_zip_entry(archive, workbook_pdf_entry, workbook_pdf.content)
            _write_zip_entry(archive, packing_detail_entry, packing_detail_content)
            bundle_entries.append(
                {
                    "customer_id": row.customer_id,
                    "contract_id": row.contract_id,
                    "invoice_set_id": context.invoice_set_id,
                    "invoice_number": context.snapshot.invoice_number,
                    "workbook_entry_path": workbook_entry,
                    "workbook_pdf_entry_path": workbook_pdf_entry,
                    "workbook_pdf_file_size": workbook_pdf.file_size,
                    "workbook_pdf_file_hash": workbook_pdf.file_hash,
                    "packing_detail_entry_path": packing_detail_entry,
                    "packing_detail_file_name": packing_detail.file_name,
                    "packing_detail_file_size": packing_detail.file_size,
                    "packing_detail_file_hash": packing_detail.file_hash,
                }
            )

        total_packing_list_entry = _write_latest_total_packing_list_entry(
            archive,
            shipment_root=shipment_root,
            shipment_id=checklist.shipment_id,
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            workspace=workspace,
        )

        manifest: dict[str, object] = {
            "shipment_id": checklist.shipment_id,
            "shipment_no": checklist.shipment_no,
            "version_number": version_number,
            "generated_at": now,
            "bundle_count": len(bundle_entries),
            "bundles": bundle_entries,
            "total_packing_list": total_packing_list_entry,
            "gate": checklist.gate.model_dump(mode="json"),
            "checklist": checklist.model_dump(mode="json"),
        }
        _write_zip_entry(
            archive,
            f"{shipment_root}/manifest.json",
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8"),
        )

    zip_buffer.seek(0)
    zip_content = zip_buffer.read()
    zip_buffer.close()
    file_name = f"{checklist.shipment_no}-official-export.zip"
    return (
        RenderedDocument(
            file_name=file_name,
            storage_path=f"generated/official-exports/{checklist.shipment_id}/{file_name}",
            mime_type="application/zip",
            content=zip_content,
            file_size=len(zip_content),
            file_hash=hashlib.sha256(zip_content).hexdigest(),
            snapshot=manifest,
        ),
        manifest,
    )


def _write_latest_total_packing_list_entry(
    archive: ZipFile,
    *,
    shipment_root: str,
    shipment_id: str,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None,
    workspace: MaterializedWorkspace,
) -> dict[str, object] | None:
    with session_factory() as session:
        record = get_latest_generated_file(
            session,
            output_kind="total_packing_list_xlsx",
            object_type="shipment",
            object_id=shipment_id,
        )
        if record is None:
            return None
        generated_file = _generated_file_metadata_from_record(record)

    try:
        content = _read_materialized_input(
            session_factory=session_factory,
            storage=storage,
            file_service=file_service,
            workspace=workspace,
            version_id=generated_file.version_id,
            storage_path=generated_file.storage_path,
        )
    except (FileNotFoundError, OSError) as exc:
        raise OfficialExportPackingDetailFileMissingError(
            f"Total Packing List file {generated_file.file_name} was not found in storage"
        ) from exc

    entry_path = f"{shipment_root}/{_safe_zip_segment(generated_file.file_name)}"
    _write_zip_entry(archive, entry_path, content)
    return {
        "entry_path": entry_path,
        "file_name": generated_file.file_name,
        "file_size": generated_file.file_size,
        "file_hash": generated_file.file_hash,
        "version_number": generated_file.version_number,
    }


def _read_materialized_input(
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None,
    workspace: MaterializedWorkspace,
    version_id: str | None,
    storage_path: str,
) -> bytes:
    if file_service is not None and version_id:
        with session_factory() as session:
            path = file_service.materialize_into_workspace(
                session,
                version_id,
                workspace,
            )
        return path.read_bytes()
    return storage.read_file(storage_path)


def _write_zip_entry(archive: ZipFile, path: str, content: bytes) -> None:
    info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    archive.writestr(info, content)


def _safe_zip_segment(value: str) -> str:
    return value.replace("/", "_").replace("\\", "_")


def _official_export_zip_record(
    session: Session,
    *,
    shipment_id: str,
    version_number: int | None,
) -> GeneratedFileRecord | None:
    if version_number is None:
        return get_latest_generated_file(
            session,
            output_kind="official_export_zip",
            object_type="shipment",
            object_id=shipment_id,
        )
    return session.scalar(
        select(GeneratedFileRecord).where(
            GeneratedFileRecord.output_kind == "official_export_zip",
            GeneratedFileRecord.object_type == "shipment",
            GeneratedFileRecord.object_id == shipment_id,
            GeneratedFileRecord.version_number == version_number,
        )
    )


def _generated_file_metadata_from_record(record: GeneratedFileRecord) -> GeneratedFileMetadata:
    if record.document_job_id is None:
        raise OfficialExportZipFileNotFoundError(
            f"Official export ZIP generated file {record.id} is missing a document job"
        )
    return GeneratedFileMetadata(
        output_kind=record.output_kind,
        object_type=record.object_type,
        object_id=record.object_id,
        version_number=record.version_number,
        file_name=record.file_name,
        storage_path=record.storage_path,
        mime_type=record.mime_type,
        file_size=record.file_size,
        file_hash=record.file_hash,
        document_job_id=record.document_job_id,
        snapshot=record.snapshot,
        created_by_account_id=record.created_by_account_id,
        created_at=record.created_at,
        storage_object_id=record.storage_object_id,
        version_id=record.version_id,
    )


def _official_export_audit_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
    document_job: dict,
) -> AuditEvent:
    manifest = generation.official_export or {}
    metadata = {
        "shipment_id": manifest.get("shipment_id"),
        "shipment_no": manifest.get("shipment_no"),
        "bundle_count": manifest.get("bundle_count"),
        "version_number": generation.version_number,
        "file_name": generated_file.file_name,
    }
    if manifest.get("manual_review_evidence") is not None:
        metadata["manual_review_evidence"] = manifest.get("manual_review_evidence")
    return record_audit_event(
        AuditEventInput(
            actor_account_id=generation.requested_by_account_id,
            action="shipment.official_export_generated",
            object_type="shipment",
            object_id=generation.object_id,
            before=None,
            after={
                "generated_file": generated_file.model_dump(mode="json"),
                "document_job": document_job,
            },
            metadata=metadata,
        ),
        now=generation.now,
    )


def _official_export_notification_event(
    generation: GenerateDocumentRequest,
    generated_file: GeneratedFileMetadata,
) -> NotificationEvent:
    manifest = generation.official_export or {}
    shipment_no = str(manifest.get("shipment_no") or generation.object_id)
    return render_notification_event(
        NotificationRenderRequest(
            template_key="shipment.official_export.generated",
            channel="in_app",
            preferred_language="en",
            variables={"shipment_no": shipment_no, "file_name": generated_file.file_name},
            templates=[
                NotificationTemplate(
                    key="shipment.official_export.generated",
                    channel="in_app",
                    language="en",
                    body_template="Official export ZIP for shipment {{shipment_no}} has been generated.",
                    required_variables=["shipment_no"],
                )
            ],
            recipient_account_id=generation.requested_by_account_id,
            object_type="shipment",
            object_id=generation.object_id,
        )
    )


def _expected_customer_contract_pairs(gate) -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for allocation in gate.allocations:
        for contract_id in allocation.contract_ids:
            pairs.add((allocation.customer_id, contract_id))
    return sorted(pairs)


def _invoice_sets_by_customer_contract(
    session: Session,
    *,
    shipment_id: str,
) -> tuple[dict[tuple[str, str], InvoiceSet], set[tuple[str, str]]]:
    records = list(
        session.scalars(
            select(InvoiceSet)
            .where(InvoiceSet.shipment_id == shipment_id)
            .order_by(InvoiceSet.customer_id, InvoiceSet.contract_id, InvoiceSet.invoice_number, InvoiceSet.id)
        )
    )
    by_pair: dict[tuple[str, str], InvoiceSet] = {}
    duplicate_pairs: set[tuple[str, str]] = set()
    for record in records:
        for contract_id in _invoice_set_contract_ids(record):
            pair = (record.customer_id, contract_id)
            if pair in by_pair:
                duplicate_pairs.add(pair)
                continue
            by_pair[pair] = record
    return by_pair, duplicate_pairs


def _invoice_set_contract_ids(record: InvoiceSet) -> list[str]:
    snapshot = record.snapshot or {}
    explicit = snapshot.get("contract_ids")
    if isinstance(explicit, list):
        values = [str(value).strip() for value in explicit if str(value).strip()]
        if values:
            return values
    return [record.contract_id]


def _packing_detail_invoice_set_ids(
    session: Session,
    *,
    invoice_set_ids: set[str],
) -> set[str]:
    if not invoice_set_ids:
        return set()
    return set(
        session.scalars(
            select(PackingDetailFileRecord.invoice_set_id).where(
                PackingDetailFileRecord.invoice_set_id.in_(invoice_set_ids)
            )
        )
    )


def _invoice_checklist(
    session: Session,
    *,
    customer_id: str,
    contract_id: str,
    invoice_set: InvoiceSet | None,
    has_duplicate_invoice_set: bool,
    packing_detail_invoice_set_ids: set[str],
) -> OfficialExportInvoiceChecklist:
    if invoice_set is None:
        blocker = f"Invoice set is required for customer {customer_id} contract {contract_id}"
        return OfficialExportInvoiceChecklist(
            customer_id=customer_id,
            contract_id=contract_id,
            blockers=[blocker],
        )

    blockers: list[str] = []
    invoice_line_count = 0
    packing_list_line_count = 0
    invoice_total: Decimal | None = None

    if has_duplicate_invoice_set:
        blockers.append(
            f"Only one invoice set is allowed for customer {customer_id} contract {contract_id}"
        )

    try:
        snapshot = InvoiceSetSnapshot.model_validate(invoice_set.snapshot)
    except ValidationError:
        blockers.append(f"Invoice set snapshot is invalid for invoice set {invoice_set.id}")
    else:
        invoice_line_count = len(snapshot.invoice_lines)
        packing_list_line_count = len(snapshot.packing_list_lines)
        invoice_total = snapshot.invoice_total
        if invoice_line_count == 0:
            blockers.append(f"Invoice lines are required for invoice set {invoice_set.id}")
        if packing_list_line_count == 0:
            blockers.append(f"Packing list lines are required for invoice set {invoice_set.id}")
        if invoice_total <= 0:
            blockers.append(f"Positive invoice total is required for invoice set {invoice_set.id}")

    has_packing_detail_file = invoice_set.id in packing_detail_invoice_set_ids
    if not has_packing_detail_file:
        blockers.append(f"Packing Details file is required for invoice set {invoice_set.id}")

    if session.get(Customer, customer_id) is None:
        blockers.append(f"Customer record is required for customer {customer_id}")

    return OfficialExportInvoiceChecklist(
        customer_id=customer_id,
        contract_id=contract_id,
        invoice_set_id=invoice_set.id,
        invoice_number=invoice_set.invoice_number,
        has_packing_detail_file=has_packing_detail_file,
        invoice_line_count=invoice_line_count,
        packing_list_line_count=packing_list_line_count,
        invoice_total=invoice_total,
        can_generate_workbook=not blockers,
        blockers=blockers,
    )
