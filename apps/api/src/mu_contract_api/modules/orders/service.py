import base64
import hashlib
import json
import re
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO
from tempfile import SpooledTemporaryFile
from typing import Any, Iterator
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo

from sqlalchemy import delete, desc, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only, sessionmaker

from .document_customers import attachment_customer_keys
from .purchase_source import (
    SOURCE_PI_SEQUENCE_KEY,
    _source_pi_sequence,
    _purchase_order_deleted_line_markers,
    _purchase_order_snapshot_with_deleted_line_markers,
    _source_pi_payload_lines,
    _source_line_match_key,
    _payload_text,
)
from mu_contract_api.modules.customers.snapshots import document_profile, document_snapshot, document_snapshot_for
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.documents.image_pipeline import (
    DocumentImageProcessor,
    DocumentImageProfile,
    resolve_document_image_profile,
)
from mu_contract_api.modules.documents.pdf import (
    OfficePdfImageOptions,
    OfficePdfRunner,
    convert_office_document_to_pdf,
)
from mu_contract_api.modules.documents.renderers import (
    AttachmentHeaderFooterConfig,
    render_real_contract_attachment_docx,
)
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
)
from mu_contract_api.modules.file_storage.nas import NasReplicaAdapter
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_reference,
    link_version,
    soft_delete_matching_links,
)
from mu_contract_api.modules.file_storage.schemas import (
    FileOwner,
    PublishRequest,
    ReplicaIntegrityError,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.file_storage.service import DurableFileService, FileVersionAccessDenied
from mu_contract_api.modules.file_storage.workspace import MaterializedWorkspace
from mu_contract_api.modules.marks.service import (
    MarkImageGenerationError,
    MarkImageService,
    normalize_mark_text,
)
from mu_contract_api.modules.orders import purchase_catalog
from mu_contract_api.modules.orders.factory_identity import bind_purchase_factories
from mu_contract_api.modules.factories.identity import FactoryIdentityConflict
from mu_contract_api.modules.orders.attachment_grouping import (
    AttachmentGroupSignature,
    attachment_group_signatures_are_compatible,
    merge_attachment_group_signatures,
)
from mu_contract_api.modules.orders.attachment_inheritance import (
    ATTACHMENT_SOURCE_BASELINE_GROUP_KEYS,
    ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY,
    CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELD_LABELS,
    CONTRACT_ATTACHMENT_REFRESH_GROUP_FIELDS,
    CONTRACT_ATTACHMENT_REFRESH_LINE_FIELD_LABELS,
    CONTRACT_ATTACHMENT_REFRESH_LINE_FIELDS,
    _attachment_field_is_edited,
    _attachment_group_field_is_maintained,
    _attachment_line_field_is_maintained,
    _baseline_line_requirements_by_line_id,
    _baseline_requirements_equal,
    _baseline_text_equal,
    _baseline_text_value,
    _contract_attachment_group_line_signature,
    _contract_attachment_group_source_baseline,
    _contract_attachment_group_with_refreshed_links,
    _contract_attachment_payload_group_line_signature,
    _ContractAttachmentRefreshStats,
    _draft_with_preserved_source_baselines,
    _normalize_contract_attachment_source_baseline,
    _requirements_baseline_payload,
    _source_baselines_by_line_signature,
)
from mu_contract_api.modules.orders.attachment_tasks import (
    AttachmentAttemptLost,
    assert_attempt,
    checkpoint,
    freeze_document,
    resume_attachment_generation,
    thaw_document,
)
from mu_contract_api.modules.orders.color_list_text import transform_color_list
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentCategoryDefaultRecord,
    ContractAttachmentDraftRecord,
    ContractAttachmentFileLineRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.orders.purchase_contract_facts import (
    purchase_contract_no_for_purchase_line,
    source_pi_purchase_contract_no,
)
from mu_contract_api.modules.orders.purchase_edits import (
    PurchaseEditConflict,
    apply_purchase_edit,
    changed_fields,
    lock_purchase_line,
    lock_purchase_orders,
    sign_baseline,
)
from mu_contract_api.modules.orders.schemas import (
    ContractAttachmentBatchDeleteDirectoriesRequest,
    ContractAttachmentBatchDeleteDirectoriesResult,
    ContractAttachmentBatchFileOutput,
    ContractAttachmentBatchListRequest,
    ContractAttachmentBatchListResult,
    ContractAttachmentBatchOutput,
    ContractAttachmentBatchUpdateRequest,
    ContractAttachmentCategoryDefaultGetRequest,
    ContractAttachmentCategoryDefaultGetResult,
    ContractAttachmentCategoryDefaultOutput,
    ContractAttachmentCategoryDefaultSaveRequest,
    ContractAttachmentCategoryDefaultSaveResult,
    ContractAttachmentCustomerFieldDefaultSaveRequest,
    ContractAttachmentCustomerFieldDefaultSaveResult,
    ContractAttachmentDeleteFileRequest,
    ContractAttachmentDeleteResult,
    ContractAttachmentDeliverySection,
    ContractAttachmentDirectoryPageItem,
    ContractAttachmentDirectoryPageRequest,
    ContractAttachmentDirectoryPageResult,
    ContractAttachmentDirectoryPageSummary,
    ContractAttachmentDirectorySummary,
    ContractAttachmentDownloadBatchRequest,
    ContractAttachmentDownloadFileRequest,
    ContractAttachmentDownloadResult,
    ContractAttachmentDraftDeleteRequest,
    ContractAttachmentDraftDeleteResult,
    ContractAttachmentDraftDetailRequest,
    ContractAttachmentDraftListRequest,
    ContractAttachmentDraftListResult,
    ContractAttachmentDraftOutput,
    ContractAttachmentDraftSaveRequest,
    ContractAttachmentFileSnapshotResult,
    ContractAttachmentFromPurchaseLinesPreviewRequest,
    ContractAttachmentFromPurchaseOrderItem,
    ContractAttachmentFromPurchaseOrderOutput,
    ContractAttachmentFromPurchaseOrderPreviewRequest,
    ContractAttachmentGeneratedFile,
    ContractAttachmentGenerateRequest,
    ContractAttachmentGenerateResult,
    ContractAttachmentMarkSection,
    ContractAttachmentProductGroup,
    ContractAttachmentPurchaseContractNoRefreshRequest,
    ContractAttachmentPurchaseContractNoRefreshResult,
    ContractAttachmentRefreshLinksRequest,
    ContractAttachmentRefreshLinksResult,
    ContractAttachmentRegenerateFileRequest,
    ContractAttachmentRequirementRow,
    ContractAttachmentSpecificationLine,
    PurchaseOrderDeleteResult,
    PurchaseOrderExecuteRequest,
    PurchaseOrderLineDeleteResult,
    PurchaseOrderLineOutput,
    PurchaseOrderLinePoolChildrenResult,
    PurchaseOrderLinePoolCursorPage,
    PurchaseOrderLinePoolListResult,
    PurchaseOrderLinePoolOrderSummary,
    PurchaseOrderLinePoolRow,
    PurchaseOrderLinePoolSummary,
    PurchaseOrderLineUpdateRequest,
    PurchaseOrderListResult,
    PurchaseOrderOutput,
    PurchaseOrderPreviewRequest,
    PurchaseOrderSummary,
)
from mu_contract_api.modules.orders.snapshot_edits import (
    PURCHASE_LINE_EDITABLE_FIELD_KEYS,
    PURCHASE_LINE_EDITED_SNAPSHOT_KEYS,
    SNAPSHOT_EDITED_FIELDS_KEY,
    _display_quantity,
    _edited_field_key,
    _edited_fields,
    _field_is_edited,
    _mark_field_edited,
    _money,
    _optional_update_text,
    _set_snapshot_text,
    _snapshot_tracks_edited_fields,
    _unique_texts,
)
from mu_contract_api.modules.platform.business_settings import get_business_settings
from mu_contract_api.modules.platform.document_tasks import (
    DocumentTaskFile,
    DocumentTaskSummary,
    derive_task_status,
)
from mu_contract_api.modules.platform.models import DocumentJobRecord, StorageObjectRecord
from mu_contract_api.modules.platform.permissions import require_document_execution_permission
from mu_contract_api.modules.platform.repository import (
    fail_document_task,
    persist_document_task_summary,
    register_document_task_summary,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.attachment_inheritance import (
    EffectiveAttachmentDefaults,
    resolve_effective_attachment_defaults,
)
from mu_contract_api.modules.products.catalog import apply_product_business_defaults
from mu_contract_api.modules.products.contract_graphics import (
    asset_type_allowed_in_module,
    extract_slash_asset_references,
    get_contract_graphic_asset_reference_map,
    render_contract_graphic_preview_bytes,
    resolve_contract_attachment_template,
    strip_slash_asset_references,
)
from mu_contract_api.modules.products.deletion_policy import (
    DELETED_PRODUCT_MISSING_FIELD,
    PI_DELETED_PRODUCT_MESSAGE,
    PURCHASE_DELETED_PRODUCT_MESSAGE,
)
from mu_contract_api.modules.products.models import (
    ContractAttachmentTemplate,
    Product,
    ProductAttachmentDefault,
    ProductOverride,
)
from mu_contract_api.modules.products.schemas import ProductOverrideInput, SHARED_ATTACHMENT_FIELDS
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.pi_pricing import (
    linked_pi_price_origin,
)
from mu_contract_api.modules.real_flow.service import (
    derive_and_set_pi_record_status,
    pi_matching_order_no,
    source_pi_line_key_for_purchase_line,
)
from mu_contract_api.modules.sales.models import Contract, ContractItem, Inquiry, QuoteVersionRecord
from mu_contract_api.modules.shipments.models import (
    InvoiceLineRecord,
    InvoiceSet,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.schemas import ShipmentWorklistRow
from mu_contract_api.modules.shipments.worklist import (
    ShipmentWorklistValidationError, attachment_worklist_sources,
    create_worklist_rows_from_contract_attachment,
)

PURCHASE_ORDER_CREATE_PERMISSION = "purchase_order.create"
CONTRACT_ATTACHMENT_COLOR_NOTE = "B色号取自萌恒绣花线色卡！#色号取自凯越拉链色卡，其他颜色需要色样"
DEFAULT_DELIVERY_PLACE = "宁波外贸仓库"
DEFAULT_PACKING_TEXT = "按产品规格包装执行，包装方式变更需提前确认。"
DEFAULT_QUALITY_TEXT = "按确认样/订单要求生产，出货前按双方确认标准检验。"
PURCHASE_LINE_READDED_AT_KEY = "readded_at"
ATTACHMENT_DIRECTORY_DELETED_AT_KEY = "attachment_directory_deleted_at"
ATTACHMENT_DIRECTORY_ENTERED_AT_KEY = "attachment_directory_entered_at"
ATTACHMENT_DIRECTORY_READDED_AT_KEY = "attachment_directory_readded_at"
CUSTOMER_FIELD_DEFAULT_FIELDS = {
    "packing_text": "包装",
    "quality_text": "品质",
    "side_mark_text": "侧唛",
}
ATTACHMENT_STATUS_ACTIVE = "active"
ATTACHMENT_STATUS_INVALID = "invalid"
LINE_STATUS_PENDING = "待生成合同附页"
LINE_STATUS_GENERATED = "已生成合同附页"
LINE_STATUS_INVALID = "附页失效"
LINE_STATUS_QUEUED = "已排入附页目录"
LINE_STATUS_PARTIAL_QUEUED = "部分排入附页目录"
LINE_STATUS_PARTIAL_GENERATED = "部分生成合同附页"


class PurchaseOrderConflictError(ValueError):
    pass


class PurchaseOrderValidationError(ValueError):
    pass


class PurchaseOrderNotFoundError(LookupError):
    pass


class ContractAttachmentBatchConflictError(ValueError):
    pass


class ContractAttachmentGenerationInProgressError(ValueError):
    def __init__(self, task_id: str) -> None:
        super().__init__(
            f"相同输入已有合同附页生成任务正在执行：{task_id}，请查询 /platform/document-jobs/{task_id}"
        )
        self.task_id = task_id


class ContractAttachmentBatchNotFoundError(LookupError):
    pass


class ContractAttachmentFileNotFoundError(LookupError):
    pass


class ContractAttachmentDraftNotFoundError(LookupError):
    pass


@dataclass(slots=True)
class _ContractAttachmentFileDeleteOutcome:
    file_id: str
    deleted: bool = False
    locked: bool = False
    batch_deleted: bool = False
    deleted_shipment_rows: int = 0
    deleted_storage_files: int = 0
    affected_line_ids: list[str] | None = None
    fallback_purchase_order_id: str | None = None


@dataclass(slots=True)
class _ContractAttachmentLineSourceContext:
    lines_by_id: dict[str, PurchaseOrderLineRecord]
    orders_by_id: dict[str, PurchaseOrderRecord]
    source_pis_by_id: dict[str, BusinessPiRecord]


@dataclass(slots=True)
class _ContractAttachmentDirectoryParentGroup:
    key: str
    items: list[ContractAttachmentDirectoryPageItem]


@dataclass(slots=True)
class _ContractAttachmentDirectoryFileProjection:
    """Only the fields needed to build a directory candidate before paging.

    The full ORM records (including large snapshots and relationships) are
    loaded only for the parent groups selected for the response page.
    """

    id: str
    batch_id: str
    purchase_order_id: str
    document_number: str
    file_name: str
    created_at: str
    snapshot: dict[str, Any]
    batch_name: str
    batch_purchase_order_no: str
    batch_supplier_name: str
    batch_status: str


@dataclass(slots=True)
class _ContractAttachmentDirectoryDraftProjection:
    """Scalar draft projection used while selecting directory parent groups."""

    id: str
    purchase_order_id: str
    purchase_order_no: str
    document_number: str
    batch_name: str | None
    supplier_name: str
    status: str
    line_ids: list[str]
    draft_payload: dict[str, Any]
    created_at: str
    updated_at: str


@dataclass(slots=True)
class _ContractAttachmentDirectoryBatchProjection:
    id: str
    batch_name: str
    purchase_order_id: str
    purchase_order_no: str
    supplier_name: str
    status: str


@dataclass(slots=True)
class _ContractAttachmentDirectoryProjectionCandidate:
    """Small identity/sort projection retained until the page is known."""

    kind: str
    id: str
    parent_key: str
    line_ids: tuple[str, ...]
    status: str
    display_status: str
    sort_key: tuple[float, str, int, str, str]


@dataclass(slots=True)
class _ContractAttachmentDirectoryProjectionParentGroup:
    key: str
    candidates: list[_ContractAttachmentDirectoryProjectionCandidate]


def _quantity(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _normalized_source_pi_snapshot(source: dict[str, object]) -> dict[str, object]:
    ledger_defaults = _ledger_defaults_from_snapshot(source)
    normalized = {**source, "ledger_defaults": ledger_defaults}
    for key, value in ledger_defaults.items():
        if key not in {"customer_id", "muledger_customer_id", "muledgerCustomerId", "customerId"}:
            normalized.setdefault(key, value)
    if not normalized.get("mark_image_path") and normalized.get("mark_image_url"):
        normalized["mark_image_path"] = normalized["mark_image_url"]
    return normalized


def _snapshot_with_generated_mark_image(
    snapshot: dict[str, object],
    *,
    mark_image_service: MarkImageService | None,
) -> dict[str, object]:
    if mark_image_service is None:
        return snapshot
    if _snapshot_first_text(snapshot, "mark_image_path", "markImagePath", "mark_image_url", "markImageUrl"):
        return snapshot
    mark_text = _snapshot_first_text(snapshot, "mark", "mark_text", "markText", "shipping_mark", "shippingMark")
    if not mark_text:
        ledger_defaults = snapshot.get("ledger_defaults")
        if isinstance(ledger_defaults, dict):
            mark_text = _snapshot_first_text(_string_values(ledger_defaults), "mark", "mark_text", "markText")
    if not mark_text:
        return snapshot
    try:
        generated = mark_image_service.generate(mark_text)
    except MarkImageGenerationError as exc:
        raise PurchaseOrderValidationError(str(exc)) from exc
    output = {**snapshot, "mark": mark_text, "mark_image_path": generated.storage_path}
    existing_defaults = output.get("ledger_defaults") if isinstance(output.get("ledger_defaults"), dict) else {}
    output["ledger_defaults"] = {
        **_string_values(existing_defaults),
        "mark": mark_text,
        "mark_image_path": generated.storage_path,
    }
    return output


def _generated_mark_image_path(
    mark_text: str,
    *,
    mark_image_service: MarkImageService | None,
) -> str:
    if mark_image_service is None or not mark_text.strip():
        return ""
    try:
        return mark_image_service.generate(mark_text).storage_path
    except MarkImageGenerationError as exc:
        raise PurchaseOrderValidationError(str(exc)) from exc


def _line_snapshot_with_ledger(line_snapshot: dict[str, object], source_snapshot: dict[str, object]) -> dict[str, object]:
    ledger_defaults = _ledger_defaults_from_snapshot(source_snapshot)
    output = {**line_snapshot}
    existing_snapshot = output.get("snapshot")
    if isinstance(existing_snapshot, dict):
        output.update(existing_snapshot)
    output["ledger_defaults"] = {
        **ledger_defaults,
        **_ledger_defaults_from_snapshot(output),
    }
    for key in (
        "order_no",
        "customer_merge_key",
        "customer_name",
        "customer_address",
        "customer_phone",
        "consignee",
        "mark",
        "mark_image_url",
        "mark_image_path",
        "shipment",
        "destination_port",
        "paid_amount",
        "paid_currency",
        "purchase_contract_no",
    ):
        if key in output["ledger_defaults"] and not output.get(key):
            output[key] = output["ledger_defaults"][key]
    return output


def _ledger_defaults_from_snapshot(snapshot: dict[str, object]) -> dict[str, str]:
    defaults: dict[str, str] = {}
    existing = snapshot.get("ledger_defaults")
    existing_strings: dict[str, str] = {}
    if isinstance(existing, dict):
        existing_strings = _string_values(existing)
        defaults.update(existing_strings)
    aliases = {
        "order_no": ("order_no", "orderNo"),
        "customer_merge_key": ("customer_merge_key", "customerMergeKey"),
        "customer_id": ("customer_id", "customerId"),
        "muledger_customer_id": ("muledger_customer_id", "muledgerCustomerId"),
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
        "purchase_contract_no": ("purchase_contract_no", "purchaseContractNo"),
    }
    for canonical, keys in aliases.items():
        value = next(
            (
                _snapshot_text(snapshot, key) or existing_strings.get(key, "")
                for key in keys
                if _snapshot_text(snapshot, key) or existing_strings.get(key, "")
            ),
            None,
        )
        if value:
            defaults[canonical] = value
    if not defaults.get("mark_image_path") and defaults.get("mark_image_url"):
        defaults["mark_image_path"] = defaults["mark_image_url"]
    return defaults


def _string_values(values: dict[object, object]) -> dict[str, str]:
    return {
        str(key): str(value).strip()
        for key, value in values.items()
        if str(value).strip()
    }


def _snapshot_text(snapshot: dict[str, object], key: str) -> str:
    value = snapshot.get(key)
    if value is None:
        return ""
    return str(value).strip()


def _ensure_purchase_order_source_products_exist(
    items: list[Any],
    *,
    session_factory: sessionmaker[Session] | None,
) -> None:
    if any(_source_pi_item_product_deleted(item) for item in items):
        raise PurchaseOrderValidationError(PI_DELETED_PRODUCT_MESSAGE)
    if session_factory is None:
        return
    product_ids = _unique_texts(_clean_text(item.product_id) for item in items if _clean_text(item.product_id))
    if not product_ids:
        return
    with session_factory() as session:
        existing_ids = set(session.scalars(select(Product.id).where(Product.id.in_(product_ids))).all())
    missing_items = [
        item
        for item in items
        if (product_id := _clean_text(item.product_id)) and product_id not in existing_ids
    ]
    if not missing_items:
        return
    missing_lines = _unique_texts(
        f"{_clean_text(item.item_no) or '无货号'} {_clean_text(item.product_name) or '未命名产品'}"
        for item in missing_items
    )
    raise PurchaseOrderValidationError(
        "以下产品已从产品库删除，无法转采购订单，请在 PI 中删除该行或重新选择产品："
        + "；".join(missing_lines)
    )


def _source_pi_item_product_deleted(item: Any) -> bool:
    if getattr(item, "source_product_deleted", False) is True:
        return True
    snapshot = getattr(item, "snapshot", None)
    return isinstance(snapshot, dict) and snapshot.get("source_product_deleted") is True


def _purchase_document_customer_id(session, source, pi_record):
    from mu_contract_api.modules.customers.document_identity import (
        DocumentCustomerRef, formal_code, pi_profile_evidence, resolve_document_customers,
    )

    if session.info.get("staff"):
        from fastapi import HTTPException
        if pi_record is None:
            raise HTTPException(403, "无权使用该来源 PI")
        from ..customers.document_identity import saved_pi_ref, staff_document_codes

        ref = saved_pi_ref(pi_record)
        if source.customer_id != ref.customer_id:
            raise PurchaseOrderValidationError("采购客户必须与来源 PI 一致")

        # A lookup by alias alone cannot authorize a purchase or change billing.
        state, code = staff_document_codes(session, {ref}, None)[ref]
        if state != "current" or (source.muledger_customer_id and source.muledger_customer_id != code):
            raise PurchaseOrderValidationError("请先在来源 PI 中重新匹配并确认客户")
        c = Customer.__table__.c
        local = session.connection().scalar(select(c.id).where(
            c.muledger_customer_id == code, c.is_active.is_(True)
        ))
        if local != ref.customer_id or not local:
            # A print-only alias match cannot by itself reassign downstream billing.
            if not ref.declared_code or not local:
                raise PurchaseOrderValidationError("请先在来源 PI 中重新匹配并确认客户")
            if not session.info["staff"].allows("customer"):
                raise HTTPException(403, "无权核实来源 PI 客户")
            verify = session.info.get("verify_customer")
            if not verify:
                raise HTTPException(503, "暂时无法核实来源 PI 客户")
            verify(code)
        return local
    pi_customer = ((pi_record.pi_payload or {}).get("customer") or {}) if pi_record else {}
    pi_customer_id = pi_customer.get("customer_id")
    profile = pi_profile_evidence(
        pi_record.id if pi_record else "", pi_customer.get("profile_read_id"),
        pi_customer.get("muledger_customer_id"), pi_customer_id,
    )
    order_no = (pi_record.order_no if pi_record else "") or source.order_no or ""
    if pi_customer_id or profile:
        pi_ref = DocumentCustomerRef(pi_customer_id or "", order_no, profile=profile)
        declared = session.get(Customer, source.customer_id)
        match = resolve_document_customers(session, {pi_ref})[pi_ref]
        if match.customer and declared and formal_code(declared.muledger_customer_id) and declared.id != match.customer.id:
            raise PurchaseOrderValidationError("采购客户与来源 PI 的正式客户不一致，请重新匹配客户")
        if match.state == "unbound" and declared and formal_code(declared.muledger_customer_id):
            return declared.id
    else:
        ref = DocumentCustomerRef(source.customer_id, order_no)
        match = resolve_document_customers(session, {ref})[ref]
    if match.customer is not None:
        return match.customer.id
    if match.state == "ambiguous":
        raise PurchaseOrderValidationError("该 ORDER NO 对应多个客户，请先在 PI 中选择客户")
    if match.state == "conflict":
        raise PurchaseOrderValidationError("采购客户编码未能与来源 PI 核实，请重新匹配客户")
    # Manual purchase entry may precede customer sync. Keep the declared source
    # on the purchase snapshot; printing will still require a verified customer.
    return source.customer_id


def preview_purchase_order_from_pi(
    payload: PurchaseOrderPreviewRequest,
    *,
    session_factory: sessionmaker[Session] | None = None,
    mark_image_service: MarkImageService | None = None,
    _verified_customer_id: str | None = None,
) -> PurchaseOrderOutput:
    if not payload.source_pi.items:
        raise PurchaseOrderValidationError("Purchase order requires at least one PI item")

    customer_id = _verified_customer_id or payload.source_pi.customer_id
    if session_factory is not None and _verified_customer_id is None:
        with session_factory() as session:
            pi = session.get(BusinessPiRecord, payload.source_pi.pi_id)
            customer_id = _purchase_document_customer_id(session, payload.source_pi, pi)
    _ensure_purchase_order_source_products_exist(payload.source_pi.items, session_factory=session_factory)
    staff = session_factory is not None and session_factory.kw.get("info", {}).get("staff")
    source = payload.source_pi.model_dump(mode="json")
    source_snapshot = _normalized_source_pi_snapshot(document_snapshot(source) if staff else source)
    if staff:
        source_snapshot["customer_id"] = customer_id
        defaults = source_snapshot["ledger_defaults"]
        for alias in ("customerId", "muledger_customer_id", "muledgerCustomerId"):
            defaults.pop(alias, None)
        defaults["customer_id"] = customer_id
    purchase_contract_no = _clean_text(source_snapshot.get("purchase_contract_no"))
    if purchase_contract_no:
        source_snapshot["purchase_contract_no"] = purchase_contract_no
    source_snapshot = _snapshot_with_generated_mark_image(source_snapshot, mark_image_service=mark_image_service)
    lines: list[PurchaseOrderLineOutput] = []
    total = Decimal("0")
    for index, item in enumerate(payload.source_pi.items, start=1):
        amount = _money(item.quantity * item.unit_price)
        total += amount
        line_snapshot = _line_snapshot_with_ledger(source_snapshot["items"][index - 1], source_snapshot)
        if purchase_contract_no:
            line_snapshot["purchase_contract_no"] = purchase_contract_no
        line_snapshot[SNAPSHOT_EDITED_FIELDS_KEY] = []
        line_snapshot[SOURCE_PI_SEQUENCE_KEY] = _source_pi_sequence(line_snapshot, fallback=index)
        source_pi_line_id = _clean_text(item.line_id)
        if source_pi_line_id:
            line_snapshot["source_pi_line_id"] = source_pi_line_id
            sales_price = _snapshot_decimal(
                line_snapshot,
                "sales_unit_price",
                "salesUnitPrice",
                "quoteUnitPrice",
                "quote_unit_price",
            )
            if sales_price is None:
                sales_price = item.unit_price
            line_snapshot["pi_price_origin"] = linked_pi_price_origin(
                sales_price=sales_price,
                purchase_price=item.unit_price,
                updated_at=payload.confirmed_at,
            )
        line_snapshot = _snapshot_with_generated_mark_image(line_snapshot, mark_image_service=mark_image_service)
        lines.append(
            PurchaseOrderLineOutput(
                id=f"{payload.purchase_order_id}-line-{index}",
                product_id=item.product_id,
                item_no=item.item_no,
                product_name=item.product_name,
                quantity=_quantity(item.quantity),
                unit=item.unit,
                unit_price=_quantity(item.unit_price),
                currency=payload.source_pi.currency,
                amount=str(amount),
                packing=item.packing,
                snapshot=line_snapshot,
            )
        )

    return PurchaseOrderOutput(
        purchase_order_id=payload.purchase_order_id,
        purchase_order_no=payload.purchase_order_no,
        source_pi_id=payload.source_pi.pi_id,
        source_pi_file_id=payload.source_pi.pi_file_id,
        customer_id=customer_id,
        customer_name=payload.source_pi.customer_name,
        status="confirmed",
        currency=payload.source_pi.currency,
        trade_terms=payload.source_pi.trade_terms,
        payment_terms=payload.source_pi.payment_terms,
        delivery_date=payload.source_pi.delivery_date,
        total_amount=str(_money(total)),
        confirmed_by_account_id=payload.confirmed_by_account_id,
        confirmed_at=payload.confirmed_at,
        remarks=payload.remarks,
        lines=lines,
        snapshot=source_snapshot,
    )


def execute_purchase_order_from_pi(
    payload: PurchaseOrderExecuteRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
) -> PurchaseOrderOutput:
    with session_factory() as session:
        pi = session.get(BusinessPiRecord, payload.source_pi.pi_id)
        customer_id = _purchase_document_customer_id(session, payload.source_pi, pi)
    require_document_execution_permission(
        actor=payload.actor,
        requested_by_account_id=payload.requested_by_account_id,
        action=PURCHASE_ORDER_CREATE_PERMISSION,
        target_customer_id=customer_id,
        object_type="purchase_order",
        object_id=payload.purchase_order_id,
    )
    output = preview_purchase_order_from_pi(
        payload,
        session_factory=session_factory,
        mark_image_service=mark_image_service,
        _verified_customer_id=customer_id,
    )
    with session_scope(session_factory) as session:
        existing_by_no = session.scalar(
            select(PurchaseOrderRecord).where(PurchaseOrderRecord.purchase_order_no == payload.purchase_order_no)
        )
        if existing_by_no is not None and existing_by_no.id != payload.purchase_order_id:
            raise PurchaseOrderConflictError("Purchase order number already exists")

        pi_record = session.scalar(select(BusinessPiRecord).where(
            BusinessPiRecord.id == payload.source_pi.pi_id).with_for_update()
            .execution_options(populate_existing=True))
        if payload.expected_source_order_no is not None:
            owner = pi_matching_order_no(session, payload.expected_source_order_no)
            if pi_record is None or (owner is not None and owner.id != pi_record.id):
                raise PurchaseOrderConflictError("来源 PI 已变化，请重新打开这张 PI 后再转采购")
        if payload.expected_source_updated_at is not None and (
            pi_record is None or pi_record.updated_at.isoformat() != payload.expected_source_updated_at
        ):
            raise PurchaseOrderConflictError("转采购期间这张 PI 已被修改，请重新打开后再转采购")
        if _purchase_document_customer_id(session, payload.source_pi, pi_record) != customer_id:
            raise PurchaseOrderConflictError("来源 PI 的客户已变化，请重新预览采购订单")
        lock_purchase_orders(session, [output.purchase_order_id])
        pi_customer = ((pi_record.pi_payload or {}).get("customer") or {}) if pi_record is not None else {}
        if pi_customer.get("profile_read_id"):
            # Staff already revalidated the saved read and resolved customer
            # under the PI lock. The historical nested key may be empty or stale.
            if not session.info.get("staff") and pi_customer.get("customer_id") != customer_id:
                raise PurchaseOrderConflictError("采购客户与来源 PI 的固定客户编码不一致")
            profile = pi_customer.get("profile_snapshot")
            inherited = {"customer_profile": document_profile(profile) if session.info.get("staff") else profile,
                         "muledger_customer_id": pi_customer.get("muledger_customer_id"),
                         "customer_profile_read_id": pi_customer["profile_read_id"],
                         "customer_name": pi_customer.get("name", ""),
                         "customer_address": pi_customer.get("address", ""),
                         "customer_phone": pi_customer.get("phone", ""),
                         "mark": pi_customer.get("mark", ""),
                         "consignee": pi_customer.get("consignee", "")}
            output.snapshot.update(inherited)
            for inherited_line in output.lines:
                inherited_line.snapshot.update(inherited)
        if customer_id == payload.source_pi.customer_id and not session.info.get("staff"):
            _ensure_purchase_order_customer(session, payload.source_pi)
        order = session.get(PurchaseOrderRecord, output.purchase_order_id)
        if (session.info.get("staff") and order and customer_id != payload.source_pi.customer_id
                and order.customer_id != customer_id):
            raise PurchaseOrderConflictError("已有采购单的客户与来源 PI 不一致，请先核对客户")
        previous_line_created_at_by_id: dict[str, str] = {}
        previous_line_created_at_by_source_key: dict[str, str] = {}
        previous_line_factory_by_id: dict[str, str] = {}
        previous_line_factory_by_source_key: dict[str, str] = {}
        previous_line_snapshot_by_id: dict[str, dict[str, Any]] = {}
        previous_line_snapshot_by_source_key: dict[str, dict[str, Any]] = {}
        previous_line_values_by_id: dict[str, dict[str, Any]] = {}
        previous_line_values_by_source_key: dict[str, dict[str, Any]] = {}
        previous_line_record_by_id: dict[str, PurchaseOrderLineRecord] = {}
        previous_line_record_by_source_key: dict[str, PurchaseOrderLineRecord] = {}
        previous_deleted_line_markers: dict[str, str] = {}
        old_lines: list[PurchaseOrderLineRecord] = []
        if order is None:
            order = PurchaseOrderRecord(
                id=output.purchase_order_id,
                purchase_order_no=output.purchase_order_no,
                source_pi_id=output.source_pi_id,
                source_pi_file_id=output.source_pi_file_id,
                customer_id=output.customer_id,
                customer_name=output.customer_name,
                status=output.status,
                currency=output.currency,
                trade_terms=output.trade_terms,
                payment_terms=output.payment_terms,
                delivery_date=output.delivery_date,
                total_amount=Decimal(output.total_amount),
                confirmed_by_account_id=output.confirmed_by_account_id,
                confirmed_at=output.confirmed_at,
                remarks=output.remarks,
                snapshot=output.snapshot,
            )
            session.add(order)
        else:
            previous_confirmed_at = order.confirmed_at
            previous_deleted_line_markers = _purchase_order_deleted_line_markers(order.snapshot)
            old_lines = session.scalars(
                select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.purchase_order_id == output.purchase_order_id)
            ).all()
            for old_line in old_lines:
                previous_line_record_by_id[old_line.id] = old_line
                old_created_at = _purchase_order_line_created_at(
                    old_line,
                    fallback_confirmed_at=previous_confirmed_at,
                )
                previous_line_created_at_by_id[old_line.id] = old_created_at
                source_line_key = _snapshot_first_text(old_line.snapshot or {}, "source_pi_line_key")
                old_factory = _line_snapshot_text(old_line, "factory", "production_factory", default="")
                old_snapshot = dict(old_line.snapshot or {})
                old_values = {
                    "product_name": old_line.product_name,
                    "quantity": old_line.quantity,
                    "unit_price": old_line.unit_price,
                }
                previous_line_snapshot_by_id[old_line.id] = old_snapshot
                previous_line_values_by_id[old_line.id] = old_values
                if old_factory:
                    previous_line_factory_by_id[old_line.id] = old_factory
                if source_line_key:
                    previous_line_record_by_source_key[source_line_key] = old_line
                    previous_line_created_at_by_source_key[source_line_key] = old_created_at
                    previous_line_snapshot_by_source_key[source_line_key] = old_snapshot
                    previous_line_values_by_source_key[source_line_key] = old_values
                    if old_factory:
                        previous_line_factory_by_source_key[source_line_key] = old_factory
            order.purchase_order_no = output.purchase_order_no
            order.source_pi_id = output.source_pi_id
            order.source_pi_file_id = output.source_pi_file_id
            order.customer_id = output.customer_id
            order.customer_name = output.customer_name
            order.status = output.status
            order.currency = output.currency
            order.trade_terms = output.trade_terms
            order.payment_terms = output.payment_terms
            order.delivery_date = output.delivery_date
            order.total_amount = Decimal(output.total_amount)
            order.confirmed_by_account_id = output.confirmed_by_account_id
            order.confirmed_at = output.confirmed_at
            order.remarks = output.remarks
            order.snapshot = output.snapshot
        session.flush()
        source_line_metadata = _source_pi_line_metadata_for_purchase_output(session, output)
        if payload.remember_product_defaults:
            for line in output.lines:
                metadata = source_line_metadata.get(line.id, {})
                supplied_id = _payload_text(line.snapshot, "source_pi_line_id")
                if metadata.get("product_id") != line.product_id or (
                    supplied_id and supplied_id != metadata.get("source_pi_line_id")
                ):
                    raise PurchaseOrderConflictError("来源 PI 明细已变化，请重新打开这张 PI 后再转采购")
        consumed_deleted_line_markers: set[str] = set()
        kept_old_line_ids: set[str] = set()
        identity_lines: list[PurchaseOrderLineRecord] = []
        added_product_ids: set[str] = set()
        persisted_total = Decimal("0")
        for line in output.lines:
            line_snapshot = dict(line.snapshot or {})
            metadata = source_line_metadata.get(line.id, {})
            source_line_key = str(metadata.get("source_pi_line_key") or "").strip()
            if source_line_key:
                line_snapshot["source_pi_line_key"] = source_line_key
            metadata_source_pi_line_id = str(metadata.get("source_pi_line_id") or "").strip()
            if metadata_source_pi_line_id:
                line_snapshot["source_pi_line_id"] = metadata_source_pi_line_id
            source_pi_line_id = _snapshot_first_text(line_snapshot, "source_pi_line_id") or None
            source_pi_sequence = _source_pi_sequence(line_snapshot, fallback=0)
            metadata_sequence = metadata.get(SOURCE_PI_SEQUENCE_KEY)
            if metadata_sequence is not None:
                source_pi_sequence = _source_pi_sequence({SOURCE_PI_SEQUENCE_KEY: metadata_sequence}, fallback=source_pi_sequence)
            if source_pi_sequence:
                line_snapshot[SOURCE_PI_SEQUENCE_KEY] = source_pi_sequence
            existing_record = previous_line_record_by_source_key.get(source_line_key) if source_line_key else None
            if existing_record is None:
                legacy_candidate = previous_line_record_by_id.get(line.id)
                if legacy_candidate is not None and not _snapshot_first_text(
                    legacy_candidate.snapshot or {},
                    "source_pi_line_key",
                ):
                    existing_record = legacy_candidate
            if existing_record is not None:
                identity_lines.append(existing_record)
                existing_snapshot = dict(existing_record.snapshot or {})
                snapshot_changed = False
                if source_line_key and not _snapshot_first_text(existing_snapshot, "source_pi_line_key"):
                    existing_snapshot["source_pi_line_key"] = source_line_key
                    snapshot_changed = True
                if source_pi_line_id and not _snapshot_first_text(existing_snapshot, "source_pi_line_id"):
                    existing_snapshot["source_pi_line_id"] = source_pi_line_id
                    snapshot_changed = True
                if source_pi_sequence and not _source_pi_sequence(existing_snapshot, fallback=0):
                    existing_snapshot[SOURCE_PI_SEQUENCE_KEY] = source_pi_sequence
                    snapshot_changed = True
                if source_pi_line_id and existing_record.source_pi_line_id != source_pi_line_id:
                    existing_record.source_pi_line_id = source_pi_line_id
                if snapshot_changed:
                    existing_record.snapshot = existing_snapshot
                    existing_record.row_version += 1
                kept_old_line_ids.add(existing_record.id)
                persisted_total += _money(existing_record.amount)
                continue
            record_id = _purchase_line_record_id_for_incremental_handoff(
                purchase_order_id=output.purchase_order_id,
                preview_line_id=line.id,
                source_pi_line_id=source_pi_line_id,
                source_line_key=source_line_key,
                source_pi_sequence=source_pi_sequence,
                existing_by_id=previous_line_record_by_id,
            )
            line_snapshot["created_at"] = (
                previous_line_created_at_by_source_key.get(source_line_key or "")
                or previous_line_created_at_by_id.get(record_id)
                or output.confirmed_at
            )
            previous_factory = (
                previous_line_factory_by_source_key.get(source_line_key or "")
                or previous_line_factory_by_id.get(record_id)
                or ""
            )
            if previous_factory:
                _set_snapshot_text(line_snapshot, previous_factory, "factory", "production_factory")
            previous_snapshot = (
                previous_line_snapshot_by_source_key.get(source_line_key or "")
                or previous_line_snapshot_by_id.get(record_id)
            )
            line_snapshot, edited_fields = _purchase_line_snapshot_with_previous_edited_values(
                line_snapshot,
                previous_snapshot,
            )
            previous_values = (
                previous_line_values_by_source_key.get(source_line_key or "")
                or previous_line_values_by_id.get(record_id)
                or {}
            )
            line_snapshot.pop(PURCHASE_LINE_READDED_AT_KEY, None)
            if source_line_key and source_line_key in previous_deleted_line_markers:
                line_snapshot[PURCHASE_LINE_READDED_AT_KEY] = output.confirmed_at
                consumed_deleted_line_markers.add(source_line_key)
            record_quantity = (
                previous_values.get("quantity") if "quantity" in edited_fields else Decimal(line.quantity)
            )
            record_unit_price = (
                previous_values.get("unit_price") if "purchase_unit_price" in edited_fields else Decimal(line.unit_price)
            )
            record_product_name = (
                previous_values.get("product_name") if "product_name" in edited_fields else line.product_name
            )
            record_quantity = record_quantity if isinstance(record_quantity, Decimal) else Decimal(str(record_quantity))
            record_unit_price = record_unit_price if isinstance(record_unit_price, Decimal) else Decimal(str(record_unit_price))
            record_amount = _money(record_quantity * record_unit_price)
            persisted_total += record_amount
            record = PurchaseOrderLineRecord(
                id=record_id,
                purchase_order_id=output.purchase_order_id,
                source_pi_line_id=source_pi_line_id,
                product_id=line.product_id,
                item_no=line.item_no,
                product_name=record_product_name,
                quantity=record_quantity,
                unit=line.unit,
                unit_price=record_unit_price,
                currency=line.currency,
                amount=record_amount,
                packing=line.packing,
                snapshot=line_snapshot,
            )
            session.add(record)
            identity_lines.append(record)
            added_product_ids.add(record.product_id)
        try:
            bound_ids = bind_purchase_factories(session, identity_lines, actor_id=payload.confirmed_by_account_id)
        except FactoryIdentityConflict as exc:
            raise PurchaseOrderConflictError(str(exc)) from exc
        for old_line in old_lines:
            if old_line.id in bound_ids:
                old_line.row_version += 1
        for old_line in old_lines:
            if old_line.id in kept_old_line_ids:
                continue
            kept_old_line_ids.add(old_line.id)
            persisted_total += _money(old_line.amount)
        order.total_amount = _money(persisted_total)
        if payload.remember_product_defaults and added_product_ids:
            _remember_transferred_pi_product_defaults(session, pi_record, [*old_lines, *identity_lines], added_product_ids)
        if previous_deleted_line_markers:
            remaining_deleted_markers = {
                key: value
                for key, value in previous_deleted_line_markers.items()
                if key not in consumed_deleted_line_markers
            }
            order.snapshot = _purchase_order_snapshot_with_deleted_line_markers(
                order.snapshot,
                remaining_deleted_markers,
            )
        session.flush()
        _refresh_purchase_status(session, output.source_pi_id)
        session.flush()
        return _purchase_order_output_from_record(session, order)


def list_purchase_orders(*, session_factory: sessionmaker[Session], limit: int = 100) -> PurchaseOrderListResult:
    normalized_limit = max(1, min(limit, 500))
    with session_factory() as session:
        orders = session.scalars(
            select(PurchaseOrderRecord).order_by(desc(PurchaseOrderRecord.confirmed_at)).limit(normalized_limit)
        ).all()
        return PurchaseOrderListResult(orders=[_purchase_order_summary(session, order) for order in orders])


def _source_pi_line_metadata_for_purchase_output(
    session: Session,
    output: PurchaseOrderOutput,
) -> dict[str, dict[str, object]]:
    pi_record = session.get(BusinessPiRecord, output.source_pi_id)
    if pi_record is None:
        return {}
    source_lines = _source_pi_payload_lines(pi_record.pi_payload if isinstance(pi_record.pi_payload, dict) else {}) or _source_pi_payload_lines(
        pi_record.snapshot if isinstance(pi_record.snapshot, dict) else {}
    )
    remaining = list(enumerate(source_lines))
    metadata: dict[str, dict[str, object]] = {}
    for output_line in output.lines:
        explicit_source_line_id = _snapshot_first_text(
            output_line.snapshot,
            "source_pi_line_id",
            "sourcePiLineId",
        )
        matched_index = (
            next(
                (
                    index
                    for index, (_, source_line) in enumerate(remaining)
                    if _payload_text(source_line, "line_id", "lineId", "id")
                    == explicit_source_line_id
                ),
                None,
            )
            if explicit_source_line_id
            else None
        )
        natural_key = _source_line_match_key(
            {
                "product_id": output_line.product_id,
                "item_no": output_line.item_no,
                "quantity": output_line.quantity,
                "unit": output_line.unit,
                "packing": output_line.packing or "",
            }
        )
        if matched_index is None:
            matched_index = next(
                (
                    index
                    for index, (_, source_line) in enumerate(remaining)
                    if _source_line_match_key(source_line) == natural_key
                ),
                None,
            )
        if matched_index is None:
            continue
        source_index, source_line = remaining.pop(matched_index)
        metadata[output_line.id] = {
            "product_id": _payload_text(source_line, "product_id", "productId"),
            "source_pi_line_key": source_pi_line_key_for_purchase_line(source_line=source_line, source_index=source_index),
            "source_pi_line_id": _source_pi_line_identity(
                source_line,
                pi_id=output.source_pi_id,
                source_index=source_index,
            ),
            SOURCE_PI_SEQUENCE_KEY: _source_pi_sequence(source_line, fallback=source_index + 1),
        }
    return metadata


def _refresh_purchase_status(session: Session, pi_id: str) -> None:
    # Only this transaction's recomputed fields on this readable PI may bypass pi.write.
    session.flush()
    session.info["purchase_status_pi"] = pi_id
    try:
        derive_and_set_pi_record_status(pi_id, session=session)
        session.flush()
    finally:
        session.info.pop("purchase_status_pi", None)


def _writable_default_products(session: Session, product_ids: set[str]) -> set[str]:
    from ..accounts.models import Account, BusinessOwnership

    # A revoked or deleted source must still reject the purchase, not just skip memory.
    seen = set(session.scalars(select(Product.id).where(Product.id.in_(product_ids))
                               .order_by(Product.id).with_for_update(key_share=True)))
    if seen != product_ids:
        raise PurchaseOrderConflictError(PURCHASE_DELETED_PRODUCT_MESSAGE)
    staff = session.info.get("staff")
    if not staff:
        return seen
    if not staff.allows("product", "write"):
        return set()
    owners = session.execute(
        select(BusinessOwnership.object_id, Account.muledger_user_id)
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .where(BusinessOwnership.kind == "products", BusinessOwnership.object_id.in_(seen))
        .order_by(BusinessOwnership.object_id).with_for_update(of=BusinessOwnership)
    )
    return {key for key, uid in owners if staff.manages(uid) and staff.visible("product", uid)}


def _remember_transferred_pi_product_defaults(
    session: Session, pi: BusinessPiRecord, purchase_lines: list[PurchaseOrderLineRecord], product_ids: set[str],
) -> None:
    product_ids = _writable_default_products(session, product_ids)
    if not product_ids:
        return
    source_lines = _source_pi_payload_lines(pi.pi_payload or {}) or _source_pi_payload_lines(pi.snapshot or {})
    transferred = {(line.source_pi_line_id, line.product_id) for line in purchase_lines if line.source_pi_line_id}
    legacy_positions = {(_purchase_line_source_pi_sequence(line), line.product_id) for line in purchase_lines
                        if not line.source_pi_line_id}
    fields_by_product: dict[str, dict[str, Any]] = {}
    for index, line in enumerate(source_lines):
        product_id = _payload_text(line, "product_id", "productId")
        identity = _source_pi_line_identity(line, pi_id=pi.id, source_index=index)
        if product_id not in product_ids or (
            (identity, product_id) not in transferred and (index + 1, product_id) not in legacy_positions
        ):
            continue
        fields = fields_by_product.setdefault(product_id, {})
        for field, keys in (
            ("default_factory", ("factory",)),
            ("category", ("product_category", "productCategory")),
            ("chinese_name", ("chinese_name", "chineseName")),
            ("chinese_packing", ("chinese_packing", "chinesePacking")),
            ("chinese_specification", ("chinese_specification", "chineseSpecification")),
            ("purchase_unit", ("purchase_unit", "purchaseUnit")),
            ("english_unit", ("english_unit", "englishUnit")),
        ):
            if value := _payload_text(line, *keys):
                fields[field] = value
        try:
            cost = Decimal(_payload_text(line, "purchase_unit_price", "purchaseUnitPrice") or "0")
        except InvalidOperation:
            continue
        if cost.is_finite() and cost > 0:
            fields["default_purchase_unit_price"] = cost
    updates = {product_id: ProductOverrideInput(**values) for product_id, values in fields_by_product.items() if values}
    try:
        apply_product_business_defaults(session, updates)
    except LookupError as exc:
        raise PurchaseOrderConflictError(PURCHASE_DELETED_PRODUCT_MESSAGE) from exc


def _source_pi_line_identity(source_line: dict[str, Any], *, pi_id: str, source_index: int) -> str:
    return _payload_text(source_line, "line_id", "lineId", "id") or f"{pi_id}-line-{source_index + 1}"


def _purchase_line_record_id_for_incremental_handoff(
    *,
    purchase_order_id: str,
    preview_line_id: str,
    source_pi_line_id: str | None,
    source_line_key: str,
    source_pi_sequence: int,
    existing_by_id: dict[str, PurchaseOrderLineRecord],
) -> str:
    candidates = [preview_line_id]
    if source_pi_sequence > 0:
        candidates.append(f"{purchase_order_id}-line-{source_pi_sequence}")
    for candidate in candidates:
        if candidate and len(candidate) <= 36 and candidate not in existing_by_id:
            return candidate
    identity = source_pi_line_id or source_line_key or preview_line_id
    digest = hashlib.sha256(f"{purchase_order_id}\0{identity}".encode()).hexdigest()[:24]
    return f"po-line-{digest}"


def _normalize_search_text(value: object) -> str:
    return str(value or "").strip().casefold()


def _status_filter_set(statuses: list[str] | None) -> set[str]:
    return {_clean_text(status) for status in statuses or [] if _clean_text(status)}


def list_purchase_order_line_pool(
    *,
    session_factory: sessionmaker[Session],
    status: str = "default",
    query: str | None = None,
    statuses: list[str] | None = None,
) -> PurchaseOrderLinePoolListResult:
    normalized_status = (status or "default").strip().lower()
    with session_factory() as session:
        lines = session.scalars(
            select(PurchaseOrderLineRecord)
            .outerjoin(PurchaseOrderRecord, PurchaseOrderRecord.id == PurchaseOrderLineRecord.purchase_order_id)
            .order_by(PurchaseOrderRecord.confirmed_at.desc(), PurchaseOrderLineRecord.id)
        ).all()
        order_ids = {line.purchase_order_id for line in lines}
        orders = {
            order.id: order
            for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
        } if order_ids else {}
        products = _products_by_product_id(session, product_ids=sorted({line.product_id for line in lines if line.product_id}))
        product_overrides = _product_overrides_by_product_id(
            session,
            product_ids=sorted({line.product_id for line in lines if line.product_id}),
        )
        attachment_state = _contract_attachment_state_by_line_id(session)
        product_attachment_defaults = _attachment_defaults_by_line_id(
            session,
            lines=lines,
            orders_by_id=orders,
        )
        rows = [
            _purchase_order_line_pool_row(
                session,
                line,
                order=orders.get(line.purchase_order_id),
                product=products.get(line.product_id),
                product_override=product_overrides.get(line.product_id),
                attachment_default=product_attachment_defaults.get(line.id),
                attachment_state=attachment_state.get(line.id),
            )
            for line in lines
        ]
    filtered = [row for row in rows if _line_pool_status_matches(row.status, normalized_status)]
    sorted_rows = _sort_purchase_order_line_pool_rows(filtered)
    matched_rows = _filter_purchase_order_line_pool_rows(sorted_rows, query=query, statuses=statuses)
    return PurchaseOrderLinePoolListResult(
        rows=matched_rows,
        order_summaries=_purchase_order_line_pool_order_summaries(matched_rows),
    )


def list_purchase_order_line_pool_page(
    *, session_factory: sessionmaker[Session], status: str = "default", limit: int = 50,
    cursor: str | None = None, query: str | None = None, statuses: list[str] | None = None,
    master_search_marks: dict | None = None, missing_only: bool = False,
) -> PurchaseOrderLinePoolCursorPage:
    return purchase_catalog.list_page(session_factory=session_factory, status=status, limit=limit,
                                      cursor=cursor, query=query, statuses=statuses, master_search_marks=master_search_marks, missing_only=missing_only)


def list_purchase_order_line_pool_children(
    *, session_factory: sessionmaker[Session], order_no: str, status: str = "all", limit: int = 100,
    cursor: str | None = None,
) -> PurchaseOrderLinePoolChildrenResult:
    return purchase_catalog.list_children(session_factory=session_factory, order_no=order_no,
                                          status=status, limit=limit, cursor=cursor)


def get_purchase_order(
    purchase_order_id: str,
    *,
    session_factory: sessionmaker[Session],
) -> PurchaseOrderOutput:
    with session_factory() as session:
        order = session.get(PurchaseOrderRecord, purchase_order_id)
        if order is None:
            raise PurchaseOrderNotFoundError(f"Purchase order {purchase_order_id} was not found")
        return _purchase_order_output_from_record(session, order)


def delete_purchase_order(
    purchase_order_id: str,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    recovery_days: int = 30,
) -> PurchaseOrderDeleteResult:
    now = _timestamp()
    with session_scope(session_factory) as session:
        lock_purchase_orders(session, [purchase_order_id])
        order = session.get(PurchaseOrderRecord, purchase_order_id)
        if order is None:
            raise PurchaseOrderNotFoundError(f"采购订单不存在：{purchase_order_id}")
        from ..accounts.deletion import delete_children, require_management

        require_management(session, "purchase_orders", order.id)
        source_pi_id = order.source_pi_id
        contract_id = _stable_business_id("contract", purchase_order_id)
        if session.scalar(select(ShipmentAllocationRecord.id).where(ShipmentAllocationRecord.contract_id == contract_id)):
            raise PurchaseOrderValidationError("这个采购订单已经产生出货记录，不能直接删除；请先处理对应出货。")
        if session.scalar(select(InvoiceSet.id).where(InvoiceSet.contract_id == contract_id)):
            raise PurchaseOrderValidationError("这个采购订单已经产生发票记录，不能直接删除；请先处理对应发票。")

        attachment_files = session.scalars(
            select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.purchase_order_id == purchase_order_id)
        ).all()
        attachment_batch_ids = {
            file_record.batch_id
            for file_record in attachment_files
        }
        attachment_batches = session.scalars(
            select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.purchase_order_id == purchase_order_id)
        ).all()
        attachment_batch_ids.update(batch.id for batch in attachment_batches)
        for batch in attachment_batches:
            for file_record in session.scalars(
                select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.batch_id == batch.id)
            ).all():
                if file_record not in attachment_files:
                    attachment_files.append(file_record)

        attachment_file_ids = {file_record.id for file_record in attachment_files}
        shipment_row_filters = [ShipmentWorklistRowRecord.purchase_order_id == purchase_order_id]
        if attachment_batch_ids:
            shipment_row_filters.append(ShipmentWorklistRowRecord.source_attachment_batch_id.in_(attachment_batch_ids))
        if attachment_file_ids:
            shipment_row_filters.append(ShipmentWorklistRowRecord.source_attachment_file_id.in_(attachment_file_ids))
        deleted_shipment_rows = delete_children(session, ShipmentWorklistRowRecord, or_(*shipment_row_filters))
        deleted_files = 0
        for file_record in attachment_files:
            if _delete_contract_attachment_storage_file(
                session,
                file_record,
                deleted_at=now,
                recovery_days=recovery_days,
            ):
                deleted_files += 1
        for batch in attachment_batches:
            _soft_delete_contract_attachment_batch_archive(
                session,
                batch,
                deleted_at=now,
                recovery_days=recovery_days,
            )
        delete_children(session, ContractAttachmentDraftRecord, ContractAttachmentDraftRecord.purchase_order_id == purchase_order_id)
        session.flush()
        if attachment_file_ids:
            delete_children(session, ContractAttachmentFileLineRecord, ContractAttachmentFileLineRecord.file_id.in_(attachment_file_ids))
            session.flush()
            delete_children(session, ContractAttachmentFileRecord, ContractAttachmentFileRecord.id.in_(attachment_file_ids))
            session.flush()
        if attachment_batch_ids:
            delete_children(session, ContractAttachmentBatchRecord, ContractAttachmentBatchRecord.id.in_(attachment_batch_ids))
            session.flush()
        deleted_lines = delete_children(session, PurchaseOrderLineRecord, PurchaseOrderLineRecord.purchase_order_id == purchase_order_id)
        _delete_synthetic_sales_context(session, purchase_order_id=purchase_order_id)
        session.delete(order)
        session.flush()
        if source_pi_id:
            derive_and_set_pi_record_status(source_pi_id, session=session)
        return PurchaseOrderDeleteResult(
            deleted=True,
            purchase_order_id=purchase_order_id,
            deleted_lines=deleted_lines,
            deleted_attachment_batches=len(attachment_batch_ids),
            deleted_attachment_files=len(attachment_files),
            deleted_shipment_rows=deleted_shipment_rows,
            deleted_files=deleted_files,
        )


def _delete_editing_attachment_drafts_containing_line(
    session: Session,
    *,
    line_id: str,
) -> dict[str, object]:
    affected_line_ids: list[str] = []
    deleted_drafts = 0
    records = session.scalars(
        select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.status == "editing")
    ).all()
    for record in records:
        current_line_ids = _unique_texts(record.line_ids or [])
        if line_id not in current_line_ids:
            continue
        affected_line_ids.extend(current_line_ids)
        session.delete(record)
        deleted_drafts += 1
    return {
        "affected_line_ids": _unique_texts(affected_line_ids),
        "deleted_drafts": deleted_drafts,
    }


def delete_purchase_order_line(
    line_id: str,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService | None = None,
    cascade_attachment: bool = False,
    recovery_days: int = 30,
) -> PurchaseOrderLineDeleteResult:
    now = _timestamp()
    with session_scope(session_factory) as session:
        line = lock_purchase_line(session, line_id)
        if line is None:
            raise PurchaseOrderNotFoundError(f"采购明细行不存在：{line_id}")
        order = session.get(PurchaseOrderRecord, line.purchase_order_id)
        if order is None:
            raise PurchaseOrderNotFoundError(f"采购订单不存在：{line.purchase_order_id}")
        if session.info.get("staff"):
            from ..accounts.deletion import checked_children, require_management

            require_management(session, "purchase_orders", order.id)
            require_management(session, "purchase_order_lines", line.id)
            checked_children(session, ShipmentWorklistRowRecord,
                             ShipmentWorklistRowRecord.source_purchase_order_line_id == line.id)
            # The recipient's allocation is private even when it prevents deletion.
            with Session(bind=session.connection()) as guard:
                if _purchase_line_has_shipment_allocation(guard, line=line) or _purchase_line_has_invoice(guard, line=line):
                    raise PurchaseOrderValidationError("采购明细已有后续业务，不能直接删除。")
        if _purchase_line_has_shipment_allocation(session, line=line):
            raise PurchaseOrderValidationError("这条采购明细已经进入出货，不能直接删除。")
        if _purchase_line_has_invoice(session, line=line):
            raise PurchaseOrderValidationError("这条采购明细已经产生发票，不能直接删除。")

        attachment_state = _contract_attachment_state_by_line_id(session).get(line_id)
        deleted_attachment_batches = 0
        deleted_attachment_files = 0
        deleted_attachment_drafts = 0
        deleted_shipment_rows = 0
        deleted_files = 0
        affected_attachment_line_ids: list[str] = []
        if attachment_state and attachment_state.get("status") == LINE_STATUS_GENERATED:
            if not cascade_attachment:
                raise PurchaseOrderValidationError("这条采购明细已经生成合同附页，继续删除将连带删除合同附页。")
            if storage is None:
                raise PurchaseOrderValidationError("删除已生成附页的采购明细需要文件存储服务")
            file_id = _clean_text(attachment_state.get("file_id"))
            if not file_id:
                raise PurchaseOrderValidationError("这条采购明细的合同附页文件记录不完整，请先处理合同附页。")
            outcome = _delete_contract_attachment_file_in_session(
                session,
                file_id=file_id,
                storage=storage,
                now=now,
                skip_locked=False,
                recovery_days=recovery_days,
            )
            deleted_attachment_batches += 1 if outcome.batch_deleted else 0
            deleted_attachment_files += 1 if outcome.deleted else 0
            deleted_shipment_rows += outcome.deleted_shipment_rows
            deleted_files += outcome.deleted_storage_files
            affected_attachment_line_ids.extend(outcome.affected_line_ids or [])

        if session.info.get("staff"):
            from ..accounts.deletion import delete_children

            deleted_shipment_rows += delete_children(
                session, ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.source_purchase_order_line_id == line.id
            )
        cleanup = _delete_editing_attachment_drafts_containing_line(
            session,
            line_id=line_id,
        )
        deleted_attachment_drafts += cleanup["deleted_drafts"]
        affected_attachment_line_ids.extend(cleanup["affected_line_ids"])

        source_pi_id = order.source_pi_id
        purchase_order_id = order.id
        source_line_key = _snapshot_first_text(line.snapshot or {}, "source_pi_line_key") or line.id
        if source_line_key:
            deleted_markers = _purchase_order_deleted_line_markers(order.snapshot)
            deleted_markers[source_line_key] = now
            order.snapshot = _purchase_order_snapshot_with_deleted_line_markers(order.snapshot, deleted_markers)
        session.delete(line)
        session.flush()
        remaining_lines = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.purchase_order_id == purchase_order_id)
        ).all()
        purchase_order_deleted = False
        if remaining_lines:
            order.total_amount = _money(sum((remaining.amount for remaining in remaining_lines), Decimal("0")))
        else:
            _delete_synthetic_sales_context(session, purchase_order_id=purchase_order_id)
            session.delete(order)
            purchase_order_deleted = True
        session.flush()
        if source_pi_id:
            derive_and_set_pi_record_status(source_pi_id, session=session)
        _recompute_pi_statuses_for_purchase_line_ids(
            session,
            affected_attachment_line_ids,
            fallback_purchase_order_id=purchase_order_id,
        )
        return PurchaseOrderLineDeleteResult(
            deleted=True,
            line_id=line_id,
            purchase_order_id=purchase_order_id,
            purchase_order_deleted=purchase_order_deleted,
            remaining_lines=len(remaining_lines),
            deleted_attachment_batches=deleted_attachment_batches,
            deleted_attachment_files=deleted_attachment_files,
            deleted_attachment_drafts=deleted_attachment_drafts,
            deleted_shipment_rows=deleted_shipment_rows,
            deleted_files=deleted_files,
        )


def update_purchase_order_line(
    line_id: str,
    payload: PurchaseOrderLineUpdateRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
    actor_account_id: str | None = None,
) -> PurchaseOrderLinePoolRow:
    with session_scope(session_factory) as session:
        line = lock_purchase_line(session, line_id)
        if line is None:
            raise PurchaseOrderNotFoundError(f"采购明细行不存在：{line_id}")
        order = session.get(PurchaseOrderRecord, line.purchase_order_id)
        if order is None:
            raise PurchaseOrderNotFoundError(f"采购订单不存在：{line.purchase_order_id}")
        # A recipient's allocation may be invisible to the source operator.
        # Check only blocking existence, without exposing any downstream facts.
        if session.info.get("staff"):
            actor_account_id = session.info["actor_id"]
            with Session(bind=session.connection()) as guard:
                if _purchase_line_has_shipment_allocation(guard, line=line) or _purchase_line_has_invoice(guard, line=line):
                    raise PurchaseOrderValidationError("采购明细已有后续业务，不能直接修改。")
        elif _purchase_line_has_shipment_allocation(session, line=line):
            raise PurchaseOrderValidationError("这条采购明细已经进入出货，不能直接修改。")
        if _purchase_line_has_invoice(session, line=line):
            raise PurchaseOrderValidationError("这条采购明细已经产生发票，不能直接修改。")

        product = session.get(Product, line.product_id) if line.product_id else None
        product_override = session.scalar(select(ProductOverride).where(
            ProductOverride.product_id == line.product_id)) if line.product_id else None
        defaults = _attachment_defaults_by_line_id(session, lines=[line], orders_by_id={order.id: order})
        current = _purchase_order_line_pool_row(session, line, order=order, product=product,
            product_override=product_override, attachment_default=defaults.get(line.id), attachment_state=None)
        try:
            fields = changed_fields(payload, row=current, line=line, order=order)
        except PurchaseEditConflict as exc:
            raise PurchaseOrderConflictError(str(exc)) from exc
        snapshot = apply_purchase_edit(line, payload, fields, resolve_mark_image=lambda text: _generated_mark_image_path(text, mark_image_service=mark_image_service))

        purchase_price = _snapshot_decimal(
            snapshot,
            "purchaseUnitPrice",
            "purchase_unit_price",
            "default_purchase_unit_price",
            "purchasePrice",
            "purchase_price",
        ) or line.unit_price
        line.amount = _money(line.quantity * purchase_price)
        line.snapshot = snapshot
        try:
            bound_ids = bind_purchase_factories(session, [line], actor_id=actor_account_id)
        except FactoryIdentityConflict as exc:
            raise PurchaseOrderConflictError(str(exc)) from exc
        if fields or bound_ids:
            line.row_version += 1
        order.total_amount = _money(_purchase_total_for_order(session, order))
        product = session.get(Product, line.product_id) if line.product_id else None
        product_override = (
            session.scalar(select(ProductOverride).where(ProductOverride.product_id == line.product_id))
            if line.product_id
            else None
        )
        session.flush()
        if order.source_pi_id:
            _refresh_purchase_status(session, order.source_pi_id)
        attachment_state = _contract_attachment_state_by_line_id(session).get(line.id)
        product_attachment_defaults = _attachment_defaults_by_line_id(
            session,
            lines=[line],
            orders_by_id={order.id: order},
        )
        return _purchase_order_line_pool_row(
            session,
            line,
            order=order,
            product=product,
            product_override=product_override,
            attachment_default=product_attachment_defaults.get(line.id),
            attachment_state=attachment_state,
        )


def _resolve_linked(snapshot: dict[str, Any], field_key: str, parent_value: Any) -> Any:
    if _field_is_edited(snapshot, field_key):
        return snapshot.get(field_key)
    return parent_value


def _purchase_line_snapshot_with_previous_edited_values(
    snapshot: dict[str, Any],
    previous_snapshot: dict[str, Any] | None,
) -> tuple[dict[str, Any], set[str]]:
    if not previous_snapshot:
        return snapshot, set()
    frozen_snapshot = dict(previous_snapshot)
    if not _snapshot_tracks_edited_fields(frozen_snapshot):
        return snapshot, set()
    edited_fields = set(_edited_fields(frozen_snapshot))
    for edited_field in edited_fields:
        for key in PURCHASE_LINE_EDITED_SNAPSHOT_KEYS.get(edited_field, (edited_field,)):
            if key in frozen_snapshot:
                snapshot[key] = deepcopy(frozen_snapshot[key])
    snapshot[SNAPSHOT_EDITED_FIELDS_KEY] = sorted(set(_edited_fields(snapshot)) | edited_fields)
    return snapshot, edited_fields


def _purchase_line_has_shipment_allocation(session: Session, *, line: PurchaseOrderLineRecord) -> bool:
    if session.scalar(select(ShipmentAllocationRecord.id).join(
        ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id
    ).where(ShipmentWorklistRowRecord.source_purchase_order_line_id == line.id).limit(1)):
        return True
    contract_id = _stable_business_id("contract", line.purchase_order_id)
    return bool(
        session.scalar(
            select(ShipmentAllocationRecord.id).where(
                ShipmentAllocationRecord.contract_id == contract_id,
                ShipmentAllocationRecord.item_no == line.item_no,
                ShipmentAllocationRecord.product_id == line.product_id,
            )
        )
    )


def _purchase_line_has_invoice(session: Session, *, line: PurchaseOrderLineRecord) -> bool:
    contract_id = _stable_business_id("contract", line.purchase_order_id)
    invoice_set_ids = select(InvoiceSet.id).where(InvoiceSet.contract_id == contract_id)
    return bool(
        session.scalar(
            select(InvoiceLineRecord.id).where(
                InvoiceLineRecord.invoice_set_id.in_(invoice_set_ids),
                InvoiceLineRecord.item_no == line.item_no,
            )
        )
    )


def _purchase_order_output_from_record(session: Session, order: PurchaseOrderRecord) -> PurchaseOrderOutput:
    lines = session.scalars(
        select(PurchaseOrderLineRecord)
        .where(PurchaseOrderLineRecord.purchase_order_id == order.id)
        .order_by(PurchaseOrderLineRecord.id)
    ).all()
    return PurchaseOrderOutput(
        purchase_order_id=order.id,
        purchase_order_no=order.purchase_order_no,
        source_pi_id=order.source_pi_id,
        source_pi_file_id=order.source_pi_file_id,
        customer_id=order.customer_id,
        customer_name=order.customer_name,
        status=order.status,
        currency=order.currency,
        trade_terms=order.trade_terms,
        payment_terms=order.payment_terms,
        delivery_date=order.delivery_date,
        total_amount=str(_money(order.total_amount)),
        confirmed_by_account_id=order.confirmed_by_account_id,
        confirmed_at=order.confirmed_at,
        remarks=order.remarks,
        lines=[_purchase_order_line_output(line) for line in lines],
        snapshot=document_snapshot(order.snapshot) if session.info.get("staff") else order.snapshot or {},
    )


def _purchase_order_line_output(line: PurchaseOrderLineRecord) -> PurchaseOrderLineOutput:
    return PurchaseOrderLineOutput(
        id=line.id,
        product_id=line.product_id,
        item_no=line.item_no,
        product_name=line.product_name,
        quantity=_quantity(line.quantity),
        unit=line.unit,
        unit_price=_quantity(line.unit_price),
        currency=line.currency,
        amount=str(_money(line.amount)),
        packing=line.packing,
        snapshot=document_snapshot_for(line, line.snapshot or {}),
    )


def _recompute_pi_statuses_for_purchase_line_ids(
    session: Session,
    line_ids: list[str],
    *,
    fallback_purchase_order_id: str | None = None,
) -> None:
    normalized_line_ids = _unique_texts(line_ids)
    source_pi_ids: set[str] = set()
    if normalized_line_ids:
        lines = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
        ).all()
        order_ids = {line.purchase_order_id for line in lines}
        if order_ids:
            source_pi_ids.update(
                order.source_pi_id
                for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
                if order.source_pi_id
            )
    if fallback_purchase_order_id:
        order = session.get(PurchaseOrderRecord, fallback_purchase_order_id)
        if order is not None and order.source_pi_id:
            source_pi_ids.add(order.source_pi_id)
    for source_pi_id in sorted(source_pi_ids):
        _refresh_purchase_status(session, source_pi_id)


def _purchase_order_summary(session: Session, order: PurchaseOrderRecord) -> PurchaseOrderSummary:
    snapshot = order.snapshot or {}
    ledger_defaults = snapshot.get("ledger_defaults") if isinstance(snapshot.get("ledger_defaults"), dict) else {}
    order_no = _purchase_order_business_order_no(order)
    mark = _snapshot_first_text(snapshot, "mark") or _snapshot_first_text(ledger_defaults, "mark")
    purchase_total = _purchase_total_for_order(session, order)
    source_pi_exists = bool(order.source_pi_id and session.get(BusinessPiRecord, order.source_pi_id) is not None)
    return PurchaseOrderSummary(
        purchase_order_id=order.id,
        source_pi_id=order.source_pi_id,
        source_pi_exists=source_pi_exists,
        order_no=order_no,
        purchase_total=str(_money(purchase_total)),
        total_amount=str(_money(order.total_amount)),
        mark=mark,
        status=order.status,
        confirmed_at=order.confirmed_at,
    )


def _purchase_order_line_pool_row(
    session: Session,
    line: PurchaseOrderLineRecord,
    *,
    order: PurchaseOrderRecord | None,
    product: Product | None,
    product_override: ProductOverride | None,
    attachment_default: ProductAttachmentDefault | None,
    attachment_state: dict[str, object] | None,
    source_pi_exists: bool | None = None,
) -> PurchaseOrderLinePoolRow:
    status = str(attachment_state.get("status")) if attachment_state else LINE_STATUS_PENDING
    purchase_price = _snapshot_decimal(
        line.snapshot or {},
        "purchaseUnitPrice",
        "purchase_unit_price",
        "default_purchase_unit_price",
        "purchasePrice",
        "purchase_price",
    ) or line.unit_price
    purchase_total = _money(line.quantity * purchase_price)
    order_no = _purchase_order_business_order_no(order) if order is not None else line.purchase_order_id
    if source_pi_exists is None:
        source_pi_exists = not (order is not None and order.source_pi_id) or session.get(BusinessPiRecord, order.source_pi_id) is not None
    chinese_product_name = _line_chinese_product_name(line, product_override, product)
    factory_value = _purchase_order_line_factory(line, product_override=product_override)
    source_product_deleted = _purchase_line_source_product_deleted(line)
    missing_fields: list[str] = []
    if not factory_value.strip():
        missing_fields.append("工厂")
    if purchase_price <= 0:
        missing_fields.append("采购单价")
    if source_product_deleted:
        missing_fields.append(DELETED_PRODUCT_MISSING_FIELD)
    row = PurchaseOrderLinePoolRow(
        line_id=line.id,
        purchase_order_id=line.purchase_order_id,
        purchase_order_no=order.purchase_order_no if order is not None else line.purchase_order_id,
        source_pi_id=order.source_pi_id if order is not None else "",
        source_pi_exists=source_pi_exists,
        order_no=order_no,
        line_created_at=_purchase_order_line_created_at(
            line,
            fallback_confirmed_at=order.confirmed_at if order is not None else "",
        ),
        source_pi_sequence=_purchase_line_source_pi_sequence(line),
        readded_at=_purchase_line_readded_at(line),
        english_product_name=_line_product_name(line) or line.product_name or line.item_no,
        chinese_product_name=chinese_product_name,
        product_name=chinese_product_name or line.product_name or line.item_no,
        factory=factory_value,
        specification=_line_chinese_specification(line, product_override, product),
        quantity=_display_quantity(line.quantity),
        unit=line.unit,
        purchase_unit_price=_display_quantity(purchase_price),
        purchase_total=str(purchase_total),
        color_detail=_line_snapshot_text(line, "color_detail", "colorDetail", "colors", default=""),
        product_requirement=_line_product_requirement_text(line, attachment_default),
        mark=_line_or_order_mark_text(line, order),
        mark_image_path=_line_or_order_mark_image_path(line, order),
        product_id=line.product_id or "",
        source_product_deleted=source_product_deleted,
        source_product_deleted_message=PURCHASE_DELETED_PRODUCT_MESSAGE if source_product_deleted else None,
        missing_fields=missing_fields,
        ready_for_attachment=not missing_fields,
        status=status,
        status_rank=_line_pool_status_rank(status),
        attachment_file_id=str(attachment_state.get("file_id")) if attachment_state and attachment_state.get("file_id") else None,
        attachment_file_name=str(attachment_state.get("file_name")) if attachment_state and attachment_state.get("file_name") else None,
        attachment_batch_id=str(attachment_state.get("batch_id")) if attachment_state and attachment_state.get("batch_id") else None,
        attachment_batch_name=str(attachment_state.get("batch_name")) if attachment_state and attachment_state.get("batch_name") else None,
        row_version=line.row_version,
    )

    row.edit_baseline = sign_baseline(row, line, order)
    return row


def _purchase_line_source_product_deleted(line: PurchaseOrderLineRecord) -> bool:
    snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    return snapshot.get("source_product_deleted") is True


def _purchase_order_line_created_at(
    line: PurchaseOrderLineRecord,
    *,
    fallback_confirmed_at: str,
) -> str:
    return _snapshot_first_text(line.snapshot or {}, "created_at") or fallback_confirmed_at


def _purchase_order_line_factory(
    line: PurchaseOrderLineRecord,
    *,
    product_override: ProductOverride | None = None,
    default: str = "",
) -> str:
    snapshot = line.snapshot or {}
    if line.factory_profile_id and snapshot.get("__factory_binding_name__"):
        return str(snapshot["__factory_binding_name__"])
    local_factory = _line_snapshot_text(line, "factory", "production_factory", default="")
    product_factory = _clean_text(product_override.default_factory if product_override is not None else None)
    if _field_is_edited(snapshot, "factory"):
        return local_factory
    return (
        product_factory
        or local_factory
        or _clean_text(default)
        or ""
    )


def _purchase_line_source_pi_sequence(line: PurchaseOrderLineRecord) -> int:
    snapshot = line.snapshot or {}
    sequence = _source_pi_sequence(snapshot, fallback=0)
    if sequence:
        return sequence
    source_key = _snapshot_first_text(snapshot, "source_pi_line_key")
    match = re.match(r"^seq\|(\d+)\|", source_key)
    if match:
        return int(match.group(1))
    suffix = re.search(r"-line-(\d+)$", line.id)
    return int(suffix.group(1)) if suffix else 0


def _purchase_line_readded_at(line: PurchaseOrderLineRecord) -> str:
    return _snapshot_first_text(line.snapshot or {}, PURCHASE_LINE_READDED_AT_KEY)


def _sequence_sort_value(value: int) -> int:
    return value if value > 0 else 1_000_000


def _sort_purchase_order_line_pool_rows(rows: list[PurchaseOrderLinePoolRow]) -> list[PurchaseOrderLinePoolRow]:
    rows_by_order_no: dict[str, list[PurchaseOrderLinePoolRow]] = defaultdict(list)
    for row in rows:
        rows_by_order_no[row.order_no].append(row)

    ordered_blocks = sorted(
        rows_by_order_no.items(),
        key=lambda item: (
            -min(_timestamp_sort_value(row.line_created_at) for row in item[1]),
            item[0],
        ),
    )
    return [
        row
        for _, block_rows in ordered_blocks
        for row in sorted(
            block_rows,
            key=lambda item: (
                _sequence_sort_value(item.source_pi_sequence),
                _timestamp_sort_value(item.line_created_at),
                item.line_id,
            ),
        )
    ]


def _purchase_order_line_pool_order_summaries(
    rows: list[PurchaseOrderLinePoolRow],
) -> list[PurchaseOrderLinePoolOrderSummary]:
    rows_by_order_no: dict[str, list[PurchaseOrderLinePoolRow]] = defaultdict(list)
    for row in rows:
        rows_by_order_no[row.order_no].append(row)
    summaries: list[PurchaseOrderLinePoolOrderSummary] = []
    for order_no, order_rows in rows_by_order_no.items():
        earliest = min(order_rows, key=lambda row: (_timestamp_sort_value(row.line_created_at), row.line_id)).line_created_at
        total = Decimal("0")
        for row in order_rows:
            try:
                total += Decimal(str(row.purchase_total or "0"))
            except InvalidOperation:
                continue
        marks = _unique_texts(row.mark for row in order_rows)
        mark_images = _unique_texts(row.mark_image_path for row in order_rows)
        mark_inconsistent = len(marks) > 1
        status = _line_pool_order_summary_status(order_rows)
        selectable_count = sum(
            1
            for row in order_rows
            if row.status == LINE_STATUS_PENDING
            and row.source_pi_exists is not False
            and row.ready_for_attachment is True
        )
        summaries.append(
            PurchaseOrderLinePoolOrderSummary(
                order_no=order_no,
                earliest_line_created_at=earliest,
                line_count=len(order_rows),
                purchase_total=str(_money(total)),
                mark="多个" if mark_inconsistent else (marks[0] if marks else ""),
                mark_image_path=mark_images[0] if mark_images else "",
                mark_inconsistent=mark_inconsistent,
                status=status,
                status_rank=_line_pool_status_rank(status),
                selectable_count=selectable_count,
                missing_line_count=sum(bool(row.missing_fields) for row in order_rows),
            )
        )
    return sorted(
        summaries,
        key=lambda summary: (
            -_timestamp_sort_value(summary.earliest_line_created_at),
            summary.order_no,
        ),
    )


def _filter_purchase_order_line_pool_rows(
    rows: list[PurchaseOrderLinePoolRow],
    *,
    query: str | None,
    statuses: list[str] | None,
) -> list[PurchaseOrderLinePoolRow]:
    search_tokens = _normalize_search_text(query).split()
    status_filters = _status_filter_set(statuses)
    if not search_tokens and not status_filters:
        return rows

    rows_by_order_no: dict[str, list[PurchaseOrderLinePoolRow]] = defaultdict(list)
    for row in rows:
        rows_by_order_no[row.order_no].append(row)
    summaries = {
        summary.order_no: summary
        for summary in _purchase_order_line_pool_order_summaries(rows)
    }
    matched_order_numbers: set[str] = set()
    for order_no, order_rows in rows_by_order_no.items():
        summary = summaries.get(order_no)
        if status_filters and not (
            (summary is not None and summary.status in status_filters)
            or any(row.status in status_filters for row in order_rows)
        ):
            continue
        search_text = _normalize_search_text(
            "\n".join(
                value
                for row in order_rows
                for value in (
                    row.order_no,
                    row.purchase_order_no,
                    row.english_product_name,
                    row.chinese_product_name,
                    row.product_name,
                    row.factory,
                    row.specification,
                    row.color_detail,
                    row.product_requirement,
                    row.mark,
                    row.status,
                    row.line_created_at,
                    " ".join(row.missing_fields),
                )
            )
        )
        if summary is not None:
            search_text = f"{search_text}\n{_normalize_search_text(summary.status)}"
        if search_tokens and not all(token in search_text for token in search_tokens):
            continue
        matched_order_numbers.add(order_no)
    return [row for row in rows if row.order_no in matched_order_numbers]


def _purchase_order_line_pool_summary(
    rows: list[PurchaseOrderLinePoolRow],
    order_summaries: list[PurchaseOrderLinePoolOrderSummary],
) -> PurchaseOrderLinePoolSummary:
    status_counts: dict[str, int] = {}
    for row in rows:
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
    return PurchaseOrderLinePoolSummary(
        total=len(rows),
        order_count=len(order_summaries),
        missing_line_count=sum(bool(row.missing_fields) for row in rows),
        status_counts=status_counts,
    )


def _purchase_order_line_pool_order_cursor_start_index(
    summaries: list[PurchaseOrderLinePoolOrderSummary],
    cursor: str | None,
) -> int:
    marker = decode_cursor(cursor).get("order_no", "")
    if not marker:
        return 0
    for index, summary in enumerate(summaries):
        if summary.order_no == marker:
            return index + 1
    return 0


def _purchase_order_line_pool_line_cursor_start_index(
    rows: list[PurchaseOrderLinePoolRow],
    cursor: str | None,
) -> int:
    marker = decode_cursor(cursor).get("line_id", "")
    if not marker:
        return 0
    for index, row in enumerate(rows):
        if row.line_id == marker:
            return index + 1
    return 0


def _line_pool_order_summary_status(rows: list[PurchaseOrderLinePoolRow]) -> str:
    if not rows:
        return LINE_STATUS_PENDING
    ranks = [_line_pool_status_rank(row.status) for row in rows]
    highest = max(ranks)
    if highest <= 0:
        return LINE_STATUS_PENDING
    if highest == 1:
        return LINE_STATUS_QUEUED if all(rank >= 1 for rank in ranks) else LINE_STATUS_PARTIAL_QUEUED
    return LINE_STATUS_GENERATED if all(rank >= 2 for rank in ranks) else LINE_STATUS_PARTIAL_GENERATED


def _timestamp_sort_value(value: str) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _line_pool_status_matches(row_status: str, filter_status: str) -> bool:
    aliases = {
        "pending": LINE_STATUS_PENDING,
        "待生成": LINE_STATUS_PENDING,
        "待生成合同附页": LINE_STATUS_PENDING,
        "generated": LINE_STATUS_GENERATED,
        "已生成": LINE_STATUS_GENERATED,
        "已生成合同附页": LINE_STATUS_GENERATED,
        "invalid": LINE_STATUS_PENDING,
        "失效": LINE_STATUS_PENDING,
        "附页失效": LINE_STATUS_PENDING,
        "queued": LINE_STATUS_QUEUED,
        "已排入附页目录": LINE_STATUS_QUEUED,
        "部分排入附页目录": LINE_STATUS_PARTIAL_QUEUED,
        "部分生成合同附页": LINE_STATUS_PARTIAL_GENERATED,
    }
    if filter_status in {"all", "全部"}:
        return True
    if filter_status in {"default", "actionable", "待处理", ""}:
        return row_status == LINE_STATUS_PENDING
    return row_status == aliases.get(filter_status, filter_status)


def _line_pool_status_rank(status: str) -> int:
    if status == LINE_STATUS_PENDING:
        return 0
    if status in {LINE_STATUS_QUEUED, LINE_STATUS_PARTIAL_QUEUED}:
        return 1
    if status == LINE_STATUS_INVALID:
        return 0
    return 2


def _contract_attachment_state_by_line_id(session: Session) -> dict[str, dict[str, object]]:
    files = session.scalars(
        select(ContractAttachmentFileRecord).order_by(
            ContractAttachmentFileRecord.created_at.desc(),
            ContractAttachmentFileRecord.file_name,
        )
    ).all()
    batch_ids = {file_record.batch_id for file_record in files}
    batches = {
        batch.id: batch
        for batch in session.scalars(select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.id.in_(batch_ids))).all()
    } if batch_ids else {}
    linked_line_ids_by_file_id: dict[str, list[str]] = defaultdict(list)
    if files:
        for link in session.scalars(
            select(ContractAttachmentFileLineRecord).where(
                ContractAttachmentFileLineRecord.file_id.in_([file_record.id for file_record in files])
            )
        ).all():
            linked_line_ids_by_file_id[link.file_id].append(link.purchase_order_line_id)
    active: dict[str, dict[str, object]] = {}
    for file_record in files:
        batch = batches.get(file_record.batch_id)
        line_ids = _unique_texts(
            [
                *_contract_attachment_file_line_ids(file_record),
                *linked_line_ids_by_file_id.get(file_record.id, []),
            ]
        )
        if not line_ids:
            continue
        file_status = _contract_attachment_file_status(file_record, batch)
        if file_status == ATTACHMENT_STATUS_INVALID:
            continue
        state = {
            "file_id": file_record.id,
            "file_name": file_record.file_name,
            "batch_id": file_record.batch_id,
            "batch_name": batch.batch_name if batch is not None else "",
            "status": LINE_STATUS_GENERATED,
        }
        for line_id in line_ids:
            active.setdefault(line_id, state)
    queued: dict[str, dict[str, object]] = {}
    drafts = session.scalars(
        select(ContractAttachmentDraftRecord)
        .options(load_only(ContractAttachmentDraftRecord.id, ContractAttachmentDraftRecord.line_ids))
        .where(ContractAttachmentDraftRecord.status == "editing")
        .order_by(
            ContractAttachmentDraftRecord.updated_at.desc(),
            ContractAttachmentDraftRecord.id,
        )
    ).all()
    for draft in drafts:
        state = {
            "draft_id": draft.id,
            "status": LINE_STATUS_QUEUED,
        }
        for line_id in _unique_texts(draft.line_ids or []):
            queued.setdefault(line_id, state)
    return {**queued, **active}


def _contract_attachment_file_status(
    file_record: ContractAttachmentFileRecord,
    batch: ContractAttachmentBatchRecord | None,
) -> str:
    snapshot = file_record.snapshot or {}
    raw_status = str(snapshot.get("attachment_status") or snapshot.get("status") or "").strip().lower()
    batch_status = str(batch.status if batch is not None else "").strip().lower()
    if raw_status in {ATTACHMENT_STATUS_INVALID, "附页失效", "invalidated", "obsolete"}:
        return ATTACHMENT_STATUS_INVALID
    if batch_status in {ATTACHMENT_STATUS_INVALID, "附页失效", "invalidated", "obsolete"}:
        return ATTACHMENT_STATUS_INVALID
    return ATTACHMENT_STATUS_ACTIVE


def _contract_attachment_file_line_ids(file_record: ContractAttachmentFileRecord) -> list[str]:
    return _contract_attachment_snapshot_line_ids(file_record.snapshot or {})


def _contract_attachment_snapshot_line_ids(snapshot: dict[str, Any]) -> list[str]:
    explicit = snapshot.get("line_ids")
    if isinstance(explicit, list):
        return _unique_texts(explicit)
    draft = snapshot.get("draft")
    if isinstance(draft, dict):
        return _contract_attachment_draft_line_ids(draft)
    return []


def _contract_attachment_draft_line_ids(draft: dict[str, object]) -> list[str]:
    line_ids: list[str] = []
    groups = draft.get("groups")
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            lines = group.get("lines")
            if not isinstance(lines, list):
                continue
            for line in lines:
                if isinstance(line, dict):
                    line_ids.append(str(line.get("line_id") or "").strip())
    return _unique_texts(line_ids)


def _purchase_order_business_order_no(order: PurchaseOrderRecord | None) -> str:
    if order is None:
        return ""
    snapshot = order.snapshot or {}
    ledger_defaults = snapshot.get("ledger_defaults") if isinstance(snapshot.get("ledger_defaults"), dict) else {}
    return _filter_temporary_purchase_order_no(
        _snapshot_first_text(snapshot, "order_no", "orderNo")
        or _snapshot_first_text(ledger_defaults, "order_no", "orderNo")
        or order.purchase_order_no
    )


def _filter_temporary_purchase_order_no(value: object) -> str:
    text = _clean_text(value)
    if text.lower().startswith("po-draft-"):
        return ""
    return text


def _customer_key_for_line_order(line: PurchaseOrderLineRecord, order: PurchaseOrderRecord | None) -> str:
    line_key = _line_snapshot_text(
        line,
        "customer_merge_key",
        "customer_id",
        "customer_name",
        "order_no",
        default="",
    )
    if line_key:
        return line_key
    if order is None:
        return ""
    snapshot = order.snapshot or {}
    ledger_defaults = snapshot.get("ledger_defaults") if isinstance(snapshot.get("ledger_defaults"), dict) else {}
    return (
        _snapshot_first_text(snapshot, "customer_merge_key", "customer_id", "customer_name", "order_no")
        or _snapshot_first_text(ledger_defaults, "customer_merge_key", "customer_id", "customer_name", "order_no")
        or order.customer_id
    )


def _line_or_order_mark_text(line: PurchaseOrderLineRecord, order: PurchaseOrderRecord | None) -> str:
    if line_mark := _line_snapshot_text(line, "mark", "shipping_mark", "markText", default=""):
        return line_mark
    if order is None:
        return ""
    snapshot = order.snapshot or {}
    ledger_defaults = snapshot.get("ledger_defaults") if isinstance(snapshot.get("ledger_defaults"), dict) else {}
    return _snapshot_first_text(snapshot, "mark", "mark_text", "markText") or _snapshot_first_text(
        ledger_defaults,
        "mark",
        "mark_text",
        "markText",
    )


def _line_or_order_mark_image_path(line: PurchaseOrderLineRecord, order: PurchaseOrderRecord | None) -> str:
    if line_path := _line_snapshot_text(
        line,
        "mark_image_path",
        "markImagePath",
        "mark_image_url",
        "markImageUrl",
        default="",
    ):
        return line_path
    if order is None:
        return ""
    snapshot = order.snapshot or {}
    ledger_defaults = snapshot.get("ledger_defaults") if isinstance(snapshot.get("ledger_defaults"), dict) else {}
    return (
        _snapshot_first_text(snapshot, "mark_image_path", "mark_image_url", "markImagePath", "markImageUrl")
        or _snapshot_first_text(ledger_defaults, "mark_image_path", "mark_image_url", "markImagePath", "markImageUrl")
    )


def _purchase_total_for_order(session: Session, order: PurchaseOrderRecord) -> Decimal:
    lines = session.scalars(select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.purchase_order_id == order.id)).all()
    if not lines:
        return order.total_amount
    total = Decimal("0")
    for line in lines:
        purchase_price = _snapshot_decimal(
            line.snapshot or {},
            "purchaseUnitPrice",
            "purchase_unit_price",
            "default_purchase_unit_price",
            "purchasePrice",
            "purchase_price",
        )
        total += line.quantity * (purchase_price if purchase_price is not None else line.unit_price)
    return total


def _ensure_purchase_order_customer(session: Session, source_pi: object) -> None:
    customer_id = getattr(source_pi, "customer_id", "").strip()
    if not customer_id:
        raise PurchaseOrderValidationError("客户 ID 不能为空")
    if not hasattr(session, "get"):
        return
    if session.get(Customer, customer_id) is not None:
        return
    customer_name = (
        getattr(source_pi, "customer_name", None)
        or getattr(source_pi, "customer_merge_key", None)
        or getattr(source_pi, "order_no", None)
        or customer_id
    )
    session.add(
        Customer(
            id=customer_id,
            muledger_customer_id=_local_customer_source_id(customer_id),
            customer_code=getattr(source_pi, "order_no", None),
            short_name=getattr(source_pi, "customer_merge_key", None),
            legal_name=str(customer_name).strip() or customer_id,
            default_language="zh",
            email=None,
            phone=getattr(source_pi, "customer_phone", None),
            billing_address=getattr(source_pi, "customer_address", None),
            shipping_address=getattr(source_pi, "customer_address", None),
            tax_id=None,
            source_updated_at=getattr(source_pi, "pi_id", None),
            source_payload={
                "source": "purchase_order_manual_or_ledger",
                "order_no": getattr(source_pi, "order_no", None),
                "customer_name": getattr(source_pi, "customer_name", None),
                "customer_merge_key": getattr(source_pi, "customer_merge_key", None),
                "mark": getattr(source_pi, "mark", None),
            },
            is_active=True,
        )
    )


def _local_customer_source_id(customer_id: str) -> str:
    digest = hashlib.sha1(customer_id.encode("utf-8")).hexdigest()[:10]
    prefix = customer_id.strip()[:47].rstrip(":")
    return f"local:{prefix}:{digest}"[:64]


def _snapshot_first_text(snapshot: dict[str, object], *keys: str) -> str:
    for key in keys:
        value = snapshot.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _snapshot_decimal(snapshot: dict[str, object], *keys: str) -> Decimal | None:
    text = _snapshot_first_text(snapshot, *keys)
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _ensure_deleted_product_lines_can_generate_attachment(
    session: Session,
    lines: list[PurchaseOrderLineRecord],
) -> None:
    deleted_line_ids = [line.id for line in lines if _purchase_line_source_product_deleted(line)]
    if not deleted_line_ids:
        return
    attachment_states = _contract_attachment_state_by_line_id(session)
    if any(attachment_states.get(line_id, {}).get("status") != LINE_STATUS_GENERATED for line_id in deleted_line_ids):
        raise PurchaseOrderValidationError(PURCHASE_DELETED_PRODUCT_MESSAGE)


def preview_contract_attachment_from_purchase_lines(
    payload: ContractAttachmentFromPurchaseLinesPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
) -> ContractAttachmentFromPurchaseOrderOutput:
    drafts = preview_attachment_selection(
        payload, session_factory=session_factory, mark_image_service=mark_image_service,
        configured_default_customer_address=configured_default_customer_address,
    )
    if len(drafts) != 1:
        raise PurchaseOrderValidationError("采购明细属于不同客户，请使用分客户附页预览")
    return drafts[0]


def preview_attachment_selection(
    payload: ContractAttachmentFromPurchaseLinesPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
) -> list[ContractAttachmentFromPurchaseOrderOutput]:
    requested_line_ids = _unique_texts(payload.line_ids)
    if not requested_line_ids:
        raise PurchaseOrderValidationError("请选择至少一条采购明细行")
    with session_factory() as session:
        rows = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(requested_line_ids))
        ).all()
        lines_by_id = {line.id: line for line in rows}
        missing = [line_id for line_id in requested_line_ids if line_id not in lines_by_id]
        if missing:
            raise PurchaseOrderNotFoundError(f"采购明细行不存在：{', '.join(missing)}")
        line_records = [lines_by_id[line_id] for line_id in requested_line_ids]
        order_ids = sorted({line.purchase_order_id for line in line_records})
        orders_by_id = {
            order.id: order
            for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
        }
        missing_orders = [order_id for order_id in order_ids if order_id not in orders_by_id]
        if missing_orders:
            raise PurchaseOrderNotFoundError(f"采购订单不存在：{', '.join(missing_orders)}")
        for order in orders_by_id.values():
            if order.source_pi_id and session.get(BusinessPiRecord, order.source_pi_id) is None:
                raise PurchaseOrderValidationError(
                    f"来源 PI {order.source_pi_id} 不存在，这条采购订单无效；请回报价与 PI 重新生成。"
                )
        _ensure_deleted_product_lines_can_generate_attachment(session, line_records)
        product_ids = sorted({line.product_id for line in line_records if line.product_id})
        product_overrides = _product_overrides_by_product_id(session, product_ids=product_ids)
        products = _products_by_product_id(session, product_ids=product_ids)
        product_attachment_defaults = _attachment_defaults_by_line_id(
            session,
            lines=line_records,
            orders_by_id=orders_by_id,
        )
        attachment_defaults = _shared_attachment_defaults_by_line_id(
            session,
            lines=line_records,
            orders_by_id=orders_by_id,
            product_overrides=product_overrides,
        )
        contract_templates = _contract_attachment_templates_by_line_id(
            session,
            lines=line_records,
            orders_by_id=orders_by_id,
            product_overrides=product_overrides,
        )
        # Partition before constructing any common header, fallback mark or group.
        keys = attachment_customer_keys(session, order_ids) if len(order_ids) > 1 else {}
        partitions = defaultdict(list)
        for line in line_records:
            partitions[keys.get(line.purchase_order_id, ("order", line.purchase_order_id))].append(line)
        headers = [_contract_attachment_category_header_toggle_for_lines(
            session, lines=lines, product_overrides=product_overrides,
        ) for lines in partitions.values()]
    color_unit_replacements = _contract_attachment_color_unit_replacements(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    )
    drafts = []
    for index, (lines, header) in enumerate(zip(partitions.values(), headers, strict=True), start=1):
        orders = {line.purchase_order_id: orders_by_id[line.purchase_order_id] for line in lines}
        drafts.append(_contract_attachment_output_from_line_records(
            line_records=lines, orders_by_id=orders,
            document_number=(payload.document_number if len(partitions) == 1 else f"{payload.document_number}-{index}"),
            special_terms=payload.special_terms, attachment_defaults=attachment_defaults,
            product_attachment_defaults=product_attachment_defaults, contract_templates=contract_templates,
            product_overrides=product_overrides, products=products, mark_image_service=mark_image_service,
            show_purchase_contract_no_in_header=header, color_unit_replacements=color_unit_replacements,
        ))
    return drafts


def preview_contract_attachment_from_purchase_order(
    payload: ContractAttachmentFromPurchaseOrderPreviewRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
) -> ContractAttachmentFromPurchaseOrderOutput:
    with session_factory() as session:
        order = session.get(PurchaseOrderRecord, payload.purchase_order_id)
        if order is None:
            raise PurchaseOrderNotFoundError(f"Purchase order {payload.purchase_order_id} was not found")
        if order.source_pi_id and session.get(BusinessPiRecord, order.source_pi_id) is None:
            raise PurchaseOrderValidationError(
                f"来源 PI {order.source_pi_id} 不存在，这条采购订单无效；请回报价与 PI 重新生成。"
            )
        line_records = session.scalars(
            select(PurchaseOrderLineRecord).where(
                PurchaseOrderLineRecord.purchase_order_id == payload.purchase_order_id
            )
        ).all()
        _ensure_deleted_product_lines_can_generate_attachment(session, line_records)
        customer_key = _purchase_order_snapshot_value(
            order,
            "customer_merge_key",
            default="",
        ) or order.customer_id
        product_ids = sorted({line.product_id for line in line_records if line.product_id})
        product_overrides = _product_overrides_by_product_id(session, product_ids=product_ids)
        attachment_defaults = _shared_attachment_defaults_by_product_id(
            session,
            lines=line_records,
            customer_key=customer_key,
            product_overrides=product_overrides,
        )
        product_attachment_defaults = _attachment_defaults_by_product_id(
            session,
            product_ids=product_ids,
            customer_key=customer_key,
        )
        products = _products_by_product_id(session, product_ids=product_ids)
        contract_templates = _contract_attachment_templates_by_product_id(
            session,
            lines=line_records,
            customer_key=customer_key,
            product_overrides=product_overrides,
        )
        show_purchase_contract_no_in_header = _contract_attachment_category_header_toggle_for_lines(
            session,
            lines=line_records,
            product_overrides=product_overrides,
        )
    color_unit_replacements = _contract_attachment_color_unit_replacements(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    )
    items: list[ContractAttachmentFromPurchaseOrderItem] = []
    group_buckets: list[dict[str, object]] = []
    goods_names: list[str] = []
    line_marks = [
        _line_snapshot_text(line, "mark", "shipping_mark", default="")
        for line in line_records
    ]
    line_mark_images = [
        _line_snapshot_text(line, "mark_image_path", "markImagePath", "mark_image_url", "markImageUrl", default="")
        for line in line_records
    ]
    mark_text = _purchase_order_snapshot_value(order, "mark", default="") or next(
        (value for value in line_marks if value),
        "",
    )
    mark_image_path = _purchase_order_snapshot_value(order, "mark_image_path", "mark_image_url", default="") or next(
        (value for value in line_mark_images if value),
        "",
    )
    if not mark_image_path and mark_text:
        mark_image_path = _generated_mark_image_path(mark_text, mark_image_service=mark_image_service)
    business_order_no = _purchase_order_business_order_no(order)
    orders_by_id = {order.id: order}
    purchase_contract_no_by_order_no = _purchase_contract_no_by_order_no_from_lines(line_records, orders_by_id)
    for line in line_records:
        item = ContractAttachmentFromPurchaseOrderItem(
            line_id=line.id,
            purchase_order_id=line.purchase_order_id,
            purchase_order_no=order.purchase_order_no,
            order_no=business_order_no,
            product_id=line.product_id,
            item_no=line.item_no,
            product_name=line.product_name,
            quantity=_quantity(line.quantity),
            unit=line.unit,
            unit_price=_quantity(line.unit_price),
            currency=line.currency,
            amount=str(_money(line.amount)),
            packing=line.packing,
            source_pi_sequence=_purchase_line_source_pi_sequence(line),
            readded_at=_purchase_line_readded_at(line),
        )
        items.append(item)
        product_override = product_overrides.get(line.product_id)
        product_name = _line_chinese_product_name(line, product_override, products.get(line.product_id))
        if product_name and product_name not in goods_names:
            goods_names.append(product_name)
        product_category = _line_contract_attachment_category(line, product_override)
        factory = _purchase_order_line_factory(line, product_override=product_override, default=payload.supplier_name)
        group_signature = _contract_attachment_product_group_signature(
            line,
            _attachment_default_for_line(attachment_defaults, line),
            _contract_template_for_line(contract_templates, line),
            fallback_mark_text=mark_text,
            fallback_mark_image_path=mark_image_path,
        )
        bucket = _find_compatible_contract_attachment_bucket(
            group_buckets,
            factory=factory,
            product_category=product_category,
            group_signature=group_signature,
        )
        if bucket is None:
            bucket = {
                "factory": factory,
                "product_category": product_category,
                "group_signature": group_signature,
                "lines": [],
            }
            group_buckets.append(bucket)
        else:
            bucket["group_signature"] = _merge_contract_attachment_group_signature(
                bucket["group_signature"],
                group_signature,
            )
        bucket["lines"].append(line)

    groups = [
        _contract_attachment_group(
            group_index=index,
            factory=str(bucket["factory"]),
            product_name=_group_chinese_product_name(bucket["lines"], product_overrides, products),
            lines=bucket["lines"],
            special_terms=payload.special_terms,
            defaults=attachment_defaults,
            product_defaults=product_attachment_defaults,
            contract_templates=contract_templates,
            product_overrides=product_overrides,
            products=products,
            orders_by_id=orders_by_id,
            fallback_mark_text=mark_text,
            fallback_mark_image_path=mark_image_path,
            color_unit_replacements=color_unit_replacements,
        )
        for index, bucket in enumerate(group_buckets, start=1)
    ]
    document_other_requirements = _contract_attachment_document_other_requirements(
        special_terms=payload.special_terms,
        groups=groups,
    )
    title = f"{business_order_no} 合同附页"
    delivery = ContractAttachmentDeliverySection(
        delivery_date="",
        delivery_place=DEFAULT_DELIVERY_PLACE,
    )
    mark_section = ContractAttachmentMarkSection(
        mark_text=mark_text,
        mark_image_path=mark_image_path,
        cache_key=_mark_cache_key(mark_text),
    )
    supplier_name = next(
        (group.factory for group in groups if group.factory.strip()),
        payload.supplier_name,
    )
    return ContractAttachmentFromPurchaseOrderOutput(
        purchase_order_id=order.id,
        purchase_order_no=order.purchase_order_no,
        document_number=payload.document_number,
        document_kind="contract_attachment",
        supplier_name=supplier_name,
        customer_id=order.customer_id,
        customer_name=order.customer_name,
        currency=order.currency,
        trade_terms=order.trade_terms,
        payment_terms=order.payment_terms,
        delivery_date=order.delivery_date,
        special_terms=payload.special_terms,
        items=items,
        title=title,
        delivery=delivery,
        goods_name=" / ".join(goods_names),
        color_quantity_note=CONTRACT_ATTACHMENT_COLOR_NOTE,
        groups=groups,
        mark_section=mark_section,
        manual_review_required=False,
        manual_review_reason="日常合同附页按已维护模板和产品默认话语生成；页面保留可编辑草稿，模板/固定话语/版式变更时再进入人工架构复核。",
        show_purchase_contract_no_in_header=show_purchase_contract_no_in_header,
        document_other_requirements=document_other_requirements,
        snapshot={
            "purchase_order": order.snapshot,
            "purchase_order_no": order.purchase_order_no,
            "order_no": business_order_no,
            "purchase_contract_no_by_order_no": purchase_contract_no_by_order_no,
            "show_purchase_contract_no_in_header": show_purchase_contract_no_in_header,
            "goods_name": " / ".join(goods_names),
            "document_number": payload.document_number,
            "supplier_name": supplier_name,
            "special_terms": payload.special_terms,
            "items": [item.model_dump(mode="json") for item in items],
            "groups": [group.model_dump(mode="json") for group in groups],
            "mark_section": mark_section.model_dump(mode="json"),
            "document_other_requirements": [
                requirement.model_dump(mode="json")
                for requirement in document_other_requirements
            ],
        },
    )


def _contract_attachment_output_from_line_records(
    *,
    line_records: list[PurchaseOrderLineRecord],
    orders_by_id: dict[str, PurchaseOrderRecord],
    document_number: str,
    special_terms: list[str],
    attachment_defaults: dict[str, EffectiveAttachmentDefaults],
    product_attachment_defaults: dict[str, ProductAttachmentDefault],
    contract_templates: dict[str, ContractAttachmentTemplate],
    product_overrides: dict[str, ProductOverride],
    products: dict[str, Product],
    mark_image_service: MarkImageService | None,
    show_purchase_contract_no_in_header: bool = False,
    color_unit_replacements: dict[str, str] | None = None,
) -> ContractAttachmentFromPurchaseOrderOutput:
    if not line_records:
        raise PurchaseOrderValidationError("合同附页至少需要一条采购明细行")
    first_line = line_records[0]
    first_order = orders_by_id[first_line.purchase_order_id]
    items: list[ContractAttachmentFromPurchaseOrderItem] = []
    group_buckets: list[dict[str, object]] = []
    goods_names: list[str] = []
    order_nos = _unique_texts(
        _purchase_order_business_order_no(orders_by_id.get(line.purchase_order_id))
        for line in line_records
    )
    line_marks = _unique_texts(
        _line_or_order_mark_text(line, orders_by_id.get(line.purchase_order_id))
        for line in line_records
    )
    line_mark_images = _unique_texts(
        _line_or_order_mark_image_path(line, orders_by_id.get(line.purchase_order_id))
        for line in line_records
    )
    mark_text = "\n\n".join(line_marks)
    mark_image_path = line_mark_images[0] if line_mark_images else ""
    if not mark_image_path and mark_text and "\n" not in mark_text:
        mark_image_path = _generated_mark_image_path(mark_text, mark_image_service=mark_image_service)

    for line in line_records:
        order = orders_by_id[line.purchase_order_id]
        business_order_no = _purchase_order_business_order_no(order)
        item = ContractAttachmentFromPurchaseOrderItem(
            line_id=line.id,
            purchase_order_id=line.purchase_order_id,
            purchase_order_no=order.purchase_order_no,
            order_no=business_order_no,
            product_id=line.product_id,
            item_no=line.item_no,
            product_name=line.product_name,
            quantity=_quantity(line.quantity),
            unit=line.unit,
            unit_price=_quantity(line.unit_price),
            currency=line.currency,
            amount=str(_money(line.amount)),
            packing=line.packing,
            source_pi_sequence=_purchase_line_source_pi_sequence(line),
            readded_at=_purchase_line_readded_at(line),
        )
        items.append(item)
        product_override = product_overrides.get(line.product_id)
        product_name = _line_chinese_product_name(line, product_override, products.get(line.product_id))
        if product_name and product_name not in goods_names:
            goods_names.append(product_name)
        product_category = _line_contract_attachment_category(line, product_override)
        factory = _purchase_order_line_factory(line, product_override=product_override)
        group_signature = _contract_attachment_product_group_signature(
            line,
            _attachment_default_for_line(attachment_defaults, line),
            _contract_template_for_line(contract_templates, line),
            fallback_mark_text=_line_or_order_mark_text(line, order) or mark_text,
            fallback_mark_image_path=_line_or_order_mark_image_path(line, order) or mark_image_path,
        )
        bucket = _find_compatible_contract_attachment_bucket(
            group_buckets,
            factory=factory,
            product_category=product_category,
            group_signature=group_signature,
        )
        if bucket is None:
            bucket = {
                "factory": factory,
                "product_category": product_category,
                "group_signature": group_signature,
                "lines": [],
            }
            group_buckets.append(bucket)
        else:
            bucket["group_signature"] = _merge_contract_attachment_group_signature(
                bucket["group_signature"],
                group_signature,
            )
        bucket["lines"].append(line)

    groups = [
        _contract_attachment_group(
            group_index=index,
            factory=str(bucket["factory"]),
            product_name=_group_chinese_product_name(bucket["lines"], product_overrides, products),
            lines=bucket["lines"],
            special_terms=special_terms,
            defaults=attachment_defaults,
            product_defaults=product_attachment_defaults,
            contract_templates=contract_templates,
            product_overrides=product_overrides,
            products=products,
            orders_by_id=orders_by_id,
            fallback_mark_text=mark_text,
            fallback_mark_image_path=mark_image_path,
            color_unit_replacements=color_unit_replacements,
        )
        for index, bucket in enumerate(group_buckets, start=1)
    ]
    document_other_requirements = _contract_attachment_document_other_requirements(
        special_terms=special_terms,
        groups=groups,
    )
    joined_order_no = "/".join(order_nos) or first_order.purchase_order_no
    supplier_name = next(
        (group.factory for group in groups if group.factory.strip()),
        "",
    )
    title = f"{joined_order_no} 合同附页"
    delivery = ContractAttachmentDeliverySection(
        delivery_date="",
        delivery_place=DEFAULT_DELIVERY_PLACE,
    )
    mark_section = ContractAttachmentMarkSection(
        mark_text=mark_text,
        mark_image_path=mark_image_path,
        cache_key=_mark_cache_key(mark_text),
    )
    purchase_contract_no_by_order_no = _purchase_contract_no_by_order_no_from_lines(line_records, orders_by_id)
    return ContractAttachmentFromPurchaseOrderOutput(
        purchase_order_id=first_order.id,
        purchase_order_no="/".join(_unique_texts(order.purchase_order_no for order in orders_by_id.values())),
        document_number=document_number,
        document_kind="contract_attachment",
        supplier_name=supplier_name,
        customer_id=first_order.customer_id,
        customer_name=first_order.customer_name,
        currency=first_order.currency,
        trade_terms=first_order.trade_terms,
        payment_terms=first_order.payment_terms,
        delivery_date=first_order.delivery_date,
        special_terms=special_terms,
        items=items,
        title=title,
        delivery=delivery,
        goods_name=" / ".join(goods_names),
        color_quantity_note=CONTRACT_ATTACHMENT_COLOR_NOTE,
        groups=groups,
        mark_section=mark_section,
        manual_review_required=False,
        manual_review_reason="日常合同附页按已维护模板和产品默认话语生成；页面保留可编辑草稿，模板/固定话语/版式变更时再进入人工架构复核。",
        show_purchase_contract_no_in_header=show_purchase_contract_no_in_header,
        document_other_requirements=document_other_requirements,
        snapshot={
            "purchase_order": first_order.snapshot,
            "purchase_order_no": first_order.purchase_order_no,
            "purchase_order_ids": _unique_texts(line.purchase_order_id for line in line_records),
            "line_ids": _unique_texts(line.id for line in line_records),
            "order_no": joined_order_no,
            "order_nos": order_nos,
            "purchase_contract_no_by_order_no": purchase_contract_no_by_order_no,
            "show_purchase_contract_no_in_header": show_purchase_contract_no_in_header,
            "goods_name": " / ".join(goods_names),
            "document_number": document_number,
            "supplier_name": supplier_name,
            "special_terms": special_terms,
            "items": [item.model_dump(mode="json") for item in items],
            "groups": [group.model_dump(mode="json") for group in groups],
            "mark_section": mark_section.model_dump(mode="json"),
            "document_other_requirements": [
                requirement.model_dump(mode="json")
                for requirement in document_other_requirements
            ],
        },
    )


def _contract_attachment_order_nos_from_groups(groups) -> list[str]:
    order_nos: list[str] = []
    for group in groups:
        for line in _contract_attachment_group_lines(group):
            text = _contract_attachment_value(line, "order_no").strip()
            if text and text not in order_nos:
                order_nos.append(text)
    return order_nos


def _purchase_contract_no_by_order_no_from_lines(
    line_records: list[PurchaseOrderLineRecord],
    orders_by_id: dict[str, PurchaseOrderRecord],
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for line in line_records:
        order = orders_by_id.get(line.purchase_order_id)
        order_no = _purchase_order_business_order_no(order)
        if not order_no:
            continue
        purchase_contract_no = _line_snapshot_text(
            line,
            "purchase_contract_no",
            "purchaseContractNo",
            default="",
        )
        if not purchase_contract_no and order is not None:
            purchase_contract_no = _purchase_order_snapshot_value(
                order,
                "purchase_contract_no",
                "purchaseContractNo",
                default="",
            )
        if purchase_contract_no:
            mapping.setdefault(order_no, purchase_contract_no)
    return mapping


def _purchase_contract_no_by_order_no_from_draft(
    draft: ContractAttachmentFromPurchaseOrderOutput,
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    snapshot_mapping = (
        draft.snapshot.get("purchase_contract_no_by_order_no")
        if isinstance(draft.snapshot, dict)
        else None
    )
    if isinstance(snapshot_mapping, dict):
        for order_no, value in snapshot_mapping.items():
            clean_order_no = _clean_text(order_no)
            clean_value = _clean_text(value)
            if clean_order_no and clean_value:
                mapping[clean_order_no] = clean_value
    snapshot_items = draft.snapshot.get("items") if isinstance(draft.snapshot, dict) else None
    if isinstance(snapshot_items, list):
        for item in snapshot_items:
            if not isinstance(item, dict):
                continue
            order_no = _clean_text(item.get("order_no"))
            purchase_contract_no = _clean_text(item.get("purchase_contract_no"))
            if order_no and purchase_contract_no:
                mapping.setdefault(order_no, purchase_contract_no)
    return mapping


def _purchase_contract_no_by_order_no_from_draft_lines(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
) -> dict[str, str]:
    line_ids = _contract_attachment_draft_line_ids(draft.model_dump(mode="json"))
    if not line_ids:
        return {}

    mapping: dict[str, str] = {}
    with session_factory() as session:
        context = _contract_attachment_line_source_context(session, line_ids)
        line_records = [
            context.lines_by_id[line_id]
            for line_id in line_ids
            if line_id in context.lines_by_id
        ]
        mapping.update(_purchase_contract_no_by_order_no_from_lines(line_records, context.orders_by_id))
        for line in line_records:
            order = context.orders_by_id.get(line.purchase_order_id)
            order_no = _purchase_order_business_order_no(order) or _line_snapshot_text(
                line,
                "order_no",
                "orderNo",
                default="",
            )
            if not order_no or order_no in mapping:
                continue
            source_pi = context.source_pis_by_id.get(order.source_pi_id) if order is not None else None
            purchase_contract_no = _source_pi_purchase_contract_no(source_pi)
            if purchase_contract_no:
                mapping.setdefault(order_no, purchase_contract_no)
    return mapping


def _purchase_contract_no_by_order_no_for_draft(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
) -> dict[str, str]:
    mapping = _purchase_contract_no_by_order_no_from_draft(draft)
    source_mapping = _purchase_contract_no_by_order_no_from_draft_lines(
        draft,
        session_factory=session_factory,
    )
    for order_no, purchase_contract_no in source_mapping.items():
        mapping.setdefault(order_no, purchase_contract_no)
    return mapping


def _draft_with_purchase_contract_no_mapping(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentFromPurchaseOrderOutput:
    mapping = _purchase_contract_no_by_order_no_for_draft(
        draft,
        session_factory=session_factory,
    )
    if not mapping:
        return draft
    snapshot = dict(draft.snapshot or {})
    if snapshot.get("purchase_contract_no_by_order_no") == mapping:
        return draft
    snapshot["purchase_contract_no_by_order_no"] = mapping
    return draft.model_copy(update={"snapshot": snapshot})


def _contract_attachment_header_order_numbers(
    *,
    groups: list[ContractAttachmentProductGroup],
    show_purchase_contract_no: bool,
    purchase_contract_no_by_order_no: dict[str, str],
) -> str:
    order_nos = _contract_attachment_order_nos_from_groups(groups)
    if not show_purchase_contract_no:
        return "/".join(order_nos)
    formatted: list[str] = []
    for order_no in order_nos:
        purchase_contract_no = _clean_text(purchase_contract_no_by_order_no.get(order_no))
        formatted.append(f"{order_no}({purchase_contract_no})" if purchase_contract_no else order_no)
    return "/".join(formatted)


def _contract_attachment_title_from_groups(groups) -> str:
    order_nos = _contract_attachment_order_nos_from_groups(groups)
    return f"{'/'.join(order_nos)} 合同附页" if order_nos else "合同附页"


def _contract_attachment_header_footer_config(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
    configured_default_customer_address: str,
) -> AttachmentHeaderFooterConfig:
    settings = get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    )
    purchase_contract_no_by_order_no = _purchase_contract_no_by_order_no_for_draft(
        draft,
        session_factory=session_factory,
    )
    order_numbers = _contract_attachment_header_order_numbers(
        groups=draft.groups,
        show_purchase_contract_no=draft.show_purchase_contract_no_in_header,
        purchase_contract_no_by_order_no=purchase_contract_no_by_order_no,
    )
    header_text = settings.attachment_header_template.replace("{订单号}", order_numbers).strip()
    return AttachmentHeaderFooterConfig(
        header_text=header_text or settings.attachment_header_template,
        header_font=settings.attachment_header_font,
        header_size_pt=settings.attachment_header_size_pt,
        header_bold=settings.attachment_header_bold,
        footer_text=settings.attachment_footer_text,
        footer_font=settings.attachment_footer_font,
        footer_size_pt=settings.attachment_footer_size_pt,
        footer_bold=settings.attachment_footer_bold,
        footer_show_page_number=settings.attachment_footer_show_page_number,
    )


def _contract_attachment_color_unit_replacements(
    *,
    session_factory: sessionmaker[Session],
    configured_default_customer_address: str,
):
    with session_factory() as db:
        if db.info.get("staff"):
            from .personal_colors import personal_rules
            return personal_rules(db)
    return get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    ).attachment_color_unit_replacements


def _contract_attachment_document_image_profile_from_snapshot(
    snapshot: dict[str, Any],
) -> DocumentImageProfile | None:
    raw = snapshot.get("document_image_profile")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise PurchaseOrderValidationError("合同附页文件中的图片清晰度快照无效，请重新生成文件。")
    try:
        module = raw["module"]
        percentage = raw["percentage"]
        target_dpi = raw["target_dpi"]
        jpeg_quality = raw["jpeg_quality"]
        pipeline_version = raw["pipeline_version"]
    except KeyError as exc:
        raise PurchaseOrderValidationError("合同附页文件中的图片清晰度快照不完整，请重新生成文件。") from exc
    if (
        module != "contract_attachment"
        or isinstance(percentage, bool)
        or not isinstance(percentage, int)
        or not 0 <= percentage <= 100
        or isinstance(target_dpi, bool)
        or not isinstance(target_dpi, int)
        or target_dpi <= 0
        or isinstance(jpeg_quality, bool)
        or not isinstance(jpeg_quality, int)
        or not 1 <= jpeg_quality <= 100
        or not isinstance(pipeline_version, str)
        or not pipeline_version.strip()
    ):
        raise PurchaseOrderValidationError("合同附页文件中的图片清晰度快照无效，请重新生成文件。")
    return DocumentImageProfile(
        module="contract_attachment",
        percentage=percentage,
        target_dpi=target_dpi,
        jpeg_quality=jpeg_quality,
        pipeline_version=pipeline_version,
    )


def _contract_attachment_value(item, key: str) -> str:
    if isinstance(item, dict):
        value = item.get(key)
    else:
        value = getattr(item, key, None)
    return str(value).strip() if value is not None else ""


def _contract_attachment_group_lines(group) -> list:
    if isinstance(group, dict):
        lines = group.get("lines") or []
    else:
        lines = getattr(group, "lines", []) or []
    return list(lines)


def _contract_attachment_filename_context(draft) -> dict[str, object]:
    groups = list((draft.get("groups") if isinstance(draft, dict) else getattr(draft, "groups", [])) or [])
    order_nos = _contract_attachment_order_nos_from_groups(groups)
    fallback_order_no = ""
    snapshot = draft.get("snapshot") if isinstance(draft, dict) else getattr(draft, "snapshot", {}) or {}
    if isinstance(snapshot, dict):
        fallback_order_no = str(snapshot.get("order_no") or "").strip()
    if not order_nos and fallback_order_no:
        order_nos = _unique_texts([fallback_order_no])
    factories = _unique_texts(_contract_attachment_value(group, "factory") for group in groups)
    supplier_name = _contract_attachment_value(draft, "supplier_name")
    categories = _unique_texts(_contract_attachment_value(group, "product_category") for group in groups)
    product_names = _unique_texts(_contract_attachment_value(group, "product_name") for group in groups)
    line_ids = _unique_texts(
        _contract_attachment_value(line, "line_id")
        for group in groups
        for line in _contract_attachment_group_lines(group)
    )
    return {
        "order_nos": order_nos,
        "factory": factories[0] if len(factories) == 1 else supplier_name,
        # 文件名必须带有能区分同工厂同订单不同产品的稳定业务标签。
        # 品类优先；旧快照没有品类时回退到产品名称，避免再次生成“订单号 工厂.pdf”。
        "category": " / ".join(categories) or " / ".join(product_names),
        "line_ids": line_ids,
    }


def _contract_attachment_file_name(order_nos: list[str], factory: str, category: str, *, needs_category: bool, factory_first: bool = True) -> str:
    factory_label = factory.strip() or "供应商"
    parts = [factory_label, *order_nos] if factory_first else [*order_nos, factory_label]
    if needs_category and category.strip():
        parts.append(category.strip())
    name = " ".join(part for part in parts if part)
    name = re.sub(r'[\\/:*?"<>|]', " ", name)
    name = re.sub(r"\s+", " ", name).strip() or "合同附页"
    if len(name) > 195:
        tail_parts = [factory.strip()]
        if needs_category and category.strip():
            tail_parts.append(category.strip())
        tail = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|]', " ", " ".join(tail_parts))).strip()
        if tail and len(tail) < 195:
            prefix_length = max(0, 194 - len(tail))
            name = f"{name[:prefix_length].rstrip()} {tail}".strip()
        else:
            name = name[:195].rstrip()
    return f"{name}.pdf"


def _contract_attachment_unique_file_name(file_name: str, taken_names: set[str]) -> str:
    if file_name not in taken_names:
        return file_name
    stem = file_name[:-4] if file_name.lower().endswith(".pdf") else file_name
    for index in range(2, 1000):
        suffix = f"-{index}.pdf"
        max_stem_length = 200 - len(suffix)
        candidate = f"{stem[:max_stem_length].rstrip()}{suffix}"
        if candidate not in taken_names:
            return candidate
    raise PurchaseOrderValidationError("合同附页文件名重复过多，请调整订单号、工厂名或品类")


def _contract_attachment_file_context_from_record(file_record: ContractAttachmentFileRecord) -> dict[str, object]:
    snapshot = file_record.snapshot or {}
    draft = snapshot.get("draft") if isinstance(snapshot, dict) else {}
    return _contract_attachment_filename_context(draft if isinstance(draft, dict) else {})



def _contract_attachment_download_file_name(record: ContractAttachmentFileRecord) -> str:
    """Project a business alias from the saved draft; retain legacy collision suffixes."""
    context = _contract_attachment_file_context_from_record(record)
    order_nos = [str(value) for value in context.get("order_nos", []) or []]
    factory = str(context.get("factory") or "")
    category = str(context.get("category") or "")
    if not order_nos or not factory:
        return record.file_name
    alias = _contract_attachment_file_name(order_nos, factory, category, needs_category=bool(category))
    for factory_first in (True, False):
        for needs_category in (True, False):
            prior = _contract_attachment_file_name(order_nos, factory, category,
                needs_category=needs_category, factory_first=factory_first)
            if record.file_name == prior:
                return alias
            suffix = record.file_name.removeprefix(prior[:-4])
            if record.file_name.startswith(prior[:-4]) and re.fullmatch(r"-(?:[2-9]|[1-9][0-9]+)\.pdf", suffix):
                return f"{alias[:-4][:200-len(suffix)].rstrip()}{suffix}"
    # An explicit custom filename is not silently discarded.
    return record.file_name

def _contract_attachment_file_name_key(context: dict[str, object]) -> tuple[tuple[str, ...], str]:
    return (
        tuple(str(value) for value in context.get("order_nos", []) or []),
        str(context.get("factory") or "").strip(),
    )


def _contract_attachment_line_id_set(context: dict[str, object]) -> set[str]:
    return {str(value) for value in context.get("line_ids", []) or [] if str(value).strip()}


def _contract_attachment_target_file_name(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
) -> str:
    context = _contract_attachment_filename_context(draft)
    key = _contract_attachment_file_name_key(context)
    current_line_ids = _contract_attachment_line_id_set(context)
    taken_names: set[str] = set()
    # 只要存在产品标签就写入文件名。过去只在检测到碰撞时追加品类，
    # 会让先生成的文件保留为“订单号 工厂.pdf”，导致目录中难以区分。
    needs_category = bool(str(context.get("category") or "").strip())
    with session_factory() as session:
        file_records = session.scalars(select(ContractAttachmentFileRecord)).all()
        batches = {
            batch.id: batch
            for batch in session.scalars(
                select(ContractAttachmentBatchRecord).where(
                    ContractAttachmentBatchRecord.id.in_({file.batch_id for file in file_records})
                )
            ).all()
        } if file_records else {}
        for file_record in file_records:
            batch = batches.get(file_record.batch_id)
            if _contract_attachment_file_status(file_record, batch) != ATTACHMENT_STATUS_ACTIVE:
                continue
            taken_names.add(_contract_attachment_download_file_name(file_record))
            existing_context = _contract_attachment_file_context_from_record(file_record)
            if _contract_attachment_file_name_key(existing_context) != key:
                continue
            existing_line_ids = _contract_attachment_line_id_set(existing_context)
            if existing_line_ids and existing_line_ids == current_line_ids:
                continue
            needs_category = True
    file_name = _contract_attachment_file_name(
        [str(value) for value in context.get("order_nos", []) or []],
        str(context.get("factory") or ""),
        str(context.get("category") or ""),
        needs_category=needs_category,
    )
    return _contract_attachment_unique_file_name(file_name, taken_names)


def _rename_existing_contract_attachment_file_collisions(
    session: Session,
    *,
    current_context: dict[str, object],
    current_file_name: str,
) -> None:
    key = _contract_attachment_file_name_key(current_context)
    current_line_ids = _contract_attachment_line_id_set(current_context)
    file_records = session.scalars(select(ContractAttachmentFileRecord)).all()
    batches = {
        batch.id: batch
        for batch in session.scalars(
            select(ContractAttachmentBatchRecord).where(
                ContractAttachmentBatchRecord.id.in_({file.batch_id for file in file_records})
            )
        ).all()
    } if file_records else {}
    taken_names = {file.file_name for file in file_records}
    taken_names.discard(current_file_name)
    for file_record in file_records:
        batch = batches.get(file_record.batch_id)
        if _contract_attachment_file_status(file_record, batch) != ATTACHMENT_STATUS_ACTIVE:
            continue
        existing_context = _contract_attachment_file_context_from_record(file_record)
        if _contract_attachment_file_name_key(existing_context) != key:
            continue
        existing_line_ids = _contract_attachment_line_id_set(existing_context)
        if existing_line_ids and existing_line_ids == current_line_ids:
            continue
        desired = _contract_attachment_file_name(
            [str(value) for value in existing_context.get("order_nos", []) or []],
            str(existing_context.get("factory") or ""),
            str(existing_context.get("category") or ""),
            needs_category=True,
        )
        # 当前记录原本占用的名称应允许它自己继续使用；否则在把旧的
        # “订单号 工厂.pdf”升级为带类别名称时，会误生成 “类别-2.pdf”。
        taken_names.discard(file_record.file_name)
        desired = _contract_attachment_unique_file_name(desired, taken_names)
        taken_names.add(desired)
        if desired == file_record.file_name:
            continue
        file_record.file_name = _fit_column_text(desired, 255) or desired
        snapshot = dict(file_record.snapshot or {})
        generated_file = dict(snapshot.get("generated_file") or {})
        generated_file["file_name"] = desired
        snapshot["generated_file"] = generated_file
        file_record.snapshot = snapshot


def _attachment_submission_hash(payload: ContractAttachmentGenerateRequest) -> str:
    return hashlib.sha256(json.dumps(payload.model_dump(mode="json", exclude={"now"}),
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def generate_contract_attachment_from_purchase_order(
    payload: ContractAttachmentGenerateRequest,
    *,
    storage: LocalStorageService,
    project_root,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService | None = None,
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
) -> ContractAttachmentGenerateResult:
    """Keep the synchronous API; accepted work is recoverable by the shared worker."""
    task_id = ("attjob_" + hashlib.sha256(payload.request_id.encode()).hexdigest()[:28]
               if payload.request_id else new_compact_id("docjob"))
    from mu_contract_api.modules.shipments.invoice_generation_worker import invoice_task_lock
    try:
        with invoice_task_lock(session_factory.kw["bind"], task_id) as acquired:
            if not acquired:
                raise ContractAttachmentGenerationInProgressError(task_id)
            with session_scope(session_factory) as session:
                existing = session.get(DocumentJobRecord, task_id)
                if existing is not None:
                    if "attachment_execution" not in (existing.payload_snapshot or {}):
                        raise ContractAttachmentGenerationInProgressError(task_id)
                    if existing.payload_snapshot["attachment_execution"].get("submission_hash") != _attachment_submission_hash(payload):
                        raise ContractAttachmentBatchConflictError("同一请求编号不能用于不同的附页输入")
                    if existing.payload_snapshot.get("attachment_result"):
                        return ContractAttachmentGenerateResult.model_validate(existing.payload_snapshot["attachment_result"])
                    if existing.status in {"failed", "partial_success"}:
                        summary = DocumentTaskSummary.from_dict(existing.payload_snapshot["task_summary"])
                        persist_document_task_summary(session, summary.transition("running"), now=payload.now,
                                                      requested_by_account_id=existing.requested_by_account_id)
                        existing.max_attempts = existing.attempts + 3
            if existing is not None:
                return resume_attachment_generation(task_id, session_factory=session_factory, storage=storage, file_service=file_service)
            return _generate_contract_attachment_from_purchase_order(
            payload,
            storage=storage,
            project_root=project_root,
            session_factory=session_factory,
            file_service=file_service,
            mark_image_service=mark_image_service,
            configured_default_customer_address=configured_default_customer_address,
            task_id=task_id,
        )
    except AttachmentAttemptLost:
        raise
    except Exception:
        # Accepted plans remain recoverable after transient process/storage faults.
        with session_factory() as session:
            accepted = session.get(DocumentJobRecord, task_id)
            durable = accepted is not None and "attachment_execution" in (accepted.payload_snapshot or {})
        if not durable:
            fail_document_task(session_factory, task_id)
        raise


def _generate_contract_attachment_from_purchase_order(
    payload: ContractAttachmentGenerateRequest,
    *,
    storage: LocalStorageService,
    project_root,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService | None = None,
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
    task_id: str,
) -> ContractAttachmentGenerateResult:
    if not payload.draft.groups:
        raise PurchaseOrderValidationError("合同附页至少需要一组产品明细")
    draft = payload.draft.model_copy(
        update={"title": _contract_attachment_title_from_groups(payload.draft.groups)}
    )
    with session_factory() as session:
        _validate_attachment_worklist_sources(session, draft)
    from mu_contract_api.modules.customers.mark_projections import attachment_draft
    draft = attachment_draft(draft, session_factory=session_factory, strict=True)
    draft = _draft_with_selected_side_marks(draft)
    _validate_contract_attachment_side_mark_selection(draft)
    draft = _draft_with_generated_mark_images(draft, mark_image_service=mark_image_service)
    draft = _draft_with_resolved_graphic_assets(draft, session_factory=session_factory)
    line_ids = _contract_attachment_draft_line_ids(draft.model_dump(mode="json"))
    with session_factory() as session:
        line_records = (
            session.scalars(
                select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(line_ids))
            ).all()
            if line_ids
            else []
        )
        _ensure_deleted_product_lines_can_generate_attachment(session, line_records)
        existing_file_id = None
        existing_draft_payload = None
        if payload.draft_id:
            existing_draft = session.get(ContractAttachmentDraftRecord, payload.draft_id)
            if existing_draft is not None:
                existing_file_id = existing_draft.generated_file_id
                existing_draft_payload = existing_draft.draft_payload
        document_number = _contract_attachment_unique_document_number_for_line_set(
            session,
            draft,
            line_ids=line_ids,
            exclude_draft_id=payload.draft_id,
            exclude_file_id=existing_file_id,
        )
    draft = _contract_attachment_draft_with_document_number(draft, document_number)
    draft = _draft_with_attachment_directory_entered_at(
        draft,
        existing_payload=existing_draft_payload,
        now=payload.now,
    )
    draft = _draft_with_purchase_contract_no_mapping(
        draft,
        session_factory=session_factory,
    )
    business_settings = get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    )
    image_profile = resolve_document_image_profile(
        "contract_attachment",
        business_settings.attachment_document_image_quality,
    )
    # 目录录入时间是展示快照，不应让同一份业务输入每次都绕过幂等锁。
    key_payload = draft.model_dump(mode="json")
    key_snapshot = key_payload.get("snapshot")
    if isinstance(key_snapshot, dict):
        key_snapshot = dict(key_snapshot)
        key_snapshot.pop("attachment_directory_entered_at", None)
        key_payload["snapshot"] = key_snapshot
    input_version = hashlib.sha256(json.dumps(key_payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()
    # One active writer per output, including submissions with DIFFERENT content.
    # A newer edit cannot race an older renderer to the same official file slot.
    attachment_task_key = "contract_attachment:output:" + hashlib.sha256(
        f"{draft.purchase_order_id}\0{draft.document_number}".encode()).hexdigest()
    task = DocumentTaskSummary(
        task_id=task_id, task_type="contract_attachment",
        object_type="contract_attachment", object_id=draft.document_number,
        input_version=input_version, idempotency_key=attachment_task_key,
        status="running", current_phase="rendering",
        files=(
            DocumentTaskFile(file_id="pdf", output_kind="contract_attachment_pdf",
                             file_name=f"{draft.document_number}.pdf", status="running"),
            DocumentTaskFile(file_id="docx", output_kind="contract_attachment_docx",
                             file_name=f"{draft.document_number}.docx", status="running"),
            DocumentTaskFile(file_id="zip", output_kind="contract_attachment_zip",
                             file_name=f"{draft.document_number}.zip", status="running"),
        ),
    )
    service = file_service or _legacy_contract_attachment_file_service(storage)
    image_processor = DocumentImageProcessor(storage=storage)
    with _materialized_contract_attachment_inputs(
        draft,
        session_factory=session_factory,
        file_service=service,
    ) as render_draft:
        rendered_docx = render_real_contract_attachment_docx(
            render_draft,
            project_root=project_root,
            storage_root=storage.root,
            mark_png_renderer=(mark_image_service.render_png_bytes if mark_image_service is not None else None),
            header_footer=_contract_attachment_header_footer_config(
                draft,
                session_factory=session_factory,
                configured_default_customer_address=configured_default_customer_address,
            ),
            image_processor=image_processor,
            image_profile=image_profile,
        )
    rendered_docx = rendered_docx.model_copy(
        update={
            "snapshot": {
                **draft.model_dump(mode="json"),
                "document_image_profile": image_profile.to_snapshot(),
            }
        }
    )
    with session_scope(session_factory) as session:
        record, created = register_document_task_summary(
            session, task, now=payload.now,
            requested_by_account_id=payload.requested_by_account_id,
        )
        if not created:
            raise ContractAttachmentGenerationInProgressError(record.id)
        record.attempts = 0
        record.max_attempts = 3
        record.payload_snapshot = {**record.payload_snapshot, "attachment_execution": {
            **({"staff_session_digest": session.info["staff_session_digest"]} if session.info.get("staff") else {}),
            "schema": 1, "request": payload.model_copy(update={"draft": draft}).model_dump(mode="json"),
            "submission_hash": _attachment_submission_hash(payload),
            "docx": freeze_document(rendered_docx), "image_profile": image_profile.to_snapshot(),
            "target_file_name": _contract_attachment_target_file_name(draft, session_factory=session_factory),
        }}
    return resume_attachment_generation(task_id, session_factory=session_factory, storage=storage, file_service=service)


def _validate_attachment_customer(session, draft):
    # The submitted header alone cannot prove membership. Re-read the line bindings on save and issue.
    line_ids = {line.line_id for group in draft.groups for line in group.lines if line.line_id}
    if not line_ids:
        return
    orders = set(session.scalars(select(PurchaseOrderLineRecord.purchase_order_id).where(
        PurchaseOrderLineRecord.id.in_(line_ids)
    )))
    if not orders:
        return  # Historical single-order input is checked by attachment_worklist_sources.
    keys = attachment_customer_keys(session, orders) if len(orders) > 1 else None
    if draft.purchase_order_id not in orders or (
        keys is not None and (set(keys) != orders or len(set(keys.values())) != 1)
    ):
        raise PurchaseOrderValidationError("附页采购来源或客户不一致，请从采购明细重新选择")
    header = session.get(PurchaseOrderRecord, draft.purchase_order_id)
    if header is None or header.customer_id != draft.customer_id:
        raise PurchaseOrderValidationError("附页客户与来源采购单不一致，请重新读取")


def _validate_attachment_worklist_sources(session, draft):
    try:
        attachment_worklist_sources(session, draft)
    except ShipmentWorklistValidationError as exc:
        raise PurchaseOrderValidationError(str(exc)) from exc
    _validate_attachment_customer(session, draft)


def _execute_prepared_contract_attachment(
    payload: ContractAttachmentGenerateRequest, *, rendered_docx, image_profile,
    task, attempt: int, saved: dict, session_factory, storage, file_service,
) -> ContractAttachmentGenerateResult:
    draft = payload.draft
    service = file_service or _legacy_contract_attachment_file_service(storage)
    published = saved.get("published")
    if published:
        generated_file = ContractAttachmentGeneratedFile.model_validate(published["file"])
        generated_docx_file = ContractAttachmentGeneratedFile.model_validate(published["docx_file"])
        batch = ContractAttachmentBatchOutput.model_validate(published["batch"])
        shipment_rows = [ShipmentWorklistRow.model_validate(row) for row in published["shipment_rows"]]
    else:
        with session_factory() as session:
            _validate_attachment_worklist_sources(session, draft)
        if "pdf" in saved:
            rendered_pdf = thaw_document(saved["pdf"])
        else:
            rendered_pdf = convert_office_document_to_pdf(
                file_name=rendered_docx.file_name,
                content=rendered_docx.content,
                image_options=OfficePdfImageOptions(
                    max_image_resolution=image_profile.target_dpi,
                    jpeg_quality=image_profile.jpeg_quality,
                ),
            )
            with session_scope(session_factory) as session:
                checkpoint(session, task.task_id, attempt, pdf=freeze_document(rendered_pdf))
        attachment_file_name = saved["target_file_name"]
        rendered = rendered_pdf.model_copy(
            update={
                "file_name": attachment_file_name,
                "storage_path": _pdf_storage_path_from_source(rendered_docx.storage_path),
                "snapshot": {
                    **rendered_docx.snapshot,
                    "pdf_export": rendered_pdf.snapshot,
                },
            }
        )
        formal_docx = rendered_docx.model_copy(
            update={
                "file_name": _contract_attachment_docx_download_file_name(attachment_file_name),
                "storage_path": _docx_storage_path_from_pdf(rendered.storage_path),
            }
        )
        owner_id = _contract_attachment_owner_id(draft.purchase_order_id, draft.document_number)
        pdf_publish_request = PublishRequest(
            logical_path=rendered.storage_path,
            file_name=rendered.file_name,
            content_type=rendered.mime_type,
            operation_scope=f"contract-attachment:{owner_id}",
            idempotency_key=f"{owner_id}:{rendered.file_hash}",
            actor_account_id=_fit_column_text(payload.requested_by_account_id, 36),
            owner=FileOwner(
                object_type="contract_attachment",
                object_id=owner_id,
                role="pdf",
                link_key="current",
            ),
        )
        docx_publish_request = PublishRequest(
            logical_path=formal_docx.storage_path,
            file_name=formal_docx.file_name,
            content_type=formal_docx.mime_type,
            operation_scope=f"contract-attachment-docx:{owner_id}",
            idempotency_key=f"{owner_id}:{formal_docx.file_hash}",
            actor_account_id=_fit_column_text(payload.requested_by_account_id, 36),
            owner=FileOwner(
                object_type="contract_attachment",
                object_id=owner_id,
                role="docx",
                link_key="current",
            ),
        )
        with (
            service.prepare_stream(pdf_publish_request, BytesIO(rendered.content)) as pdf_prepared,
            service.prepare_stream(docx_publish_request, BytesIO(formal_docx.content)) as docx_prepared,
        ):
            with session_scope(session_factory) as session:
                assert_attempt(session, task.task_id, attempt)
                pdf_pending = service.prepare_pending_version(
                    session,
                    request=pdf_publish_request,
                    prepared=pdf_prepared,
                )
                docx_pending = service.prepare_pending_version(
                    session,
                    request=docx_publish_request,
                    prepared=docx_prepared,
                )
            pdf_receipt = service.publish_pending(pdf_pending, prepared=pdf_prepared, prefer_local=True)
            docx_receipt = service.publish_pending(docx_pending, prepared=docx_prepared, prefer_local=True)
        generated_file = ContractAttachmentGeneratedFile(
            file_name=rendered.file_name,
            storage_path=rendered.storage_path,
            mime_type=rendered.mime_type,
            file_size=rendered.file_size,
            file_hash=rendered.file_hash,
            storage_object_id=pdf_pending.storage_object_id,
            version_id=pdf_pending.version_id,
            first_replica=pdf_receipt.first_replica,
            synchronization_state="pending",
            content_base64=base64.b64encode(rendered.content).decode("ascii")
            if payload.include_content_base64
            else None,
        )
        generated_docx_file = ContractAttachmentGeneratedFile(
            file_name=formal_docx.file_name,
            storage_path=formal_docx.storage_path,
            mime_type=formal_docx.mime_type,
            file_size=formal_docx.file_size,
            file_hash=formal_docx.file_hash,
            storage_object_id=docx_pending.storage_object_id,
            version_id=docx_pending.version_id,
            first_replica=docx_receipt.first_replica,
            synchronization_state="pending",
            content_base64=(
                base64.b64encode(formal_docx.content).decode("ascii")
                if payload.include_content_base64
                else None
            ),
        )
        try:
            with session_scope(session_factory) as session:
                assert_attempt(session, task.task_id, attempt)
                def persist_pdf(confirmed):
                    confirmed.object.linked_object_type = "contract_attachment"
                    confirmed.object.linked_object_id = owner_id
                    return None

                service.finalize_generated_version(
                    session,
                    pending=pdf_pending,
                    receipt=pdf_receipt,
                    business_writer=persist_pdf,
                )

                def persist_business(confirmed):
                    confirmed.object.linked_object_type = "contract_attachment"
                    confirmed.object.linked_object_id = owner_id
                    return _persist_contract_attachment_batch(
                        payload.model_copy(update={"draft": draft}),
                        generated_file=generated_file,
                        generated_docx_file=generated_docx_file,
                        document_image_profile=image_profile.to_snapshot(),
                        session_factory=session_factory,
                        session=session,
                    )

                finalized = service.finalize_generated_version(
                    session,
                    pending=docx_pending,
                    receipt=docx_receipt,
                    business_writer=persist_business,
                )
                batch, shipment_rows = finalized.business_result
                checkpoint(session, task.task_id, attempt, published={
                    "file": generated_file.model_dump(mode="json"),
                    "docx_file": generated_docx_file.model_dump(mode="json"),
                    "batch": batch.model_dump(mode="json"),
                    "shipment_rows": [row.model_dump(mode="json") for row in shipment_rows],
                })
                # PDF/DOCX 已与业务记录一起提交；ZIP 失败时不能把它们报为失败。
                for output_kind, file in (
                    ("contract_attachment_pdf", generated_file),
                    ("contract_attachment_docx", generated_docx_file),
                ):
                    task = task.with_file(DocumentTaskFile(
                        file_id=output_kind.removeprefix("contract_attachment_"),
                        output_kind=output_kind,
                        file_name=file.file_name,
                        status="succeeded",
                        version_id=file.version_id,
                        storage_object_id=file.storage_object_id,
                        downloadable=True,
                    ))
                persist_document_task_summary(
                    session, task, now=payload.now,
                    requested_by_account_id=payload.requested_by_account_id,
                )
        except IntegrityError as exc:
            raise ContractAttachmentBatchConflictError("合同附页批次名或文件记录已存在，请修改批次名或附页编号") from exc
    batch_archive, batch = _publish_contract_attachment_batch_archive(
        batch_id=batch.batch_id,
        session_factory=session_factory,
        storage=storage,
        file_service=service,
        requested_by_account_id=payload.requested_by_account_id,
        now=payload.now,
        include_content_base64=payload.include_content_base64,
        attempt_guard=lambda session: assert_attempt(session, task.task_id, attempt),
    )
    task_files = tuple(
        DocumentTaskFile(
            file_id=output_kind.removeprefix("contract_attachment_").replace("_", ""),
            output_kind=output_kind,
            file_name=file.file_name,
            status="succeeded" if file.version_id else "failed",
            version_id=file.version_id,
            storage_object_id=file.storage_object_id,
            error_summary=None if file.version_id else "正式文件版本未发布",
            # An employee archive is rebuilt from the current scoped batch on download.
            downloadable=bool(file.version_id) and not (
                output_kind == "contract_attachment_zip" and session_factory.kw.get("info", {}).get("staff") is not None
            ),
        )
        for output_kind, file in (
            ("contract_attachment_pdf", generated_file),
            ("contract_attachment_docx", generated_docx_file),
            ("contract_attachment_zip", batch_archive),
        )
    )
    task = DocumentTaskSummary(
        task_id=task.task_id, task_type=task.task_type,
        object_type=task.object_type, object_id=batch.batch_id,
        input_version=task.input_version, idempotency_key=task.idempotency_key,
        status=derive_task_status(task_files), execution_mode="inline",
        current_phase="completed", files=task_files,
    )
    result = ContractAttachmentGenerateResult(
        purchase_order_id=draft.purchase_order_id,
        purchase_order_no=draft.purchase_order_no,
        document_number=draft.document_number,
        status="generated",
        file=generated_file,
        docx_file=generated_docx_file,
        batch_archive=batch_archive,
        batch=batch,
        shipment_rows=[row.model_dump(mode="json") for row in shipment_rows],
        task={
            **task.to_dict(),
        },
        snapshot={
            "generated_at": payload.now,
            "requested_by_account_id": payload.requested_by_account_id,
            "document_image_profile": image_profile.to_snapshot(),
            "draft": draft.model_dump(mode="json"),
            "file": generated_file.model_dump(mode="json", exclude={"content_base64"}),
            "docx_file": generated_docx_file.model_dump(mode="json", exclude={"content_base64"}),
            "batch_archive": batch_archive.model_dump(mode="json", exclude={"content_base64"}),
            "batch": batch.model_dump(mode="json"),
            "shipment_rows": [row.model_dump(mode="json") for row in shipment_rows],
        },
    )

    with session_scope(session_factory) as session:
        assert_attempt(session, task.task_id, attempt)
        job = session.get(DocumentJobRecord, task.task_id)
        job.payload_snapshot = {**job.payload_snapshot, "attachment_result": result.model_dump(mode="json")}
        persist_document_task_summary(
            session, task, now=payload.now,
            requested_by_account_id=payload.requested_by_account_id,
        )
    return result


@contextmanager
def _materialized_contract_attachment_inputs(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService,
) -> Iterator[ContractAttachmentFromPurchaseOrderOutput]:
    graphic_references = _contract_attachment_graphic_references(draft)
    original_photos = session_factory.kw.get("info", {}).get("attachment_original_photos", ())
    if not draft.durable_file_refs and not graphic_references and not original_photos:
        yield draft
        return

    with MaterializedWorkspace() as workspace:
        materialized_paths: dict[str, str] = {}
        with session_factory() as session:
            for reference in (*draft.durable_file_refs, *original_photos):
                version = session.get(StorageFileVersionRecord, reference.version_id)
                if (
                    version is None
                    or version.status != "confirmed"
                    or version.storage_object_id != reference.storage_object_id
                ):
                    raise PurchaseOrderValidationError(
                        f"合同附页输入文件版本无效：{reference.logical_path}"
                    )
                storage_object = session.get(StorageObjectRecord, reference.storage_object_id)
                if storage_object is None or storage_object.storage_path != reference.logical_path:
                    raise PurchaseOrderValidationError(
                        f"合同附页输入文件路径不匹配：{reference.logical_path}"
                    )
                try:
                    materialized = file_service.materialize_into_workspace(
                        session,
                        version.id,
                        workspace,
                    )
                except (FileNotFoundError, OSError, ReplicaIntegrityError, ReplicaUnavailableError) as exc:
                    raise PurchaseOrderValidationError(
                        f"合同附页输入文件暂时不可用：{reference.logical_path}"
                    ) from exc
                materialized_paths[reference.logical_path] = str(materialized)

            for reference_name, asset in graphic_references.items():
                asset_id = str(asset.get("asset_id") or "").strip()
                preview_path = str(asset.get("preview_storage_path") or "").strip()
                if not asset_id or not preview_path:
                    continue
                link = session.scalar(
                    select(StorageObjectLinkRecord)
                    .where(
                        StorageObjectLinkRecord.owner_type == "contract_graphic_asset",
                        StorageObjectLinkRecord.owner_id == asset_id,
                        StorageObjectLinkRecord.role == "original",
                        StorageObjectLinkRecord.link_kind == "current",
                        StorageObjectLinkRecord.deleted_at.is_(None),
                    )
                    .order_by(StorageObjectLinkRecord.updated_at.desc())
                )
                if link is None:
                    continue
                version = session.get(StorageFileVersionRecord, link.version_id)
                if version is None or version.status != "confirmed":
                    raise PurchaseOrderValidationError(
                        f"合同附页图形资产版本无效：/{reference_name}"
                    )
                try:
                    original = file_service.materialize_into_workspace(
                        session,
                        version.id,
                        workspace,
                    )
                except (FileNotFoundError, OSError, ReplicaIntegrityError, ReplicaUnavailableError) as exc:
                    raise PurchaseOrderValidationError(
                        f"合同附页图形资产暂时不可用：/{reference_name}"
                    ) from exc
                if version.content_type in {"image/png", "image/jpeg", "image/webp"}:
                    rendered_preview = original
                else:
                    preview_content = render_contract_graphic_preview_bytes(
                        original.read_bytes(),
                        version.content_type or "application/octet-stream",
                        display_name=str(asset.get("display_name") or reference_name),
                    )
                    rendered_preview = workspace.write_derived_bytes(
                        logical_path=f"graphic-previews/{version.id}.png",
                        content=preview_content,
                    )
                materialized_paths[preview_path] = str(rendered_preview)

        render_payload = _replace_contract_attachment_materialized_paths(
            draft.model_dump(mode="python"),
            materialized_paths,
        )
        yield ContractAttachmentFromPurchaseOrderOutput.model_validate(render_payload)


def _contract_attachment_graphic_references(
    draft: ContractAttachmentFromPurchaseOrderOutput,
) -> dict[str, dict[str, Any]]:
    raw = (draft.snapshot or {}).get("contract_graphic_asset_references")
    if not isinstance(raw, dict):
        return {}
    return {
        str(reference): dict(asset)
        for reference, asset in raw.items()
        if isinstance(asset, dict)
    }


def _replace_contract_attachment_materialized_paths(
    value: Any,
    materialized_paths: dict[str, str],
    *,
    field_name: str | None = None,
) -> Any:
    if isinstance(value, dict):
        return {
            key: _replace_contract_attachment_materialized_paths(
                nested,
                materialized_paths,
                field_name=str(key),
            )
            for key, nested in value.items()
        }
    if isinstance(value, list):
        return [
            _replace_contract_attachment_materialized_paths(
                nested,
                materialized_paths,
                field_name=field_name,
            )
            for nested in value
        ]
    if isinstance(value, str) and field_name != "logical_path":
        return materialized_paths.get(value, value)
    return value


def _is_system_mark_image_path(path: str) -> bool:
    # Marks generated from text live under generated/marks/. An uploaded custom
    # mark image is some other path and must be preserved as-is.
    return "generated/marks/" in (path or "")


def _is_product_attachment_default_mark_path(path: str) -> bool:
    return "generated/product-attachment-assets/" in (path or "")


def _preserved_custom_mark_image_path(path: str) -> str:
    cleaned = (path or "").strip()
    if not cleaned or _is_system_mark_image_path(cleaned) or _is_product_attachment_default_mark_path(cleaned):
        return ""
    return cleaned


def _resolve_mark_image_path(
    current_path: str,
    mark_text: str,
    *,
    mark_image_service: MarkImageService | None,
) -> str:
    # Regenerate (idempotent, cached) whenever the current path is empty or a
    # system-generated mark, so the document always shows the proper MU mark for
    # the CURRENT mark text — matching what /marks/image renders on screen and
    # avoiding stale or unresolvable cached paths that fall back to a placeholder.
    if mark_image_service is None or not mark_text.strip():
        return current_path
    preserved_path = _preserved_custom_mark_image_path(current_path)
    if preserved_path:
        return preserved_path
    regenerated = _generated_mark_image_path(mark_text, mark_image_service=mark_image_service)
    return regenerated or current_path


def _draft_with_generated_mark_images(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    mark_image_service: MarkImageService | None,
) -> ContractAttachmentFromPurchaseOrderOutput:
    if mark_image_service is None:
        return draft
    mark_section = draft.mark_section
    mark_section_texts = _mark_text_parts(mark_section.mark_text)
    mark_section_path = mark_section.mark_image_path
    if len(mark_section_texts) <= 1:
        mark_section_path = _resolve_mark_image_path(
            mark_section.mark_image_path,
            mark_section.mark_text,
            mark_image_service=mark_image_service,
        )
        if mark_section_path != mark_section.mark_image_path:
            mark_section = mark_section.model_copy(update={"mark_image_path": mark_section_path})

    updated_groups = []
    changed = mark_section is not draft.mark_section
    for group in draft.groups:
        baseline = _normalize_contract_attachment_source_baseline(group.source_baseline, fallback_group=group)
        verified_lines = bool(group.lines) and all(line.mark_from_master for line in group.lines)
        group_mark_overridden = not verified_lines and bool(group.source_baseline) and not _baseline_text_equal(
            group.mark_text,
            baseline.get("mark_text"),
        )
        preserved_group_path = _preserved_custom_mark_image_path(group.mark_image_path) or next(
            (
                preserved_path
                for preserved_path in (
                    _preserved_custom_mark_image_path(path) for path in group.mark_image_paths
                )
                if preserved_path
            ),
            "",
        )
        updated_lines = []
        for line in group.lines:
            line_text = (line.mark if line.mark_from_master else line.mark or group.mark_text or mark_section.mark_text).strip()
            if preserved_group_path and not line.mark_image_path and (line_text or not line.mark_from_master):
                line_path = preserved_group_path
            else:
                line_path = _resolve_mark_image_path(
                    line.mark_image_path,
                    line_text,
                    mark_image_service=mark_image_service,
                )
            if line_path != line.mark_image_path:
                updated_lines.append(line.model_copy(update={"mark_image_path": line_path}))
            else:
                updated_lines.append(line)
        lines_changed = any(line is not original for line, original in zip(updated_lines, group.lines))
        line_mark_texts = _unique_texts(line.mark for line in updated_lines)
        group_text = (
            group.mark_text
            if verified_lines or group_mark_overridden
            else "\n\n".join(line_mark_texts) or group.mark_text or mark_section.mark_text
        )
        if group_mark_overridden:
            group_path = _resolve_mark_image_path(
                group.mark_image_path,
                group_text,
                mark_image_service=mark_image_service,
            )
            group_paths = _unique_texts([group_path])
        else:
            group_paths = _unique_texts(line.mark_image_path for line in updated_lines if line.mark_image_path)
            if not group_paths:
                group_path = _resolve_mark_image_path(
                    group.mark_image_path,
                    group_text,
                    mark_image_service=mark_image_service,
                )
                group_paths = _unique_texts([group_path])
            else:
                group_path = group_paths[0]
        if (
            group_text != group.mark_text
            or group_path != group.mark_image_path
            or group_paths != group.mark_image_paths
            or lines_changed
        ):
            updated_groups.append(
                group.model_copy(
                    update={
                        "mark_text": group_text,
                        "mark_image_path": group_path,
                        "mark_image_paths": group_paths,
                        "lines": updated_lines,
                    }
                )
            )
            changed = True
        else:
            updated_groups.append(group)
    if not changed:
        return draft
    return draft.model_copy(update={"mark_section": mark_section, "groups": updated_groups})


def _mark_text_parts(mark_text: str) -> list[str]:
    return _unique_texts(part.strip() for part in (mark_text or "").splitlines() if part.strip())


def _contract_attachment_group_line_ids(group: ContractAttachmentProductGroup) -> list[str]:
    return _unique_texts(line.line_id for line in group.lines if line.line_id)


def _contract_attachment_single_group_document_number(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    group: ContractAttachmentProductGroup,
    *,
    index: int,
    total: int,
) -> str:
    source_baseline = group.source_baseline if isinstance(group.source_baseline, dict) else {}
    for key in ("document_number", "documentNumber"):
        candidate = _clean_text(source_baseline.get(key))
        if candidate:
            return candidate
    base = _clean_text(draft.document_number) or ""
    if total <= 1:
        return base
    return f"{base}-{index + 1}" if base else str(index + 1)


def _contract_attachment_document_token(value: str) -> str:
    token = re.sub(r"[^0-9A-Za-z._-]+", "-", _clean_text(value)).strip(".-_")
    return token[:72] or "PO"


def _stable_contract_attachment_document_number(
    *,
    purchase_order_id: str,
    purchase_order_no: str,
    line_ids: list[str],
) -> str:
    normalized_line_ids = sorted(_unique_texts(line_ids))
    digest_source = f"{purchase_order_id}\n" + "\n".join(normalized_line_ids)
    digest = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()[:12].upper()
    order_token = _contract_attachment_document_token(purchase_order_no or purchase_order_id)
    return _fit_column_text(f"ATT-{order_token}-{digest}", 128) or f"ATT-{digest}"


def _contract_attachment_same_line_set(left: list[str], right: list[str]) -> bool:
    return set(_unique_texts(left)) == set(_unique_texts(right))


def _contract_attachment_draft_with_document_number(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    document_number: str,
) -> ContractAttachmentFromPurchaseOrderOutput:
    if draft.document_number == document_number:
        return draft
    groups = []
    for group in draft.groups:
        baseline = dict(group.source_baseline or {})
        baseline["document_number"] = document_number
        baseline["documentNumber"] = document_number
        groups.append(group.model_copy(update={"source_baseline": baseline}))
    snapshot = {
        **(draft.snapshot or {}),
        "document_number": document_number,
    }
    return draft.model_copy(
        update={
            "document_number": document_number,
            "groups": groups,
            "snapshot": snapshot,
        }
    )


def _contract_attachment_document_number_conflicts(
    session: Session,
    *,
    purchase_order_id: str,
    document_number: str,
    line_ids: list[str],
    exclude_draft_id: str | None = None,
    exclude_file_id: str | None = None,
) -> bool:
    normalized_document_number = _fit_column_text(document_number, 128) or ""
    if not normalized_document_number:
        return False
    drafts = session.scalars(
        select(ContractAttachmentDraftRecord).where(
            ContractAttachmentDraftRecord.purchase_order_id == purchase_order_id,
            ContractAttachmentDraftRecord.document_number == normalized_document_number,
        )
    ).all()
    for draft_record in drafts:
        if exclude_draft_id and draft_record.id == exclude_draft_id:
            continue
        if not _contract_attachment_same_line_set(_unique_texts(draft_record.line_ids or []), line_ids):
            return True
    files = session.scalars(
        select(ContractAttachmentFileRecord).where(
            ContractAttachmentFileRecord.purchase_order_id == purchase_order_id,
            ContractAttachmentFileRecord.document_number == normalized_document_number,
        )
    ).all()
    for file_record in files:
        if exclude_file_id and file_record.id == exclude_file_id:
            continue
        if not _contract_attachment_same_line_set(_contract_attachment_file_line_ids(file_record), line_ids):
            return True
    return False


def _contract_attachment_unique_document_number_for_line_set(
    session: Session,
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    line_ids: list[str],
    exclude_draft_id: str | None = None,
    exclude_file_id: str | None = None,
) -> str:
    preferred = _clean_text(draft.document_number)
    preferred_for_lookup = _fit_column_text(preferred, 128) or ""
    if preferred_for_lookup and not _contract_attachment_document_number_conflicts(
        session,
        purchase_order_id=draft.purchase_order_id,
        document_number=preferred_for_lookup,
        line_ids=line_ids,
        exclude_draft_id=exclude_draft_id,
        exclude_file_id=exclude_file_id,
    ):
        return preferred
    stable = _stable_contract_attachment_document_number(
        purchase_order_id=draft.purchase_order_id,
        purchase_order_no=draft.purchase_order_no,
        line_ids=line_ids,
    )
    if not _contract_attachment_document_number_conflicts(
        session,
        purchase_order_id=draft.purchase_order_id,
        document_number=stable,
        line_ids=line_ids,
        exclude_draft_id=exclude_draft_id,
        exclude_file_id=exclude_file_id,
    ):
        return stable
    for suffix in range(2, 1000):
        candidate = _fit_column_text(f"{stable}-{suffix}", 128) or stable
        if not _contract_attachment_document_number_conflicts(
            session,
            purchase_order_id=draft.purchase_order_id,
            document_number=candidate,
            line_ids=line_ids,
            exclude_draft_id=exclude_draft_id,
            exclude_file_id=exclude_file_id,
        ):
            return candidate
    raise PurchaseOrderValidationError("合同附页编号重复过多，请检查采购明细行归属")


def _contract_attachment_draft_with_recomputed_document_other_requirements(
    draft: ContractAttachmentFromPurchaseOrderOutput,
) -> ContractAttachmentFromPurchaseOrderOutput:
    document_other_requirements = _contract_attachment_document_other_requirements(
        special_terms=draft.special_terms,
        groups=draft.groups,
    )
    snapshot = {
        **(draft.snapshot or {}),
        "document_other_requirements": [
            requirement.model_dump(mode="json")
            for requirement in document_other_requirements
        ],
    }
    return draft.model_copy(
        update={
            "document_other_requirements": document_other_requirements,
            "snapshot": snapshot,
        }
    )


def _filter_contract_attachment_payload_to_line_ids(
    payload: dict[str, Any],
    *,
    kept_line_ids: list[str],
    document_number: str,
) -> dict[str, Any]:
    kept = set(_unique_texts(kept_line_ids))
    next_payload = deepcopy(payload)
    next_payload["document_number"] = document_number
    groups = next_payload.get("groups")
    if isinstance(groups, list):
        filtered_groups = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            lines = group.get("lines")
            if not isinstance(lines, list):
                continue
            filtered_lines = [
                line
                for line in lines
                if isinstance(line, dict) and _clean_text(line.get("line_id")) in kept
            ]
            if not filtered_lines:
                continue
            group["lines"] = filtered_lines
            if len(filtered_lines) != len(lines):
                kept_lines = [ContractAttachmentSpecificationLine.model_validate(line) for line in filtered_lines]
                group["total_quantity"], group["unit"] = _group_total_quantity(kept_lines)
                group["subtotal_text"] = _group_subtotal_text(kept_lines)
                baseline = group.get("source_baseline") or {}
                requirements = baseline.get(ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY)
                if isinstance(requirements, dict):
                    baseline[ATTACHMENT_SOURCE_BASELINE_LINE_REQUIREMENTS_KEY] = {
                        key: value for key, value in requirements.items() if key in kept
                    }
            filtered_groups.append(group)
        next_payload["groups"] = filtered_groups
    items = next_payload.get("items")
    if isinstance(items, list):
        next_payload["items"] = [
            item
            for item in items
            if isinstance(item, dict) and _clean_text(item.get("line_id")) in kept
        ]
    order_nos = _unique_texts(
        _clean_text(line.get("order_no"))
        for group in next_payload.get("groups", [])
        if isinstance(group, dict)
        for line in group.get("lines", [])
        if isinstance(line, dict)
    )
    snapshot = next_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        snapshot = {}
    snapshot["document_number"] = document_number
    snapshot["line_ids"] = _unique_texts(kept_line_ids)
    snapshot.update(groups=next_payload.get("groups", []), items=next_payload.get("items", []))
    if order_nos:
        snapshot["order_nos"] = order_nos
        snapshot["order_no"] = "/".join(order_nos)
    next_payload["snapshot"] = snapshot
    return next_payload


def _editing_attachment_memberships(session: Session) -> list[ContractAttachmentDraftRecord]:
    model = ContractAttachmentDraftRecord
    return list(session.scalars(select(model).where(model.status == "editing").options(
        load_only(model.id, model.line_ids)
    )))


def _attachment_line_orders(session: Session, line_ids: list[str]) -> dict[str, PurchaseOrderRecord]:
    return dict(session.execute(
        select(PurchaseOrderLineRecord.id, PurchaseOrderRecord)
        .join(PurchaseOrderRecord, PurchaseOrderRecord.id == PurchaseOrderLineRecord.purchase_order_id)
        .where(PurchaseOrderLineRecord.id.in_(line_ids))
    ).all())


def _attachment_subset_header(orders: dict[str, PurchaseOrderRecord], snapshot: dict) -> dict:
    """Derive both the visible and frozen purchase header from the retained rows."""
    if not orders:
        return {}
    first = next(iter(orders.values()))
    snapshot.update(
        purchase_order=first.snapshot, purchase_order_no=first.purchase_order_no,
        purchase_order_ids=list(orders),
        purchase_contract_no_by_order_no={
            key: value for key, value in (snapshot.get("purchase_contract_no_by_order_no") or {}).items()
            if key in snapshot["order_nos"]
        },
    )
    return dict(
        purchase_order_id=first.id,
        purchase_order_no="/".join(_unique_texts(order.purchase_order_no for order in orders.values())),
        customer_id=first.customer_id, customer_name=first.customer_name, currency=first.currency,
        trade_terms=first.trade_terms, payment_terms=first.payment_terms, delivery_date=first.delivery_date,
    )


def _remove_line_ids_from_other_editing_attachment_drafts(
    session: Session,
    *,
    line_ids: list[str],
    exclude_draft_id: str | None,
    now: str,
    candidates: list[ContractAttachmentDraftRecord] | None = None,
) -> None:
    selected = set(_unique_texts(line_ids))
    if not selected:
        return
    records = candidates if candidates is not None else _editing_attachment_memberships(session)
    for record in records:
        if exclude_draft_id and record.id == exclude_draft_id:
            continue
        current_line_ids = _unique_texts(record.line_ids or [])
        if not selected.intersection(current_line_ids):
            continue
        remaining_line_ids = [line_id for line_id in current_line_ids if line_id not in selected]
        if not remaining_line_ids:
            session.delete(record)
            continue
        try:
            existing_draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(record.draft_payload)
            document_number = _contract_attachment_unique_document_number_for_line_set(
                session,
                existing_draft,
                line_ids=remaining_line_ids,
                exclude_draft_id=record.id,
            )
        except Exception:
            document_number = _stable_contract_attachment_document_number(
                purchase_order_id=record.purchase_order_id,
                purchase_order_no=record.purchase_order_no,
                line_ids=remaining_line_ids,
            )
        sources = _attachment_line_orders(session, current_line_ids)
        order_ids = {order.id for order in sources.values()}
        if len(order_ids) > 1:
            keys = attachment_customer_keys(session, order_ids)
            if set(keys) != order_ids or len(set(keys.values())) != 1:
                raise PurchaseOrderValidationError("历史草稿包含多个客户，请先核对并移除原草稿，再重新选择采购明细")
        record.line_ids = remaining_line_ids
        record.draft_key = _contract_attachment_draft_key(None, line_ids=remaining_line_ids)
        record.document_number = _fit_column_text(document_number, 128) or ""
        remaining = _filter_contract_attachment_payload_to_line_ids(
            record.draft_payload if isinstance(record.draft_payload, dict) else {},
            kept_line_ids=remaining_line_ids,
            document_number=document_number,
        )
        if len(order_ids) > 1:
            orders = {sources[key].id: sources[key] for key in remaining_line_ids if key in sources}
            snapshot = remaining["snapshot"]
            remaining.update(_attachment_subset_header(orders, snapshot))
            remaining["title"] = f"{snapshot['order_no']} 合同附页"
            snapshot["title"] = remaining["title"]
            record.purchase_order_id = remaining["purchase_order_id"]
            record.purchase_order_no = _fit_column_text(remaining["purchase_order_no"], 255) or ""
            record.batch_name = _fit_column_text(f"{record.purchase_order_no} {record.supplier_name}", 255)
        record.draft_payload = remaining
        record.updated_at = now


def _contract_attachment_single_group_drafts(
    draft: ContractAttachmentFromPurchaseOrderOutput, session: Session,
) -> list[ContractAttachmentFromPurchaseOrderOutput]:
    if len(draft.groups) <= 1:
        return [_contract_attachment_draft_with_recomputed_document_other_requirements(draft)]
    total = len(draft.groups)
    sources = _attachment_line_orders(session, [line.line_id for g in draft.groups for line in g.lines])
    single_group_drafts: list[ContractAttachmentFromPurchaseOrderOutput] = []
    for index, group in enumerate(draft.groups):
        line_ids = set(_contract_attachment_group_line_ids(group))
        if not line_ids:
            continue
        document_number = _contract_attachment_single_group_document_number(
            draft,
            group,
            index=index,
            total=total,
        )
        supplier_name = _clean_text(group.factory) or draft.supplier_name
        goods_name = _clean_text(group.product_name) or _clean_text(group.product_category) or draft.goods_name
        order_nos = _unique_texts(line.order_no for line in group.lines if line.order_no)
        title = f"{'/'.join(order_nos)} 合同附页" if order_nos else draft.title
        filtered_items = [item for item in draft.items if item.line_id and item.line_id in line_ids]
        orders = {sources[line.line_id].id: sources[line.line_id] for line in group.lines if line.line_id in sources}
        group_mark = ContractAttachmentMarkSection(
            mark_text=group.mark_text, mark_image_path=group.mark_image_path, cache_key=_mark_cache_key(group.mark_text),
        )
        group_payload = group.model_dump(mode="json")
        document_other_requirements = _contract_attachment_document_other_requirements(
            special_terms=draft.special_terms,
            groups=[group],
        )
        snapshot = {
            **(draft.snapshot or {}),
            "supplier_name": supplier_name,
            "document_number": document_number,
            "groups": [group_payload],
            "line_ids": sorted(line_ids),
            "order_no": "/".join(order_nos),
            "order_nos": order_nos,
            "title": title,
            "document_other_requirements": [
                requirement.model_dump(mode="json")
                for requirement in document_other_requirements
            ],
        }
        header = _attachment_subset_header(orders, snapshot)
        snapshot.update(
            goods_name=goods_name, items=[item.model_dump(mode="json") for item in filtered_items],
            mark_section=group_mark.model_dump(mode="json"),
        )
        single_group_drafts.append(
            draft.model_copy(
                update={
                    **header,
                    "document_number": document_number,
                    "supplier_name": supplier_name,
                    "goods_name": goods_name,
                    "groups": [group],
                    "items": filtered_items,
                    "title": title,
                    "color_quantity_note": group.color_quantity_note,
                    "mark_section": group_mark,
                    "document_other_requirements": document_other_requirements,
                    "snapshot": snapshot,
                }
            )
        )
    return single_group_drafts


def save_contract_attachment_draft(
    payload: ContractAttachmentDraftSaveRequest,
    *,
    session_factory: sessionmaker[Session],
    from_purchase_selection: bool = False,
    transaction: Session | None = None,
) -> ContractAttachmentDraftOutput:
    draft = payload.draft
    all_line_ids = _contract_attachment_draft_line_ids(draft.model_dump(mode="json"))
    if not all_line_ids or not draft.groups:
        raise PurchaseOrderValidationError("合同附页草稿至少需要一条采购明细行")
    now = payload.now or _timestamp()
    with (nullcontext(transaction) if transaction is not None else session_scope(session_factory)) as session:
        _validate_attachment_customer(session, draft)
        single_group_drafts = _contract_attachment_single_group_drafts(draft, session)
        if not single_group_drafts:
            raise PurchaseOrderValidationError("合同附页草稿至少需要一条采购明细行")
        if session.get(PurchaseOrderRecord, draft.purchase_order_id) is None:
            raise PurchaseOrderNotFoundError(f"采购订单 {draft.purchase_order_id} 不存在")
        _claim_contract_attachment_uploads(
            session,
            draft=draft,
            groups=draft.groups,
            require_all=True,
        )
        requested_record = session.get(ContractAttachmentDraftRecord, payload.draft_id) if payload.draft_id else None
        requested_record_used = False
        saved_records: list[ContractAttachmentDraftRecord] = []
        # The preview partitions unique purchase lines into disjoint groups.
        # New members of one group cannot overlap a later group in this selection.
        candidates = None
        if from_purchase_selection:
            line_id = PurchaseOrderLineRecord.id
            source_ids = set(session.scalars(
                select(line_id).where(line_id.in_(all_line_ids)).order_by(line_id).with_for_update()
            ))
            if source_ids != set(all_line_ids):
                raise PurchaseOrderNotFoundError("所选采购明细已变化，请重新读取")
            candidates = _editing_attachment_memberships(session)
            affected_ids = [r.id for r in candidates if source_ids.intersection(r.line_ids or [])]
            if affected_ids:
                model = ContractAttachmentDraftRecord
                candidates = list(session.scalars(
                    select(model).where(model.id.in_(affected_ids), model.status == "editing")
                    .order_by(model.id).with_for_update().execution_options(populate_existing=True)
                ))
            else:
                candidates = []
        for single_draft in single_group_drafts:
            line_ids = _contract_attachment_draft_line_ids(single_draft.model_dump(mode="json"))
            if not line_ids:
                continue
            draft_key = _contract_attachment_draft_key(None, line_ids=line_ids)
            record = session.scalar(
                select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.draft_key == draft_key)
            )
            if from_purchase_selection and record is not None and record.status == "editing":
                saved_records.append(record)
                continue
            if record is None and requested_record is not None and not requested_record_used:
                record = requested_record
                requested_record_used = True
            document_number = _contract_attachment_unique_document_number_for_line_set(
                session,
                single_draft,
                line_ids=line_ids,
                exclude_draft_id=record.id if record is not None else None,
            )
            single_draft = _contract_attachment_draft_with_document_number(single_draft, document_number)
            _remove_line_ids_from_other_editing_attachment_drafts(
                session,
                line_ids=line_ids,
                exclude_draft_id=record.id if record is not None else None,
                now=now,
                candidates=candidates,
            )
            single_draft = _draft_with_preserved_source_baselines(
                single_draft,
                existing_payload=record.draft_payload if record is not None else None,
            )
            directory_readded_at = _attachment_directory_readded_at_for_lines(session, line_ids=line_ids, now=now)
            single_draft = _draft_with_attachment_directory_readded_at(single_draft, directory_readded_at)
            single_draft = _draft_with_attachment_directory_entered_at(
                single_draft,
                existing_payload=record.draft_payload if record is not None else None,
                now=now,
            )
            draft_payload = single_draft.model_dump(mode="json")
            batch_name = (f"{single_draft.purchase_order_no} {single_draft.supplier_name}".strip()
                          if from_purchase_selection else _clean_text(payload.batch_name))
            if record is None:
                record = ContractAttachmentDraftRecord(
                    id=new_compact_id("contract-attachment-draft"),
                    draft_key=draft_key,
                    purchase_order_id=single_draft.purchase_order_id,
                    purchase_order_no=_fit_column_text(single_draft.purchase_order_no, 255) or "",
                    document_number=_fit_column_text(single_draft.document_number, 128) or "",
                    batch_name=_fit_column_text(batch_name, 255),
                    supplier_name=_fit_column_text(single_draft.supplier_name, 255) or "",
                    status="editing",
                    selected_directory_key=_fit_column_text(_clean_text(payload.selected_directory_key), 512),
                    line_ids=line_ids,
                    draft_payload=draft_payload,
                    generated_batch_id=None,
                    generated_file_id=None,
                    updated_by_account_id=_fit_column_text(payload.requested_by_account_id, 36),
                    created_at=now,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.draft_key = draft_key
                record.purchase_order_id = single_draft.purchase_order_id
                record.purchase_order_no = _fit_column_text(single_draft.purchase_order_no, 255) or ""
                record.document_number = _fit_column_text(single_draft.document_number, 128) or ""
                record.batch_name = _fit_column_text(batch_name, 255) or record.batch_name
                record.supplier_name = _fit_column_text(single_draft.supplier_name, 255) or ""
                record.status = "editing"
                record.selected_directory_key = _fit_column_text(_clean_text(payload.selected_directory_key), 512)
                record.line_ids = line_ids
                record.draft_payload = draft_payload
                record.updated_by_account_id = _fit_column_text(payload.requested_by_account_id, 36)
                record.updated_at = now
            if directory_readded_at:
                _clear_attachment_directory_deleted_marker_for_lines(session, line_ids=line_ids)
            saved_records.append(record)
        if (
            requested_record is not None
            and not requested_record_used
            and requested_record.status == "editing"
            and len(requested_record.draft_payload.get("groups") or []) > 1
        ):
            session.delete(requested_record)
        if not saved_records:
            raise PurchaseOrderValidationError("合同附页草稿至少需要一条采购明细行")
        session.flush()
        return _contract_attachment_draft_output(saved_records[0])


def _private_attachment_evidence(session, ids, values, *, record=False):
    """Remember only field fingerprints on verified source lines, never personal text."""
    from ..platform.models import AuditLogRecord
    from ..invoice_sync.snapshot import digest

    action = "attachment.private_fields.saved"
    fingerprints = {
        field: digest([field, value.strip() if isinstance(value, str) else value])
        for field, value in values.items()
        if field in SHARED_ATTACHMENT_FIELDS and value not in (None, "", [])
    }
    if record:
        for key in set(ids):
            session.add(AuditLogRecord(
                id=new_compact_id("private"), actor_account_id=session.info["actor_id"],
                action=action, object_type="purchase_order_line", object_id=key,
                correlation_id=new_compact_id("attachment"), created_at=_timestamp(),
                event_metadata=fingerprints,
            ))
        return
    prior = session.scalars(select(AuditLogRecord.event_metadata).where(
        AuditLogRecord.action == action, AuditLogRecord.object_type == "purchase_order_line",
        AuditLogRecord.object_id.in_(ids),
    ))
    return {field for saved in prior for field, key in fingerprints.items() if saved.get(field) == key}


def _publishable_category_fields(session, group, base):
    # Recompute provenance from the authorized order lines. Never trust client labels.
    ids = [line.line_id for line in group.lines]
    sources = list(session.scalars(select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(ids))))
    orders = _attachment_line_orders(session, ids)
    overrides = _product_overrides_by_product_id(session, product_ids=[r.product_id for r in sources])
    if not ids or len(sources) != len(set(ids)) or len(orders) != len(set(ids)):
        raise PurchaseOrderValidationError("无法核实附页来源，请刷新后重试")
    resolved = _shared_attachment_defaults_by_line_id(session, lines=sources,
        orders_by_id={v.id:v for v in orders.values()}, product_overrides=overrides)
    protected = {name for value in resolved.values() for name, field in value.as_dict().items()
                 if field["source"] not in ("category", "system_default")}
    protected.update(_private_attachment_evidence(session, ids, group.model_dump(mode="json")))
    # The same draft can be edited by a second account. Preserve its original field provenance too.
    def protect(baseline):
        for name, field in (baseline.get("field_sources") or {}).items():
            if isinstance(field, dict) and field.get("source") not in ("category", "system_default"):
                protected.add(name)
    protect(group.source_baseline or {})
    drafts = session.scalars(select(ContractAttachmentDraftRecord).where(
        ContractAttachmentDraftRecord.purchase_order_id.in_({r.purchase_order_id for r in sources})))
    for draft in drafts:
        for saved in draft.draft_payload.get("groups", []):
            if any(line.get("line_id") in ids for line in saved.get("lines", [])):
                protect(saved.get("source_baseline") or {})
    if not protected:
        return group
    clean = group.model_dump(mode="json")
    for name in protected.intersection(SHARED_ATTACHMENT_FIELDS):
        default = [] if name in ("packing_image_paths", "other_requirements") else (
            True if name == "show_color_quantity_note" else "")
        prior = getattr(base, name, None)
        clean[name] = prior if prior is not None else default
    return ContractAttachmentProductGroup.model_validate(clean)


def save_contract_attachment_category_defaults(
    payload: ContractAttachmentCategoryDefaultSaveRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentCategoryDefaultSaveResult:
    group = _contract_attachment_default_save_group(payload)
    category = _clean_text(group.product_category)
    if not category:
        raise PurchaseOrderValidationError("保存品类默认附页规则需要产品品类")
    updated_at = payload.now or _timestamp()
    with session_scope(session_factory) as session:
        _claim_contract_attachment_uploads(
            session,
            draft=payload.draft,
            groups=[group],
            additional_owners=[] if session.info.get("staff") else [("product_category", category)],
        )
        from ..products.standards import current
        from ..products.standard_images import bind
        base = current(session, category)
        if session.info.get("staff"):
            updated_at = _timestamp()
            group = _publishable_category_fields(session, group, base)
        record = _upsert_contract_attachment_category_default(
            session,
            category=category,
            group=group,
            show_purchase_contract_no_in_header=bool(payload.draft.show_purchase_contract_no_in_header),
            updated_at=updated_at,
            updated_by_account_id=payload.requested_by_account_id,
        )
        bind(session, record, payload.draft.durable_file_refs, [base])
    return ContractAttachmentCategoryDefaultSaveResult(
        group_id=group.group_id,
        product_ids=[],
        customer_key=None,
        updated_at=updated_at,
    )


def get_contract_attachment_category_default(
    payload: ContractAttachmentCategoryDefaultGetRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentCategoryDefaultGetResult:
    category = _clean_text(payload.category)
    if not category:
        raise PurchaseOrderValidationError("提取类别附页需要产品品类")
    with session_factory() as session:
        from ..products.standards import current
        record = current(session, category)
        if record is None:
            fallback = ContractAttachmentCategoryDefaultOutput(category=category, delivery_place=DEFAULT_DELIVERY_PLACE,
                color_quantity_note=CONTRACT_ATTACHMENT_COLOR_NOTE, packing_text=DEFAULT_PACKING_TEXT,
                quality_text=DEFAULT_QUALITY_TEXT, created_at="", updated_at="") if session.info.get("staff") else None
            return ContractAttachmentCategoryDefaultGetResult(category=category, found=False, default=fallback)
        return ContractAttachmentCategoryDefaultGetResult(
            category=category,
            found=True,
            default=_contract_attachment_category_default_output(record),
        )


def save_contract_attachment_product_defaults(
    payload: ContractAttachmentCategoryDefaultSaveRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentCategoryDefaultSaveResult:
    group = _contract_attachment_default_save_group(payload)
    product_ids = _contract_attachment_group_product_ids(group)
    updated_at = payload.now or _timestamp()
    with session_scope(session_factory) as session:
        _claim_contract_attachment_uploads(
            session,
            draft=payload.draft,
            groups=[group],
            additional_owners=[] if session.info.get("staff") else [("product", product_id) for product_id in product_ids],
        )
        _save_shared_attachment_defaults_for_products(session, product_ids=product_ids, group=group, updated_at=updated_at,
                                                     refs=payload.draft.durable_file_refs)
        if session.info.get("staff"):
            _private_attachment_evidence(session, [line.line_id for line in group.lines],
                                         group.model_dump(mode="json"), record=True)
    return ContractAttachmentCategoryDefaultSaveResult(
        group_id=group.group_id,
        product_ids=product_ids,
        customer_key=None,
        updated_at=updated_at,
    )


def _claim_contract_attachment_uploads(
    session: Session,
    *,
    draft: ContractAttachmentFromPurchaseOrderOutput,
    groups: list[ContractAttachmentProductGroup],
    additional_owners: list[tuple[str, str]] | None = None,
    require_all: bool = False,
) -> None:
    allowed_paths: set[str] = set()
    for group in groups:
        allowed_paths.update(group.packing_image_paths)
        allowed_paths.update(group.mark_image_paths)
        allowed_paths.update(group.side_mark_image_candidates)
        allowed_paths.update(
            path
            for path in [
                group.mark_image_path,
                group.side_mark_image_path,
                group.side_mark_image_selected,
            ]
            if path
        )
        for line in group.lines:
            allowed_paths.update(line.image_paths)
            if line.mark_image_path:
                allowed_paths.add(line.mark_image_path)
    matched_version_ids: set[str] = set()
    for reference in draft.durable_file_refs:
        if reference.logical_path not in allowed_paths:
            continue
        claimed = claim_confirmed_upload_reference(
            session,
            reference=reference,
            expected_owner_type="contract_attachment",
            expected_owner_ids={draft.purchase_order_id},
            allowed_upload_kinds={"contract_attachment_image"},
            allowed_owner_roles={"product_image", "packing_image", "mark_image", "side_mark_image"},
        )
        matched_version_ids.add(reference.version_id)
        for owner_type, owner_id in additional_owners or []:
            link_version(
                session,
                version_id=claimed.version.id,
                owner=FileOwner(
                    object_type=owner_type,
                    object_id=owner_id,
                    role=claimed.upload.owner_role,
                    link_key=claimed.upload.owner_link_key,
                ),
            )
    if require_all and len(matched_version_ids) != len(draft.durable_file_refs):
        raise PurchaseOrderValidationError(
            "合同附页上传文件引用必须对应当前草稿中的图片"
        )


def save_contract_attachment_customer_field_default(
    payload: ContractAttachmentCustomerFieldDefaultSaveRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentCustomerFieldDefaultSaveResult:
    product_id = _clean_text(payload.product_id)
    customer_key = _clean_text(payload.customer_key)
    field = _clean_text(payload.field)
    if not product_id:
        raise PurchaseOrderValidationError("存为本客户专属需要产品")
    if not customer_key:
        raise PurchaseOrderValidationError("存为本客户专属需要客户标识")
    if field not in CUSTOMER_FIELD_DEFAULT_FIELDS:
        raise PurchaseOrderValidationError("只能保存包装、品质或侧唛为本客户专属")
    updated_at = payload.now or _timestamp()
    with session_scope(session_factory) as session:
        if session.info.get("staff"):
            from fastapi import HTTPException
            from ..customers.models import Customer

            ids = set(payload.purchase_line_ids)
            rows = session.execute(
                select(PurchaseOrderLineRecord, PurchaseOrderRecord)
                .join(PurchaseOrderRecord, PurchaseOrderLineRecord.purchase_order_id == PurchaseOrderRecord.id)
                .where(PurchaseOrderLineRecord.id.in_(ids), PurchaseOrderLineRecord.product_id == product_id)
            ).all()
            if not ids or len(rows) != len(ids) or len({order.customer_id for _, order in rows}) != 1:
                raise HTTPException(403, "请按同一客户的采购明细保存专属字段")
            customer = session.get(Customer, rows[0][1].customer_id)
            if not customer or not customer.is_active:
                raise HTTPException(403, "无法核实采购客户")
            code = customer.muledger_customer_id
            if session.info["verify_customer"](code).get("customerId") != code:
                raise HTTPException(403, "无法核实采购客户")
            customer_key = customer.id
            updated_at = _timestamp()
        record = _get_or_create_attachment_default(
            session,
            product_id=product_id,
            customer_key=customer_key,
            updated_at=updated_at,
        )
        setattr(record, field, _clean_text(payload.value))
        if session.info.get("staff"):
            _private_attachment_evidence(session, ids, {field: getattr(record, field)}, record=True)
        record.override_fields = [
            field_name
            for field_name in SHARED_ATTACHMENT_FIELDS
            if field_name in {*(record.override_fields or []), field}
        ]
        record.updated_at = updated_at
    return ContractAttachmentCustomerFieldDefaultSaveResult(
        product_id=product_id,
        customer_key=customer_key,
        field=field,
        updated_at=updated_at,
    )


def list_contract_attachment_drafts(
    payload: ContractAttachmentDraftListRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentDraftListResult:
    with session_factory() as session:
        statement = select(ContractAttachmentDraftRecord).order_by(
            desc(ContractAttachmentDraftRecord.updated_at),
            ContractAttachmentDraftRecord.purchase_order_no,
        )
        if payload.purchase_order_id:
            statement = statement.where(ContractAttachmentDraftRecord.purchase_order_id == payload.purchase_order_id)
        if payload.status:
            statement = statement.where(ContractAttachmentDraftRecord.status == payload.status.strip())
        elif not payload.include_generated:
            statement = statement.where(ContractAttachmentDraftRecord.status == "editing")
        rows = session.scalars(statement).all()
        return ContractAttachmentDraftListResult(drafts=[_contract_attachment_draft_output(row) for row in rows])


def get_contract_attachment_draft(
    payload: ContractAttachmentDraftDetailRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentDraftOutput:
    with session_factory() as session:
        record = session.get(ContractAttachmentDraftRecord, payload.draft_id)
        if record is None:
            raise ContractAttachmentDraftNotFoundError(f"合同附页草稿不存在：{payload.draft_id}")
        result = _contract_attachment_draft_output(record)
    from mu_contract_api.modules.customers.mark_projections import attachment_draft
    return result.model_copy(update={"draft":attachment_draft(result.draft,session_factory=session_factory)})


_CONTRACT_ATTACHMENT_DIRECTORY_PROJECTION_WINDOW = 200


def _contract_attachment_generated_directory_projection_items(
    session: Session,
    *,
    payload: ContractAttachmentDirectoryPageRequest,
    status_filter: str,
) -> Iterator[ContractAttachmentDirectoryPageItem]:
    """Read generated directory rows as bounded database projection windows.

    Directory identities derive from the preserved generated snapshots. The
    selection pass batches legacy source facts per bounded window so search
    and sorting match the hydrated result. Full directory records and shipment
    facts are read only for the selected parent groups.
    """

    statement = (
        select(
            ContractAttachmentFileRecord.id,
            ContractAttachmentFileRecord.batch_id,
            ContractAttachmentFileRecord.purchase_order_id,
            ContractAttachmentFileRecord.document_number,
            ContractAttachmentFileRecord.file_name,
            ContractAttachmentFileRecord.created_at,
            ContractAttachmentFileRecord.snapshot,
            ContractAttachmentBatchRecord.batch_name,
            ContractAttachmentBatchRecord.purchase_order_no,
            ContractAttachmentBatchRecord.supplier_name,
            ContractAttachmentBatchRecord.status,
        )
        .join(
            ContractAttachmentBatchRecord,
            ContractAttachmentBatchRecord.id == ContractAttachmentFileRecord.batch_id,
        )
        .order_by(
            ContractAttachmentBatchRecord.created_at.desc(),
            ContractAttachmentBatchRecord.batch_name.asc(),
            ContractAttachmentFileRecord.created_at.desc(),
            ContractAttachmentFileRecord.file_name.asc(),
            ContractAttachmentFileRecord.id.asc(),
        )
    )
    if payload.purchase_order_id:
        statement = statement.where(
            ContractAttachmentFileRecord.purchase_order_id == payload.purchase_order_id
        )
    if payload.batch_name_contains:
        statement = statement.where(
            ContractAttachmentBatchRecord.batch_name.contains(payload.batch_name_contains.strip())
        )

    offset = 0
    while True:
        rows = session.execute(
            statement.offset(offset).limit(_CONTRACT_ATTACHMENT_DIRECTORY_PROJECTION_WINDOW)
        ).mappings().all()
        if not rows:
            break
        window_line_ids = _unique_texts(
            line_id for row in rows
            for line_id in _contract_attachment_snapshot_line_ids(row[ContractAttachmentFileRecord.snapshot] or {})
        )
        window_source_context = _contract_attachment_line_source_context(session, window_line_ids)
        for row in rows:
            file_record = _ContractAttachmentDirectoryFileProjection(
                id=str(row[ContractAttachmentFileRecord.id]),
                batch_id=str(row[ContractAttachmentFileRecord.batch_id]),
                purchase_order_id=str(row[ContractAttachmentFileRecord.purchase_order_id]),
                document_number=str(row[ContractAttachmentFileRecord.document_number] or ""),
                file_name=str(row[ContractAttachmentFileRecord.file_name] or ""),
                created_at=str(row[ContractAttachmentFileRecord.created_at] or ""),
                snapshot=(
                    row[ContractAttachmentFileRecord.snapshot]
                    if isinstance(row[ContractAttachmentFileRecord.snapshot], dict)
                    else {}
                ),
                batch_name=str(row[ContractAttachmentBatchRecord.batch_name] or ""),
                batch_purchase_order_no=str(row[ContractAttachmentBatchRecord.purchase_order_no] or ""),
                batch_supplier_name=str(row[ContractAttachmentBatchRecord.supplier_name] or ""),
                batch_status=str(row[ContractAttachmentBatchRecord.status] or ""),
            )
            batch = _ContractAttachmentDirectoryBatchProjection(
                id=file_record.batch_id,
                batch_name=file_record.batch_name,
                purchase_order_id=file_record.purchase_order_id,
                purchase_order_no=file_record.batch_purchase_order_no,
                supplier_name=file_record.batch_supplier_name,
                status=file_record.batch_status,
            )
            item = _contract_attachment_generated_directory_projection_item(
                session,
                file_record,
                batch=batch,
                line_source_context=window_source_context,
            )
            if status_filter and item.status != status_filter:
                continue
            yield item
        if len(rows) < _CONTRACT_ATTACHMENT_DIRECTORY_PROJECTION_WINDOW:
            break
        offset += len(rows)


def _contract_attachment_generated_directory_projection_item(
    session: Session,
    file_record: _ContractAttachmentDirectoryFileProjection,
    *,
    batch: _ContractAttachmentDirectoryBatchProjection,
    line_source_context: _ContractAttachmentLineSourceContext,
) -> ContractAttachmentDirectoryPageItem:
    summary = _contract_attachment_file_directory_summary(
        session,
        file_record,
        batch=batch,
        line_source_context=line_source_context,
    )
    file_status = _contract_attachment_file_status(file_record, batch)
    directory_key = _contract_attachment_directory_page_key("generated", file_record.id, summary)
    return ContractAttachmentDirectoryPageItem(
        kind="generated",
        id=f"generated:{file_record.id}",
        purchase_order_id=summary.purchase_order_id or batch.purchase_order_id,
        purchase_order_no=summary.purchase_order_no or batch.purchase_order_no,
        document_number=summary.document_number or file_record.document_number,
        batch_name=summary.batch_name or batch.batch_name,
        supplier_name=summary.supplier_name or batch.supplier_name,
        status=LINE_STATUS_INVALID if file_status == ATTACHMENT_STATUS_INVALID else "最新有效",
        created_at=file_record.created_at,
        updated_at=file_record.created_at,
        line_ids=_unique_texts(summary.line_ids),
        directory_key=directory_key,
        directory_summary=summary,
        batch_id=batch.id,
        file_id=file_record.id,
        file_name=file_record.file_name,
        shipment_statuses=[],
        shipment_delete_locked=False,
        shipment_delete_locked_reason=None,
    )


def _contract_attachment_draft_directory_projection_items(
    session: Session,
    *,
    payload: ContractAttachmentDirectoryPageRequest,
    status_filter: str,
) -> Iterator[ContractAttachmentDirectoryPageItem]:
    statement = select(
        ContractAttachmentDraftRecord.id,
        ContractAttachmentDraftRecord.purchase_order_id,
        ContractAttachmentDraftRecord.purchase_order_no,
        ContractAttachmentDraftRecord.document_number,
        ContractAttachmentDraftRecord.batch_name,
        ContractAttachmentDraftRecord.supplier_name,
        ContractAttachmentDraftRecord.status,
        ContractAttachmentDraftRecord.line_ids,
        ContractAttachmentDraftRecord.draft_payload,
        ContractAttachmentDraftRecord.created_at,
        ContractAttachmentDraftRecord.updated_at,
    ).order_by(
        ContractAttachmentDraftRecord.updated_at.desc(),
        ContractAttachmentDraftRecord.purchase_order_no.asc(),
        ContractAttachmentDraftRecord.id.asc(),
    )
    if payload.purchase_order_id:
        statement = statement.where(
            ContractAttachmentDraftRecord.purchase_order_id == payload.purchase_order_id
        )
    if payload.batch_name_contains:
        statement = statement.where(
            ContractAttachmentDraftRecord.batch_name.contains(payload.batch_name_contains.strip())
        )
    if status_filter:
        statement = statement.where(ContractAttachmentDraftRecord.status == status_filter)
    else:
        statement = statement.where(ContractAttachmentDraftRecord.status == "editing")

    offset = 0
    while True:
        rows = session.execute(
            statement.offset(offset).limit(_CONTRACT_ATTACHMENT_DIRECTORY_PROJECTION_WINDOW)
        ).mappings().all()
        if not rows:
            break
        window_line_ids = _unique_texts(
            line_id for row in rows for line_id in (row[ContractAttachmentDraftRecord.line_ids]
                or _contract_attachment_draft_line_ids(row[ContractAttachmentDraftRecord.draft_payload] or {}))
        )
        window_source_context = _contract_attachment_line_source_context(session, window_line_ids)
        for row in rows:
            draft_record = _ContractAttachmentDirectoryDraftProjection(
                id=str(row[ContractAttachmentDraftRecord.id]),
                purchase_order_id=str(row[ContractAttachmentDraftRecord.purchase_order_id]),
                purchase_order_no=str(row[ContractAttachmentDraftRecord.purchase_order_no] or ""),
                document_number=str(row[ContractAttachmentDraftRecord.document_number] or ""),
                batch_name=(
                    str(row[ContractAttachmentDraftRecord.batch_name])
                    if row[ContractAttachmentDraftRecord.batch_name] is not None
                    else None
                ),
                supplier_name=str(row[ContractAttachmentDraftRecord.supplier_name] or ""),
                status=str(row[ContractAttachmentDraftRecord.status] or ""),
                line_ids=_unique_texts(row[ContractAttachmentDraftRecord.line_ids] or []),
                draft_payload=(
                    row[ContractAttachmentDraftRecord.draft_payload]
                    if isinstance(row[ContractAttachmentDraftRecord.draft_payload], dict)
                    else {}
                ),
                created_at=str(row[ContractAttachmentDraftRecord.created_at] or ""),
                updated_at=str(row[ContractAttachmentDraftRecord.updated_at] or ""),
            )
            summary = _contract_attachment_draft_directory_summary(
                session,
                draft_record,
                line_source_context=window_source_context,
            )
            directory_key = _contract_attachment_directory_page_key("draft", draft_record.id, summary)
            yield ContractAttachmentDirectoryPageItem(
                kind="draft",
                id=f"draft:{draft_record.id}",
                purchase_order_id=summary.purchase_order_id or draft_record.purchase_order_id,
                purchase_order_no=summary.purchase_order_no or draft_record.purchase_order_no,
                document_number=summary.document_number or draft_record.document_number,
                batch_name=summary.batch_name or draft_record.batch_name,
                supplier_name=summary.supplier_name or draft_record.supplier_name,
                status=draft_record.status,
                created_at=draft_record.created_at,
                updated_at=draft_record.updated_at,
                line_ids=_unique_texts(summary.line_ids or draft_record.line_ids),
                directory_key=directory_key,
                directory_summary=summary,
                draft_id=draft_record.id,
            )
        if len(rows) < _CONTRACT_ATTACHMENT_DIRECTORY_PROJECTION_WINDOW:
            break
        offset += len(rows)


def _contract_attachment_directory_projection_candidate(
    item: ContractAttachmentDirectoryPageItem,
) -> _ContractAttachmentDirectoryProjectionCandidate:
    return _ContractAttachmentDirectoryProjectionCandidate(
        kind=item.kind,
        id=item.id,
        parent_key=_contract_attachment_directory_parent_key(item),
        line_ids=tuple(_unique_texts(item.line_ids)),
        status=item.status,
        display_status=_contract_attachment_directory_display_status(item),
        sort_key=_contract_attachment_directory_item_sort_key(item),
    )


def _contract_attachment_directory_projection_parent_groups(
    candidates: list[_ContractAttachmentDirectoryProjectionCandidate],
) -> list[_ContractAttachmentDirectoryProjectionParentGroup]:
    grouped: dict[str, list[_ContractAttachmentDirectoryProjectionCandidate]] = defaultdict(list)
    for candidate in candidates:
        grouped[candidate.parent_key].append(candidate)
    groups = [
        _ContractAttachmentDirectoryProjectionParentGroup(
            key=key,
            candidates=sorted(group_candidates, key=lambda candidate: candidate.sort_key),
        )
        for key, group_candidates in grouped.items()
    ]
    return sorted(groups, key=lambda group: group.candidates[0].sort_key if group.candidates else (0.0, "", 0, "", ""))


def _contract_attachment_directory_projection_parent_display_status(
    group: _ContractAttachmentDirectoryProjectionParentGroup,
) -> str:
    statuses = [candidate.display_status for candidate in group.candidates]
    if "待选择侧唛" in statuses:
        return "待选择侧唛"
    if statuses and all(status == "已生成" for status in statuses):
        return "已生成"
    if statuses and all(status == "待生成" for status in statuses):
        return "待生成"
    return "部分生成"


def _contract_attachment_directory_projection_page_summary(
    groups: list[_ContractAttachmentDirectoryProjectionParentGroup],
) -> ContractAttachmentDirectoryPageSummary:
    status_counts: dict[str, int] = {}
    generated_count = 0
    draft_count = 0
    for group in groups:
        display_status = _contract_attachment_directory_projection_parent_display_status(group)
        status_counts[display_status] = status_counts.get(display_status, 0) + 1
        if display_status == "已生成":
            generated_count += 1
        elif display_status == "待生成":
            draft_count += 1
    return ContractAttachmentDirectoryPageSummary(
        total=len(groups),
        generated_count=generated_count,
        draft_count=draft_count,
        status_counts=status_counts,
    )


def list_contract_attachment_directory_page(
    payload: ContractAttachmentDirectoryPageRequest,
    *,
    session_factory: sessionmaker[Session],
    master_search_marks=None,
) -> ContractAttachmentDirectoryPageResult:
    status_filter = (payload.status or "").strip()
    with session_factory() as session:
        # Candidate rows are read in database windows.  Only scalar columns
        # and the already-persisted directory snapshot are used to select
        # parent ORDER NO groups. Legacy source facts are batched per window;
        # full directory records and shipment facts are fetched for this page.
        projection_candidates: list[_ContractAttachmentDirectoryProjectionCandidate] = []
        generated_line_sets: list[set[str]] = []
        if payload.include_generated:
            for item in _contract_attachment_generated_directory_projection_items(
                session,
                payload=payload,
                status_filter=status_filter,
            ):
                candidate = _contract_attachment_directory_projection_candidate(item)
                if item.status != LINE_STATUS_INVALID:
                    generated_line_sets.append(set(candidate.line_ids))
                if _contract_attachment_directory_item_matches_filters(
                    item,
                    query=payload.query,
                    statuses=payload.statuses,
                    master_search_marks=master_search_marks,
                ):
                    projection_candidates.append(candidate)
        if payload.include_drafts:
            for item in _contract_attachment_draft_directory_projection_items(
                session,
                payload=payload,
                status_filter=status_filter,
            ):
                candidate = _contract_attachment_directory_projection_candidate(item)
                if any(set(candidate.line_ids).issubset(generated_line_ids) for generated_line_ids in generated_line_sets):
                    continue
                if _contract_attachment_directory_item_matches_filters(
                    item,
                    query=payload.query,
                    statuses=payload.statuses,
                    master_search_marks=master_search_marks,
                ):
                    projection_candidates.append(candidate)

        parent_groups = _contract_attachment_directory_projection_parent_groups(projection_candidates)
        start_index = _contract_attachment_directory_parent_cursor_start_index(parent_groups, payload.cursor)
    page_groups, next_cursor, has_more = cursor_page(
        parent_groups[start_index:],
        page_size=payload.limit,
        cursor_factory=lambda group: {"parent": group.key},
    )

    # Hydrate only the selected page.  Source/PI facts and shipment statuses
    # are fetched in batches, so the cost is bounded by page size rather than
    # by the total directory size.
    page_item_ids = [candidate.id for group in page_groups for candidate in group.candidates]
    with session_factory() as session:
        if page_item_ids:
            page_generated_ids = [
                item_id.removeprefix("generated:")
                for item_id in page_item_ids
                if item_id.startswith("generated:")
            ]
            page_draft_ids = [
                item_id.removeprefix("draft:")
                for item_id in page_item_ids
                if item_id.startswith("draft:")
            ]
            page_generated_rows = (
                session.execute(
                    select(ContractAttachmentFileRecord, ContractAttachmentBatchRecord)
                    .join(
                        ContractAttachmentBatchRecord,
                        ContractAttachmentBatchRecord.id == ContractAttachmentFileRecord.batch_id,
                    )
                    .where(ContractAttachmentFileRecord.id.in_(page_generated_ids))
                ).all()
                if page_generated_ids
                else []
            )
            page_draft_rows = (
                session.scalars(
                    select(ContractAttachmentDraftRecord).where(
                        ContractAttachmentDraftRecord.id.in_(page_draft_ids)
                    )
                ).all()
                if page_draft_ids
                else []
            )
            page_line_ids = _unique_texts(
                [
                    line_id
                    for file_record, _batch in page_generated_rows
                    for line_id in _contract_attachment_file_line_ids(file_record)
                ]
                + [line_id for draft_record in page_draft_rows for line_id in (draft_record.line_ids or [])]
            )
            page_source_context = _contract_attachment_line_source_context(session, page_line_ids)
            page_shipment_statuses = _contract_attachment_file_shipment_statuses_by_file_id(
                session,
                [file_record.id for file_record, _batch in page_generated_rows],
            )
            page_download_links = _contract_attachment_download_links(
                session, [file_record for file_record, _ in page_generated_rows],
            )
            hydrated_by_id: dict[str, ContractAttachmentDirectoryPageItem] = {}
            for file_record, batch in page_generated_rows:
                file_output = _batch_file_output(
                    session,
                    file_record,
                    batch=batch,
                    line_source_context=page_source_context,
                    shipment_statuses=page_shipment_statuses.get(file_record.id, []),
                )
                hydrated_by_id[f"generated:{file_record.id}"] = _generated_contract_attachment_directory_page_item(
                    batch,
                    file_output,
                    pdf_download_error=_contract_attachment_download_error(file_record, "pdf", page_download_links),
                    docx_download_error=_contract_attachment_download_error(file_record, "docx", page_download_links),
                )
            for draft_record in page_draft_rows:
                hydrated_by_id[f"draft:{draft_record.id}"] = _draft_contract_attachment_directory_page_item(
                    session,
                    draft_record,
                    line_source_context=page_source_context,
                )
            page_items = [
                hydrated_by_id[candidate.id]
                for group in page_groups
                for candidate in group.candidates
                if candidate.id in hydrated_by_id
            ]
        else:
            page_items = []
    return ContractAttachmentDirectoryPageResult(
        items=page_items,
        nextCursor=next_cursor,
        hasMore=has_more,
        summary=_contract_attachment_directory_projection_page_summary(parent_groups),
    )


def delete_contract_attachment_draft(
    payload: ContractAttachmentDraftDeleteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentDraftDeleteResult:
    with session_scope(session_factory) as session:
        record = session.get(ContractAttachmentDraftRecord, payload.draft_id)
        if record is None:
            raise ContractAttachmentDraftNotFoundError(f"合同附页草稿 {payload.draft_id} 不存在")
        session.delete(record)
        return ContractAttachmentDraftDeleteResult(deleted=True, draft_id=payload.draft_id)


def batch_delete_contract_attachment_directories(
    payload: ContractAttachmentBatchDeleteDirectoriesRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    recovery_days: int = 30,
) -> ContractAttachmentBatchDeleteDirectoriesResult:
    now = payload.now or _timestamp()
    file_ids = _unique_texts(payload.file_ids)
    draft_group_ids_by_draft_id: dict[str, set[str]] = defaultdict(set)
    for removal in payload.draft_group_removals:
        draft_id = _clean_text(removal.draft_id)
        if not draft_id:
            continue
        draft_group_ids_by_draft_id[draft_id].update(_unique_texts(removal.group_ids))

    deleted_file_ids: list[str] = []
    locked_file_ids: list[str] = []
    deleted_draft_ids: list[str] = []
    updated_draft_ids: list[str] = []
    affected_line_ids: list[str] = []
    deleted_shipment_rows = 0
    deleted_storage_files = 0
    fallback_purchase_order_id: str | None = None
    with session_scope(session_factory) as session:
        for file_id in file_ids:
            outcome = _delete_contract_attachment_file_in_session(
                session,
                file_id=file_id,
                storage=storage,
                now=now,
                skip_locked=True,
                recovery_days=recovery_days,
            )
            if outcome.locked:
                locked_file_ids.append(file_id)
                continue
            if outcome.deleted:
                deleted_file_ids.append(file_id)
                affected_line_ids.extend(outcome.affected_line_ids or [])
                deleted_shipment_rows += outcome.deleted_shipment_rows
                deleted_storage_files += outcome.deleted_storage_files
                fallback_purchase_order_id = fallback_purchase_order_id or outcome.fallback_purchase_order_id

        for draft_id, group_ids in draft_group_ids_by_draft_id.items():
            if not group_ids:
                continue
            record = session.get(ContractAttachmentDraftRecord, draft_id)
            if record is None:
                continue
            draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(record.draft_payload)
            removed_line_ids: list[str] = []
            for group in draft.groups:
                if group.group_id in group_ids:
                    for line in group.lines:
                        removed_line_ids.append(line.line_id)
            removed_line_ids = _unique_texts(removed_line_ids)
            if not removed_line_ids:
                continue
            affected_line_ids.extend(_unique_texts(record.line_ids or removed_line_ids))
            fallback_purchase_order_id = fallback_purchase_order_id or record.purchase_order_id
            _mark_attachment_directory_deleted_for_lines(session, line_ids=removed_line_ids, deleted_at=now)
            session.delete(record)
            deleted_draft_ids.append(draft_id)

        _recompute_pi_statuses_for_purchase_line_ids(
            session,
            affected_line_ids,
            fallback_purchase_order_id=fallback_purchase_order_id,
        )

    affected_line_ids = _unique_texts(affected_line_ids)
    return ContractAttachmentBatchDeleteDirectoriesResult(
        deleted_files=len(deleted_file_ids),
        deleted_file_ids=deleted_file_ids,
        deleted_drafts=len(deleted_draft_ids),
        deleted_draft_ids=deleted_draft_ids,
        updated_drafts=len(updated_draft_ids),
        updated_draft_ids=updated_draft_ids,
        locked_skipped=len(locked_file_ids),
        locked_file_ids=locked_file_ids,
        affected_line_ids=affected_line_ids,
        deleted_shipment_rows=deleted_shipment_rows,
        deleted_storage_files=deleted_storage_files,
    )


def refresh_contract_attachment_links(
    payload: ContractAttachmentRefreshLinksRequest,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None = None,
) -> ContractAttachmentRefreshLinksResult:
    now = payload.now or _timestamp()
    info = session_factory.kw.get("info", {})
    if info.get("staff"):
        now = _timestamp()
        payload = payload.model_copy(update={"requested_by_account_id": info["actor_id"]})
    target_draft_ids = _unique_texts([payload.draft_id])
    target_file_ids = _unique_texts([payload.file_id])
    target_batch_ids = _unique_texts([payload.batch_id])
    if not (target_draft_ids or target_file_ids or target_batch_ids):
        raise PurchaseOrderValidationError("刷新合同附页需要草稿、文件或批次 ID")

    refreshed_draft_ids: list[str] = []
    refreshed_file_ids: list[str] = []
    refreshed_batch_ids: list[str] = []
    stats = _ContractAttachmentRefreshStats()
    draft_outputs: list[ContractAttachmentDraftOutput] = []
    with session_scope(session_factory) as session:
        records_by_id: dict[str, ContractAttachmentDraftRecord] = {}
        for draft_id in target_draft_ids:
            record = session.get(ContractAttachmentDraftRecord, draft_id)
            if record is None:
                raise ContractAttachmentDraftNotFoundError(f"合同附页草稿 {draft_id} 不存在")
            records_by_id[record.id] = record

        for file_id in target_file_ids:
            file_record = session.get(ContractAttachmentFileRecord, file_id)
            if file_record is None:
                raise ContractAttachmentFileNotFoundError(f"合同附页文件 {file_id} 不存在")
            record = _get_or_create_contract_attachment_refresh_draft_for_file(
                session,
                file_record=file_record,
                now=now,
                updated_by_account_id=payload.requested_by_account_id,
            )
            records_by_id[record.id] = record
            refreshed_file_ids.append(file_id)

        for batch_id in target_batch_ids:
            batch = session.get(ContractAttachmentBatchRecord, batch_id)
            if batch is None:
                raise ContractAttachmentBatchNotFoundError(f"合同附页批次 {batch_id} 不存在")
            refreshed_batch_ids.append(batch_id)
            for file_record in session.scalars(
                select(ContractAttachmentFileRecord)
                .where(ContractAttachmentFileRecord.batch_id == batch_id)
                .order_by(ContractAttachmentFileRecord.created_at, ContractAttachmentFileRecord.file_name)
            ).all():
                record = _get_or_create_contract_attachment_refresh_draft_for_file(
                    session,
                    file_record=file_record,
                    now=now,
                    updated_by_account_id=payload.requested_by_account_id,
                )
                records_by_id[record.id] = record
                refreshed_file_ids.append(file_record.id)

        for record in records_by_id.values():
            draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(record.draft_payload)
            refreshed_draft, draft_stats = _contract_attachment_draft_with_refreshed_links(
                draft,
                session_factory=session_factory,
                mark_image_service=mark_image_service,
            )
            stats.add(draft_stats)
            record.draft_payload = refreshed_draft.model_dump(mode="json")
            record.status = "editing"
            record.line_ids = _contract_attachment_draft_line_ids(record.draft_payload)
            record.purchase_order_id = refreshed_draft.purchase_order_id
            record.purchase_order_no = _fit_column_text(refreshed_draft.purchase_order_no, 255) or ""
            record.document_number = _fit_column_text(refreshed_draft.document_number, 128) or ""
            record.supplier_name = _fit_column_text(refreshed_draft.supplier_name, 255) or ""
            record.updated_by_account_id = _fit_column_text(payload.requested_by_account_id, 36)
            record.updated_at = now
            refreshed_draft_ids.append(record.id)
        session.flush()
        draft_outputs = [_contract_attachment_draft_output(record) for record in records_by_id.values()]

    return ContractAttachmentRefreshLinksResult(
        drafts=draft_outputs,
        refreshed_draft_ids=_unique_texts(refreshed_draft_ids),
        refreshed_file_ids=_unique_texts(refreshed_file_ids),
        refreshed_batch_ids=_unique_texts(refreshed_batch_ids),
        updated_fields=stats.updated_fields,
        preserved_fields=stats.preserved_fields,
        updated_field_labels=stats.updated_field_labels,
        preserved_field_labels=stats.preserved_field_labels,
    )


def refresh_contract_attachment_purchase_contract_nos(
    payload: ContractAttachmentPurchaseContractNoRefreshRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentPurchaseContractNoRefreshResult:
    line_ids = _unique_texts(payload.line_ids)
    if not line_ids:
        raise PurchaseOrderValidationError("刷新采购合同号需要至少一条采购明细行")

    updated_line_ids: list[str] = []
    purchase_contract_no_by_order_no: dict[str, str] = {}
    purchase_contract_nos: list[str] = []
    with session_scope(session_factory) as session:
        line_records = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(line_ids))
        ).all()
        lines_by_id = {line.id: line for line in line_records}
        missing_line_ids = [line_id for line_id in line_ids if line_id not in lines_by_id]
        if missing_line_ids:
            raise PurchaseOrderValidationError(f"采购明细行不存在：{', '.join(missing_line_ids)}")

        orders_by_id: dict[str, PurchaseOrderRecord] = {}
        for order_id in {line.purchase_order_id for line in line_records}:
            order = session.get(PurchaseOrderRecord, order_id)
            if order is not None:
                orders_by_id[order.id] = order
        source_pis_by_id: dict[str, BusinessPiRecord] = {}
        for source_pi_id in {order.source_pi_id for order in orders_by_id.values() if order.source_pi_id}:
            source_pi = session.get(BusinessPiRecord, source_pi_id)
            if source_pi is not None:
                source_pis_by_id[source_pi.id] = source_pi

        for line_id in line_ids:
            line = lines_by_id[line_id]
            order = orders_by_id.get(line.purchase_order_id)
            order_no = _purchase_order_business_order_no(order) or _line_snapshot_text(line, "order_no", "orderNo")
            source_pi = source_pis_by_id.get(order.source_pi_id) if order is not None else None
            purchase_contract_no = _source_pi_purchase_contract_no(source_pi)
            if not purchase_contract_no:
                continue
            snapshot = dict(line.snapshot or {})
            if _clean_text(snapshot.get("purchase_contract_no")) != purchase_contract_no:
                snapshot["purchase_contract_no"] = purchase_contract_no
                line.snapshot = snapshot
                updated_line_ids.append(line.id)
            if order_no:
                purchase_contract_no_by_order_no.setdefault(order_no, purchase_contract_no)
            purchase_contract_nos.append(purchase_contract_no)

    return ContractAttachmentPurchaseContractNoRefreshResult(
        line_ids=line_ids,
        updated_line_ids=_unique_texts(updated_line_ids),
        purchase_contract_no_by_order_no=purchase_contract_no_by_order_no,
        purchase_contract_nos=_unique_texts(purchase_contract_nos),
    )


def _source_pi_purchase_contract_no(source_pi: BusinessPiRecord | None) -> str:
    return source_pi_purchase_contract_no(source_pi)


def _get_or_create_contract_attachment_refresh_draft_for_file(
    session: Session,
    *,
    file_record: ContractAttachmentFileRecord,
    now: str,
    updated_by_account_id: str | None,
) -> ContractAttachmentDraftRecord:
    draft_payload = (file_record.snapshot or {}).get("draft")
    if not isinstance(draft_payload, dict):
        raise PurchaseOrderValidationError("这个合同附页缺少可维护的草稿快照，请重新生成后再刷新。")
    draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(draft_payload)
    draft = _draft_with_attachment_directory_entered_at(
        draft,
        existing_payload=file_record.snapshot,
        now=file_record.created_at or now,
    )
    draft_payload = draft.model_dump(mode="json")
    line_ids = _contract_attachment_draft_line_ids(draft_payload)
    if not line_ids:
        raise PurchaseOrderValidationError("合同附页草稿至少需要一条采购明细行")
    record = session.scalar(
        select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.generated_file_id == file_record.id)
    )
    if record is None:
        draft_key = _contract_attachment_draft_key(None, line_ids=line_ids)
        record = session.scalar(
            select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.draft_key == draft_key)
        )
    batch = session.get(ContractAttachmentBatchRecord, file_record.batch_id)
    _remove_line_ids_from_other_editing_attachment_drafts(
        session,
        line_ids=line_ids,
        exclude_draft_id=record.id if record is not None else None,
        now=now,
    )
    if record is None:
        record = ContractAttachmentDraftRecord(
            id=new_compact_id("contract-attachment-draft"),
            draft_key=_contract_attachment_draft_key(None, line_ids=line_ids),
            purchase_order_id=draft.purchase_order_id,
            purchase_order_no=_fit_column_text(draft.purchase_order_no, 255) or "",
            document_number=_fit_column_text(draft.document_number, 128) or "",
            batch_name=_fit_column_text(batch.batch_name if batch is not None else "", 255),
            supplier_name=_fit_column_text(draft.supplier_name, 255) or "",
            status="editing",
            selected_directory_key=None,
            line_ids=line_ids,
            draft_payload=draft.model_dump(mode="json"),
            generated_batch_id=file_record.batch_id,
            generated_file_id=file_record.id,
            updated_by_account_id=_fit_column_text(updated_by_account_id, 36),
            created_at=now,
            updated_at=now,
        )
        session.add(record)
    else:
        record.generated_batch_id = file_record.batch_id
        record.generated_file_id = file_record.id
        if batch is not None:
            record.batch_name = _fit_column_text(batch.batch_name, 255)
    return record


def _contract_attachment_draft_key(
    explicit_key: str | None,
    *,
    line_ids: list[str],
) -> str:
    cleaned = _clean_text(explicit_key)
    if cleaned:
        if len(cleaned) <= 255:
            return cleaned
        digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:32]
        return f"explicit:{digest}"
    normalized_line_ids = sorted(_unique_texts(line_ids))
    digest = hashlib.sha256("\n".join(normalized_line_ids).encode("utf-8")).hexdigest()[:32]
    return f"lines:{len(normalized_line_ids)}:{digest}"


def _attachment_directory_readded_at_for_lines(
    session: Session,
    *,
    line_ids: list[str],
    now: str,
) -> str:
    normalized_line_ids = _unique_texts(line_ids)
    if not normalized_line_ids:
        return ""
    lines = session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
    ).all()
    return now if any(_snapshot_first_text(line.snapshot or {}, ATTACHMENT_DIRECTORY_DELETED_AT_KEY) for line in lines) else ""


def _draft_with_attachment_directory_readded_at(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    readded_at: str,
) -> ContractAttachmentFromPurchaseOrderOutput:
    snapshot = dict(draft.snapshot or {})
    effective_readded_at = str(readded_at or snapshot.get(ATTACHMENT_DIRECTORY_READDED_AT_KEY) or "").strip()
    if effective_readded_at:
        snapshot[ATTACHMENT_DIRECTORY_READDED_AT_KEY] = effective_readded_at
    else:
        snapshot.pop(ATTACHMENT_DIRECTORY_READDED_AT_KEY, None)
    return draft.model_copy(update={"snapshot": snapshot})


def _attachment_directory_entered_at_from_payload(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    snapshot = payload.get("snapshot")
    if isinstance(snapshot, dict):
        found = _summary_text(snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY))
        if found:
            return found
    found = _summary_text(payload.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY))
    if found:
        return found
    draft = payload.get("draft")
    if isinstance(draft, dict):
        return _attachment_directory_entered_at_from_payload(draft)
    return ""


def _draft_with_attachment_directory_entered_at(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    existing_payload: object,
    now: str,
) -> ContractAttachmentFromPurchaseOrderOutput:
    snapshot = dict(draft.snapshot or {})
    entered_at = (
        _attachment_directory_entered_at_from_payload(existing_payload)
        or _summary_text(snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY))
        or _summary_text(now)
    )
    if entered_at:
        snapshot[ATTACHMENT_DIRECTORY_ENTERED_AT_KEY] = entered_at
    return draft.model_copy(update={"snapshot": snapshot})


def _mark_attachment_directory_deleted_for_lines(
    session: Session,
    *,
    line_ids: list[str],
    deleted_at: str,
) -> None:
    normalized_line_ids = _unique_texts(line_ids)
    if not normalized_line_ids:
        return
    for line in session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
    ).all():
        snapshot = dict(line.snapshot or {})
        snapshot[ATTACHMENT_DIRECTORY_DELETED_AT_KEY] = deleted_at
        line.snapshot = snapshot


def _clear_attachment_directory_deleted_marker_for_lines(
    session: Session,
    *,
    line_ids: list[str],
) -> None:
    normalized_line_ids = _unique_texts(line_ids)
    if not normalized_line_ids:
        return
    for line in session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
    ).all():
        snapshot = dict(line.snapshot or {})
        if ATTACHMENT_DIRECTORY_DELETED_AT_KEY in snapshot:
            snapshot.pop(ATTACHMENT_DIRECTORY_DELETED_AT_KEY, None)
            line.snapshot = snapshot


def _contract_attachment_draft_output(record: ContractAttachmentDraftRecord) -> ContractAttachmentDraftOutput:
    return ContractAttachmentDraftOutput(
        draft_id=record.id,
        draft_key=record.draft_key,
        purchase_order_id=record.purchase_order_id,
        purchase_order_no=record.purchase_order_no,
        document_number=record.document_number,
        batch_name=record.batch_name,
        supplier_name=record.supplier_name,
        status=record.status,
        selected_directory_key=record.selected_directory_key,
        line_ids=_unique_texts(record.line_ids or []),
        draft=ContractAttachmentFromPurchaseOrderOutput.model_validate(record.draft_payload),
        generated_batch_id=record.generated_batch_id,
        generated_file_id=record.generated_file_id,
        updated_by_account_id=record.updated_by_account_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


_ATTACHMENT_DOWNLOAD_MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _contract_attachment_owner_id(purchase_order_id: str, document_number: str) -> str:
    return hashlib.sha256(f"{purchase_order_id}\0{document_number}".encode("utf-8")).hexdigest()


def _contract_attachment_download_links(
    session: Session, records: list[ContractAttachmentFileRecord],
) -> set[tuple[str, str, str, str]]:
    version_ids = {
        version_id for record in records
        for version_id in (record.version_id, record.docx_version_id) if version_id
    }
    if not version_ids:
        return set()
    link = StorageObjectLinkRecord
    version = StorageFileVersionRecord
    rows = session.execute(
        select(link.owner_id, link.role, link.storage_object_id, link.version_id)
        .join(version, (version.id == link.version_id) & (version.storage_object_id == link.storage_object_id))
        .where(
            version.id.in_(version_ids), version.status == "confirmed",
            link.owner_type == "contract_attachment", link.deleted_at.is_(None),
            or_(
                (link.role == "pdf") & (version.content_type == _ATTACHMENT_DOWNLOAD_MIME_TYPES["pdf"]),
                (link.role == "docx") & (version.content_type == _ATTACHMENT_DOWNLOAD_MIME_TYPES["docx"]),
            ),
        )
    )
    return {tuple(row) for row in rows}


def _contract_attachment_download_error(
    record: ContractAttachmentFileRecord, role: str, links: set[tuple[str, str, str, str]],
) -> str | None:
    if role == "pdf":
        object_id, version_id = record.storage_object_id, record.version_id
    else:
        object_id, version_id = record.docx_storage_object_id, record.docx_version_id
    if not object_id and not version_id:
        return None  # Historical records without either reference retain the legacy download.
    owner_id = _contract_attachment_owner_id(record.purchase_order_id, record.document_number)
    if (owner_id, role, object_id, version_id) in links:
        return None

    # The fixed-width column can hold a shortened number. Generation linked the
    # full number from this file's frozen draft before persisting that column.
    draft = (record.snapshot or {}).get("draft")
    if isinstance(draft, dict):
        original_number = draft.get("document_number")
        if (
            isinstance(original_number, str) and len(original_number) > 128
            and draft.get("purchase_order_id") == record.purchase_order_id
            and _fit_column_text(original_number, 128) == record.document_number
        ):
            original_owner_id = _contract_attachment_owner_id(record.purchase_order_id, original_number)
            if (original_owner_id, role, object_id, version_id) in links:
                return None
    label = "PDF" if role == "pdf" else "Word"
    return f"合同附页 {label} 的正式版本无效或已撤销，请刷新目录后重试"


def _require_contract_attachment_download_version(
    session: Session, record: ContractAttachmentFileRecord, role: str,
) -> None:
    error = _contract_attachment_download_error(record, role, _contract_attachment_download_links(session, [record]))
    if error:
        raise FileVersionAccessDenied(error)


def _generated_contract_attachment_directory_page_item(
    batch: ContractAttachmentBatchRecord,
    file_output: ContractAttachmentBatchFileOutput,
    *,
    pdf_download_error: str | None,
    docx_download_error: str | None,
) -> ContractAttachmentDirectoryPageItem:
    summary = file_output.directory_summary
    directory_key = _contract_attachment_directory_page_key("generated", file_output.file_id, summary)
    return ContractAttachmentDirectoryPageItem(
        kind="generated",
        id=f"generated:{file_output.file_id}",
        purchase_order_id=summary.purchase_order_id or batch.purchase_order_id,
        purchase_order_no=summary.purchase_order_no or batch.purchase_order_no,
        document_number=summary.document_number or file_output.document_number,
        batch_name=summary.batch_name or batch.batch_name,
        supplier_name=summary.supplier_name or batch.supplier_name,
        status=file_output.status,
        created_at=file_output.created_at,
        updated_at=file_output.created_at,
        line_ids=_unique_texts(summary.line_ids),
        directory_key=directory_key,
        directory_summary=summary,
        batch_id=batch.id,
        file_id=file_output.file_id,
        file_name=file_output.file_name,
        storage_object_id=file_output.storage_object_id if not pdf_download_error else None,
        version_id=file_output.version_id if not pdf_download_error else None,
        docx_storage_object_id=file_output.docx_storage_object_id if not docx_download_error else None,
        docx_version_id=file_output.docx_version_id if not docx_download_error else None,
        pdf_download_error=pdf_download_error,
        docx_download_error=docx_download_error,
        shipment_statuses=file_output.shipment_statuses,
        shipment_delete_locked=file_output.shipment_delete_locked,
        shipment_delete_locked_reason=file_output.shipment_delete_locked_reason,
    )


def _draft_contract_attachment_directory_page_item(
    session: Session,
    record: ContractAttachmentDraftRecord,
    *,
    line_source_context: _ContractAttachmentLineSourceContext | None = None,
) -> ContractAttachmentDirectoryPageItem:
    summary = _contract_attachment_draft_directory_summary(
        session,
        record,
        line_source_context=line_source_context,
    )
    directory_key = _contract_attachment_directory_page_key("draft", record.id, summary)
    return ContractAttachmentDirectoryPageItem(
        kind="draft",
        id=f"draft:{record.id}",
        purchase_order_id=summary.purchase_order_id or record.purchase_order_id,
        purchase_order_no=summary.purchase_order_no or record.purchase_order_no,
        document_number=summary.document_number or record.document_number,
        batch_name=summary.batch_name or record.batch_name,
        supplier_name=summary.supplier_name or record.supplier_name,
        status=record.status,
        created_at=record.created_at,
        updated_at=record.updated_at,
        line_ids=_unique_texts(summary.line_ids or record.line_ids or []),
        directory_key=directory_key,
        directory_summary=summary,
        draft_id=record.id,
    )


def _contract_attachment_draft_directory_summary(
    session: Session,
    record: ContractAttachmentDraftRecord,
    *,
    line_source_context: _ContractAttachmentLineSourceContext | None = None,
) -> ContractAttachmentDirectorySummary:
    draft = record.draft_payload if isinstance(record.draft_payload, dict) else {}
    draft_snapshot = draft.get("snapshot") if isinstance(draft.get("snapshot"), dict) else {}
    groups = [group for group in draft.get("groups", []) if isinstance(group, dict)]
    lines = [
        line
        for group in groups
        for line in (group.get("lines") if isinstance(group.get("lines"), list) else [])
        if isinstance(line, dict)
    ]
    line_ids = _unique_texts(record.line_ids or [])
    if not line_ids:
        line_ids = _unique_texts(str(line.get("line_id") or "").strip() for line in lines)
    line_source_context = line_source_context or _contract_attachment_line_source_context(session, line_ids)
    first_line_created_at = _contract_attachment_first_line_created_at(line_source_context)
    group_ids = _unique_texts(str(group.get("group_id") or "").strip() for group in groups)
    order_nos = _unique_texts(str(line.get("order_no") or "").strip() for line in lines)
    if not order_nos:
        raw_order_nos = draft_snapshot.get("order_nos")
        if isinstance(raw_order_nos, list):
            order_nos = _unique_texts(str(value or "").strip() for value in raw_order_nos)
    if not order_nos:
        order_nos = _unique_texts(
            [
                _summary_text(draft_snapshot.get("order_no")),
                _summary_text(draft.get("purchase_order_no")),
                record.purchase_order_no,
            ]
        )
    factories = _unique_texts(_summary_text(group.get("factory")) for group in groups)
    categories = _unique_texts(_summary_text(group.get("product_category")) for group in groups)
    product_names = _unique_texts(_summary_text(group.get("product_name")) for group in groups)
    has_uncategorized_category = any(not _summary_text(group.get("product_category")) for group in groups)
    mark_texts = _unique_texts(_summary_text(group.get("mark_text")) for group in groups)
    mark_image_paths = _unique_texts(
        path
        for group in groups
        for path in (
            _summary_text_list(group.get("mark_image_paths"))
            or [_summary_text(group.get("mark_image_path"))]
        )
    )
    side_mark_candidates = _unique_texts(
        candidate
        for group in groups
        for candidate in _summary_text_list(group.get("side_mark_candidates"))
    )
    side_mark_image_candidates = _unique_texts(
        candidate
        for group in groups
        for candidate in _summary_text_list(group.get("side_mark_image_candidates"))
    )
    side_mark_selected = next(
        (_summary_text(group.get("side_mark_selected")) for group in groups if _summary_text(group.get("side_mark_selected"))),
        "",
    )
    side_mark_image_selected = next(
        (
            _summary_text(group.get("side_mark_image_selected"))
            for group in groups
            if _summary_text(group.get("side_mark_image_selected"))
        ),
        "",
    )
    source_pi_sequences = _contract_attachment_source_pi_sequences(
        line_source_context,
        line_ids=line_ids,
        snapshot_lines=lines,
    )
    purchase_contract_nos = _contract_attachment_summary_purchase_contract_nos(
        line_source_context,
        line_ids=line_ids,
        snapshot_lines=lines,
    )
    entered_at = _summary_text(draft_snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY)) or record.created_at
    readded_at = _summary_text(draft_snapshot.get(ATTACHMENT_DIRECTORY_READDED_AT_KEY))
    supplier_name = _summary_text(draft.get("supplier_name")) or record.supplier_name
    goods_name = _summary_text(draft.get("goods_name")) or " / ".join(product_names)
    return ContractAttachmentDirectorySummary(
        purchase_order_id=_summary_text(draft.get("purchase_order_id")) or record.purchase_order_id,
        purchase_order_no=_summary_text(draft.get("purchase_order_no")) or record.purchase_order_no,
        document_number=_summary_text(draft.get("document_number")) or record.document_number,
        entered_at=entered_at,
        first_line_created_at=first_line_created_at,
        supplier_name=supplier_name,
        batch_name=record.batch_name or "",
        factory=" / ".join(factories) or supplier_name,
        order_nos=order_nos,
        purchase_contract_nos=purchase_contract_nos,
        product_category=" / ".join(categories) or ("未分类" if has_uncategorized_category else ""),
        has_uncategorized_category=has_uncategorized_category,
        goods_name=goods_name,
        mark_text="多个" if len(mark_texts) > 1 else (mark_texts[0] if mark_texts else ""),
        mark_image_path=mark_image_paths[0] if mark_image_paths else "",
        mark_image_paths=mark_image_paths,
        group_count=len(groups),
        line_count=len(line_ids) if line_ids else len(lines),
        group_ids=group_ids,
        line_ids=line_ids,
        source_pi_sequences=source_pi_sequences,
        readded_at=readded_at,
        side_mark_candidates=side_mark_candidates,
        side_mark_selected=side_mark_selected,
        side_mark_image_candidates=side_mark_image_candidates,
        side_mark_image_selected=side_mark_image_selected,
    )


def _contract_attachment_directory_page_key(
    kind: str,
    record_id: str,
    summary: ContractAttachmentDirectorySummary,
) -> str:
    factory = _summary_text(summary.factory) or "供应商"
    category = _summary_text(summary.product_category)
    return f"{factory}::{category}::{kind}:{record_id}"


def _contract_attachment_directory_item_matches_filters(
    item: ContractAttachmentDirectoryPageItem,
    *,
    query: str | None,
    statuses: list[str] | None,
    master_search_marks=None,
) -> bool:
    status_filters = _status_filter_set(statuses)
    display_status = _contract_attachment_directory_display_status(item)
    if status_filters and item.status not in status_filters and display_status not in status_filters:
        return False
    search_tokens = _normalize_search_text(query).split()
    if not search_tokens:
        return True
    summary = item.directory_summary
    mark_text = summary.mark_text
    if master_search_marks is not None:
        bindings, values = master_search_marks
        mark_text = "\n".join(dict.fromkeys(values.get(bindings.get(identity), "") for identity in (item.line_ids or [item.purchase_order_id])))
    search_text = _normalize_search_text(
        "\n".join(
            [
                item.purchase_order_id,
                item.purchase_order_no,
                item.document_number,
                item.supplier_name,
                item.status,
                display_status,
                item.created_at,
                item.updated_at,
                item.file_name or "",
                summary.purchase_order_id,
                summary.purchase_order_no,
                summary.document_number,
                summary.entered_at,
                summary.first_line_created_at,
                summary.supplier_name,
                summary.factory,
                " ".join(summary.order_nos),
                " ".join(summary.purchase_contract_nos),
                summary.product_category,
                summary.goods_name,
                mark_text,
                " ".join(summary.line_ids),
            ]
        )
    )
    return all(token in search_text for token in search_tokens)


def _contract_attachment_directory_display_status(item: ContractAttachmentDirectoryPageItem) -> str:
    summary = item.directory_summary
    side_mark_unselected = (
        len(_unique_texts(summary.side_mark_candidates)) > 1 and not _summary_text(summary.side_mark_selected)
    ) or (
        len(_unique_texts(summary.side_mark_image_candidates)) > 1
        and not _summary_text(summary.side_mark_image_selected)
    )
    if side_mark_unselected:
        return "待选择侧唛"
    return "已生成" if item.kind == "generated" else "待生成"


def _contract_attachment_directory_visible_items(
    items: list[ContractAttachmentDirectoryPageItem],
) -> list[ContractAttachmentDirectoryPageItem]:
    generated_line_sets = [
        set(item.line_ids)
        for item in items
        if item.kind == "generated" and item.status != LINE_STATUS_INVALID
    ]
    if not generated_line_sets:
        return items

    return [
        item
        for item in items
        if item.kind != "draft"
        or not any(set(item.line_ids).issubset(generated_line_ids) for generated_line_ids in generated_line_sets)
    ]


def _sort_contract_attachment_directory_page_items(
    items: list[ContractAttachmentDirectoryPageItem],
) -> list[ContractAttachmentDirectoryPageItem]:
    return sorted(items, key=_contract_attachment_directory_item_sort_key)


def _contract_attachment_directory_item_sort_key(
    item: ContractAttachmentDirectoryPageItem,
) -> tuple[float, str, int, str, str]:
    summary = item.directory_summary
    return (
        -_timestamp_sort_value(summary.entered_at or summary.first_line_created_at or item.created_at),
        (summary.order_nos or [item.purchase_order_no or ""])[0],
        _contract_attachment_directory_sequence_sort_value(summary),
        _contract_attachment_directory_line_sort_key(summary),
        item.id,
    )


def _contract_attachment_directory_parent_groups(
    items: list[ContractAttachmentDirectoryPageItem],
) -> list[_ContractAttachmentDirectoryParentGroup]:
    groups: dict[str, list[ContractAttachmentDirectoryPageItem]] = {}
    for item in items:
        key = _contract_attachment_directory_parent_key(item)
        groups.setdefault(key, []).append(item)
    return [
        _ContractAttachmentDirectoryParentGroup(key=key, items=group_items)
        for key, group_items in groups.items()
    ]


def _contract_attachment_directory_parent_key(item: ContractAttachmentDirectoryPageItem) -> str:
    order_no = "/".join(_unique_texts(item.directory_summary.order_nos))
    return _summary_text(order_no) or item.purchase_order_no or item.id


def _contract_attachment_directory_sequence_sort_value(summary: ContractAttachmentDirectorySummary) -> int:
    values = [_sequence_sort_value(int(value or 0)) for value in summary.source_pi_sequences]
    return min(values) if values else 1_000_000


def _contract_attachment_directory_line_sort_key(summary: ContractAttachmentDirectorySummary) -> str:
    return "\n".join(sorted(_unique_texts(summary.line_ids)))


def _contract_attachment_directory_parent_cursor_start_index(
    groups: list[_ContractAttachmentDirectoryParentGroup],
    cursor: str | None,
) -> int:
    marker = decode_cursor(cursor).get("parent", "")
    if not marker:
        return 0
    for index, group in enumerate(groups):
        if group.key == marker:
            return index + 1
    return 0


def _contract_attachment_directory_page_summary(
    groups: list[_ContractAttachmentDirectoryParentGroup],
) -> ContractAttachmentDirectoryPageSummary:
    status_counts: dict[str, int] = {}
    generated_count = 0
    draft_count = 0
    for group in groups:
        display_status = _contract_attachment_directory_parent_display_status(group.items)
        status_counts[display_status] = status_counts.get(display_status, 0) + 1
        if display_status == "已生成":
            generated_count += 1
        elif display_status == "待生成":
            draft_count += 1
    return ContractAttachmentDirectoryPageSummary(
        total=len(groups),
        generated_count=generated_count,
        draft_count=draft_count,
        status_counts=status_counts,
    )


def _contract_attachment_directory_parent_display_status(
    items: list[ContractAttachmentDirectoryPageItem],
) -> str:
    statuses = [_contract_attachment_directory_display_status(item) for item in items]
    if any(status == "待选择侧唛" for status in statuses):
        return "待选择侧唛"
    if statuses and all(status == "已生成" for status in statuses):
        return "已生成"
    if statuses and all(status == "待生成" for status in statuses):
        return "待生成"
    return "部分生成"


def list_contract_attachment_batches(
    payload: ContractAttachmentBatchListRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentBatchListResult:
    with session_factory() as session:
        statement = select(ContractAttachmentBatchRecord).order_by(
            ContractAttachmentBatchRecord.created_at.desc(),
            ContractAttachmentBatchRecord.batch_name,
        )
        if payload.purchase_order_id:
            statement = statement.where(ContractAttachmentBatchRecord.purchase_order_id == payload.purchase_order_id)
        if payload.batch_name_contains:
            statement = statement.where(
                ContractAttachmentBatchRecord.batch_name.contains(payload.batch_name_contains.strip())
            )
        records = session.scalars(statement).all()
        return ContractAttachmentBatchListResult(batches=[_batch_output(session, record) for record in records])


def update_contract_attachment_batch(
    payload: ContractAttachmentBatchUpdateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentBatchOutput:
    with session_scope(session_factory) as session:
        record = session.get(ContractAttachmentBatchRecord, payload.batch_id)
        if record is None:
            raise ContractAttachmentBatchNotFoundError(f"合同附页批次 {payload.batch_id} 不存在")
        if payload.batch_name is not None:
            batch_name = payload.batch_name.strip()
            if not batch_name:
                raise PurchaseOrderValidationError("批次名称不能为空")
            batch_name_column = _fit_column_text(batch_name, 255) or ""
            duplicate = session.scalar(
                select(ContractAttachmentBatchRecord).where(
                    ContractAttachmentBatchRecord.batch_name == batch_name_column,
                    ContractAttachmentBatchRecord.id != payload.batch_id,
                )
            )
            if duplicate is not None:
                raise ContractAttachmentBatchConflictError("合同附页批次名已存在")
            record.batch_name = batch_name_column
        if payload.supplier_name is not None:
            supplier_name = payload.supplier_name.strip()
            if not supplier_name:
                raise PurchaseOrderValidationError("供应商不能为空")
            record.supplier_name = _fit_column_text(supplier_name, 255) or ""
            record.snapshot = {**(record.snapshot or {}), "supplier_name": supplier_name}
        if payload.is_collapsed is not None:
            record.is_collapsed = payload.is_collapsed
        record.updated_at = _timestamp()
        return _batch_output(session, record)


def download_contract_attachment_file(
    payload: ContractAttachmentDownloadFileRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
) -> ContractAttachmentDownloadResult:
    with session_factory() as session:
        record = session.get(ContractAttachmentFileRecord, payload.file_id)
        if record is None:
            raise ContractAttachmentFileNotFoundError(f"合同附页文件 {payload.file_id} 不存在")
        _require_contract_attachment_download_version(session, record, "pdf")
        content = _read_contract_attachment_content(
            session,
            record,
            storage=storage,
            file_service=file_service,
        )
    return ContractAttachmentDownloadResult(
        file_name=_contract_attachment_download_file_name(record),
        mime_type=record.mime_type,
        content_base64=base64.b64encode(content).decode("ascii"),
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
        storage_object_id=record.storage_object_id,
        version_id=record.version_id,
    )


def _contract_attachment_docx_download_file_name(file_name: str) -> str:
    cleaned = file_name.strip() or "合同附页.pdf"
    if cleaned.lower().endswith(".docx"):
        return cleaned
    if cleaned.lower().endswith(".pdf"):
        return f"{cleaned[:-4]}.docx"
    return f"{cleaned}.docx"


def download_contract_attachment_file_docx(
    payload: ContractAttachmentDownloadFileRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    project_root,
    file_service: DurableFileService | None = None,
    mark_image_service: MarkImageService | None = None,
    configured_default_customer_address: str = "",
) -> ContractAttachmentDownloadResult:
    with session_factory() as session:
        record = session.get(ContractAttachmentFileRecord, payload.file_id)
        if record is None:
            raise ContractAttachmentFileNotFoundError(f"合同附页文件 {payload.file_id} 不存在")
        _require_contract_attachment_download_version(session, record, "docx")
        if file_service is not None and record.docx_version_id:
            version = session.get(StorageFileVersionRecord, record.docx_version_id)
            if version is None or version.status != "confirmed":
                raise ContractAttachmentFileNotFoundError("合同附页 Word 正式版本不存在")
            with file_service.open_verified(session, version.id) as source:
                content = source.read()
            return ContractAttachmentDownloadResult(
                file_name=_contract_attachment_docx_download_file_name(_contract_attachment_download_file_name(record)),
                mime_type=(
                    version.content_type
                    or "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
                content_base64=base64.b64encode(content).decode("ascii"),
                file_size=version.byte_size,
                file_hash=version.sha256,
                storage_object_id=version.storage_object_id,
                version_id=version.id,
            )
        file_snapshot = record.snapshot or {}
        draft_payload = file_snapshot.get("draft")
        if not isinstance(draft_payload, dict):
            raise PurchaseOrderValidationError("这个合同附页缺少可下载 Word 的草稿，请从采购订单重新生成。")
        draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(draft_payload)
        image_profile = _contract_attachment_document_image_profile_from_snapshot(file_snapshot)
        file_name = _contract_attachment_docx_download_file_name(_contract_attachment_download_file_name(record))

    image_processor = DocumentImageProcessor(storage=storage) if image_profile is not None else None
    rendered = render_real_contract_attachment_docx(
        draft,
        project_root=project_root,
        storage_root=storage.root,
        mark_png_renderer=(mark_image_service.render_png_bytes if mark_image_service is not None else None),
        header_footer=_contract_attachment_header_footer_config(
            draft,
            session_factory=session_factory,
            configured_default_customer_address=configured_default_customer_address,
        ),
        image_processor=image_processor,
        image_profile=image_profile,
    )
    return ContractAttachmentDownloadResult(
        file_name=file_name,
        mime_type=rendered.mime_type,
        content_base64=base64.b64encode(rendered.content).decode("ascii"),
        file_size=rendered.file_size,
        file_hash=rendered.file_hash,
    )


def get_contract_attachment_file_snapshot(
    payload: ContractAttachmentDownloadFileRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentFileSnapshotResult:
    with session_factory() as session:
        record = session.get(ContractAttachmentFileRecord, payload.file_id)
        if record is None:
            raise ContractAttachmentFileNotFoundError(f"合同附页文件 {payload.file_id} 不存在")
        result = ContractAttachmentFileSnapshotResult(file_id=record.id, snapshot=deepcopy(record.snapshot or {}))
    if isinstance(result.snapshot.get("draft"), dict):
        from mu_contract_api.modules.customers.mark_projections import attachment_draft
        draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(result.snapshot["draft"])
        result.snapshot["draft"] = attachment_draft(draft,session_factory=session_factory).model_dump(mode="json")
    return result


def preview_contract_attachment_file_pdf(
    payload: ContractAttachmentDownloadFileRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    pdf_runner: OfficePdfRunner | None = None,
) -> ContractAttachmentDownloadResult:
    with session_factory() as session:
        record = session.get(ContractAttachmentFileRecord, payload.file_id)
        if record is None:
            raise ContractAttachmentFileNotFoundError(f"合同附页文件 {payload.file_id} 不存在")
        _require_contract_attachment_download_version(session, record, "pdf")
        content = _read_contract_attachment_content(
            session,
            record,
            storage=storage,
            file_service=file_service,
        )
    if record.mime_type == "application/pdf" or record.file_name.lower().endswith(".pdf"):
        return ContractAttachmentDownloadResult(
            file_name=record.file_name,
            mime_type=record.mime_type,
            content_base64=base64.b64encode(content).decode("ascii"),
            file_size=len(content),
            file_hash=hashlib.sha256(content).hexdigest(),
        )
    rendered = convert_office_document_to_pdf(
        file_name=record.file_name,
        content=content,
        runner=pdf_runner,
    )
    return ContractAttachmentDownloadResult(
        file_name=rendered.file_name,
        mime_type=rendered.mime_type,
        content_base64=base64.b64encode(rendered.content).decode("ascii"),
        file_size=rendered.file_size,
        file_hash=rendered.file_hash,
    )


def _pdf_storage_path_from_source(storage_path: str) -> str:
    if "." not in storage_path.rsplit("/", 1)[-1]:
        return f"{storage_path}.pdf"
    return storage_path.rsplit(".", 1)[0] + ".pdf"


def _docx_storage_path_from_pdf(storage_path: str) -> str:
    if "." not in storage_path.rsplit("/", 1)[-1]:
        return f"{storage_path}.docx"
    return storage_path.rsplit(".", 1)[0] + ".docx"


def regenerate_contract_attachment_file(
    payload: ContractAttachmentRegenerateFileRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    project_root,
    file_service: DurableFileService | None = None,
    mark_image_service: MarkImageService | None = None,
) -> ContractAttachmentGenerateResult:
    with session_factory() as session:
        record = session.get(ContractAttachmentFileRecord, payload.file_id)
        if record is None:
            raise ContractAttachmentFileNotFoundError(f"合同附页文件 {payload.file_id} 不存在")
        batch = session.get(ContractAttachmentBatchRecord, record.batch_id)
        if batch is None:
            raise ContractAttachmentFileNotFoundError("合同附页文件对应的批次不存在")
        draft_payload = (record.snapshot or {}).get("draft")
        if not isinstance(draft_payload, dict):
            raise PurchaseOrderValidationError("这个合同附页缺少可重新生成的草稿，请从采购订单重新生成。")
        draft = ContractAttachmentFromPurchaseOrderOutput.model_validate(draft_payload)
        batch_id = batch.id
        batch_name = batch.batch_name
        is_collapsed = batch.is_collapsed

    return generate_contract_attachment_from_purchase_order(
        ContractAttachmentGenerateRequest(
            draft=draft,
            requested_by_account_id=payload.requested_by_account_id,
            now=payload.now,
            include_content_base64=payload.include_content_base64,
            batch_id=batch_id,
            batch_name=batch_name,
            is_collapsed=is_collapsed,
        ),
        storage=storage,
        project_root=project_root,
        session_factory=session_factory,
        file_service=file_service,
        mark_image_service=mark_image_service,
    )


def delete_contract_attachment_file(
    payload: ContractAttachmentDeleteFileRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    recovery_days: int = 30,
) -> ContractAttachmentDeleteResult:
    now = _timestamp()
    with session_scope(session_factory) as session:
        outcome = _delete_contract_attachment_file_in_session(
            session,
            file_id=payload.file_id,
            storage=storage,
            now=now,
            skip_locked=False,
            recovery_days=recovery_days,
        )
        _recompute_pi_statuses_for_purchase_line_ids(
            session,
            outcome.affected_line_ids or [],
            fallback_purchase_order_id=outcome.fallback_purchase_order_id,
        )
        return ContractAttachmentDeleteResult(
            deleted=True,
            file_id=payload.file_id,
            batch_deleted=outcome.batch_deleted,
            deleted_shipment_rows=outcome.deleted_shipment_rows,
            deleted_files=outcome.deleted_storage_files,
        )


def _delete_contract_attachment_file_in_session(
    session: Session,
    *,
    file_id: str,
    storage: LocalStorageService,
    now: str,
    skip_locked: bool,
    recovery_days: int,
) -> _ContractAttachmentFileDeleteOutcome:
    record = session.get(ContractAttachmentFileRecord, file_id)
    if record is None:
        raise ContractAttachmentFileNotFoundError(f"合同附页文件 {file_id} 不存在")
    shipment_statuses = _contract_attachment_file_shipment_statuses(session, record.id)
    if _contract_attachment_file_delete_locked(shipment_statuses):
        if skip_locked:
            return _ContractAttachmentFileDeleteOutcome(file_id=file_id, locked=True)
        raise PurchaseOrderValidationError("已经配货完成并进入出货，不能删除合同附页")

    batch_id = record.batch_id
    _delete_attachment_file_line_relations(session, file_id=record.id)
    from ..accounts.deletion import delete_children
    deleted_rows = delete_children(session, ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.source_attachment_file_id == record.id)
    deleted_storage_files = 1 if _delete_contract_attachment_storage_file(
        session,
        record,
        deleted_at=now,
        recovery_days=recovery_days,
    ) else 0
    for draft in session.scalars(
        select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.generated_file_id == record.id)
    ).all():
        session.delete(draft)
    touched_line_ids = list(_contract_attachment_file_line_ids(record))
    fallback_purchase_order_id = record.purchase_order_id
    session.delete(record)
    session.flush()

    remaining_files = session.scalars(
        select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.batch_id == batch_id)
    ).all()
    batch_deleted = False
    batch = session.get(ContractAttachmentBatchRecord, batch_id)
    if batch is not None:
        remaining_active_files = [
            file_record
            for file_record in remaining_files
            if _contract_attachment_file_status(file_record, batch) != ATTACHMENT_STATUS_INVALID
        ]
        if remaining_active_files:
            batch.file_count = len(remaining_files)
            batch.updated_at = now
        else:
            invalid_file_ids = [file_record.id for file_record in remaining_files]
            if invalid_file_ids:
                deleted_rows += delete_children(session, ShipmentWorklistRowRecord,
                    ShipmentWorklistRowRecord.source_attachment_file_id.in_(invalid_file_ids))
                for draft in session.scalars(
                    select(ContractAttachmentDraftRecord).where(
                        ContractAttachmentDraftRecord.generated_file_id.in_(invalid_file_ids)
                    )
                ).all():
                    session.delete(draft)
            for file_record in remaining_files:
                touched_line_ids.extend(_contract_attachment_file_line_ids(file_record))
                _delete_attachment_file_line_relations(session, file_id=file_record.id)
                if _delete_contract_attachment_storage_file(
                    session,
                    file_record,
                    deleted_at=now,
                    recovery_days=recovery_days,
                ):
                    deleted_storage_files += 1
                session.delete(file_record)
            _soft_delete_contract_attachment_batch_archive(
                session,
                batch,
                deleted_at=now,
                recovery_days=recovery_days,
            )
            session.delete(batch)
            batch_deleted = True

    return _ContractAttachmentFileDeleteOutcome(
        file_id=file_id,
        deleted=True,
        batch_deleted=batch_deleted,
        deleted_shipment_rows=deleted_rows,
        deleted_storage_files=deleted_storage_files,
        affected_line_ids=_unique_texts(touched_line_ids),
        fallback_purchase_order_id=fallback_purchase_order_id,
    )


def download_contract_attachment_batch(
    payload: ContractAttachmentDownloadBatchRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
) -> ContractAttachmentDownloadResult:
    with session_factory() as session:
        batch = session.get(ContractAttachmentBatchRecord, payload.batch_id)
        if batch is None:
            raise ContractAttachmentBatchNotFoundError(f"合同附页批次 {payload.batch_id} 不存在")
        # Rebuild staff ZIPs from currently visible members, never a historical superset.
        if file_service is not None and batch.archive_version_id and not session.info.get("staff"):
            version = session.get(StorageFileVersionRecord, batch.archive_version_id)
            if version is None or version.status != "confirmed":
                raise ContractAttachmentFileNotFoundError("合同附页批量 ZIP 正式版本不存在")
            with file_service.open_verified(session, version.id) as source:
                content = source.read()
            return ContractAttachmentDownloadResult(
                file_name=version.file_name,
                mime_type=version.content_type or "application/zip",
                content_base64=base64.b64encode(content).decode("ascii"),
                file_size=version.byte_size,
                file_hash=version.sha256,
                storage_object_id=version.storage_object_id,
                version_id=version.id,
            )
        files = session.scalars(
            select(ContractAttachmentFileRecord)
            .where(ContractAttachmentFileRecord.batch_id == payload.batch_id)
            .order_by(ContractAttachmentFileRecord.created_at, ContractAttachmentFileRecord.file_name)
        ).all()
        if not files:
            raise ContractAttachmentFileNotFoundError("合同附页批次没有文件")

        buffer = BytesIO()
        with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
            for file_record in files:
                if session.info.get("staff"):
                    _require_contract_attachment_download_version(session, file_record, "pdf")
                archive.writestr(
                    _contract_attachment_download_file_name(file_record),
                    _read_contract_attachment_content(
                        session,
                        file_record,
                        storage=storage,
                        file_service=file_service,
                    ),
                )
    content = buffer.getvalue()
    return ContractAttachmentDownloadResult(
        file_name=f"{batch.batch_name}.zip",
        mime_type="application/zip",
        content_base64=base64.b64encode(content).decode("ascii"),
        file_size=len(content),
        file_hash=hashlib.sha256(content).hexdigest(),
    )


def _publish_contract_attachment_batch_archive(
    *,
    batch_id: str,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
    requested_by_account_id: str | None,
    now: str,
    include_content_base64: bool,
    attempt_guard=None,
) -> tuple[ContractAttachmentGeneratedFile, ContractAttachmentBatchOutput]:
    with session_factory() as session:
        batch = session.get(ContractAttachmentBatchRecord, batch_id)
        if batch is None:
            raise ContractAttachmentBatchNotFoundError(f"合同附页批次 {batch_id} 不存在")
        files = session.scalars(
            select(ContractAttachmentFileRecord)
            .where(ContractAttachmentFileRecord.batch_id == batch_id)
            .order_by(ContractAttachmentFileRecord.created_at, ContractAttachmentFileRecord.file_name)
        ).all()
        if not files:
            raise ContractAttachmentFileNotFoundError("合同附页批次没有文件")
        archive_file_name = _fit_file_name(f"{batch.batch_name}.zip", 255)
        component_identity = [batch.batch_name]
        with SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as archive_stream:
            with ZipFile(archive_stream, "w", compression=ZIP_DEFLATED) as archive:
                for file_record in files:
                    if not file_record.version_id:
                        raise ContractAttachmentFileNotFoundError(
                            f"合同附页 {file_record.file_name} 尚未关联正式 PDF 版本"
                        )
                    content = _read_contract_attachment_content(
                        session,
                        file_record,
                        storage=storage,
                        file_service=file_service,
                    )
                    entry = ZipInfo(_contract_attachment_download_file_name(file_record), date_time=(1980, 1, 1, 0, 0, 0))
                    entry.compress_type = ZIP_DEFLATED
                    archive.writestr(entry, content)
                    component_identity.append(
                        f"{file_record.id}:{file_record.version_id}:{file_record.file_name}"
                    )
            archive_stream.seek(0)
            identity_hash = hashlib.sha256("\0".join(component_identity).encode("utf-8")).hexdigest()
            request = PublishRequest(
                logical_path=f"generated/contract-attachment-batches/{batch.id}/batch.zip",
                file_name=archive_file_name,
                content_type="application/zip",
                operation_scope=f"contract-attachment-batch:{batch.id}",
                idempotency_key=identity_hash,
                actor_account_id=_fit_column_text(requested_by_account_id, 36),
                owner=FileOwner(
                    object_type="contract_attachment_batch",
                    object_id=batch.id,
                    role="archive",
                    link_key="current",
                ),
            )
            with file_service.prepare_stream(request, archive_stream) as prepared:
                with session_scope(session_factory) as write_session:
                    if attempt_guard is not None:
                        attempt_guard(write_session)
                    pending = file_service.prepare_pending_version(
                        write_session,
                        request=request,
                        prepared=prepared,
                    )
                receipt = file_service.publish_pending(pending, prepared=prepared, prefer_local=True)
                content_base64 = (
                    base64.b64encode(prepared.path.read_bytes()).decode("ascii")
                    if include_content_base64
                    else None
                )
                generated = ContractAttachmentGeneratedFile(
                    file_name=archive_file_name,
                    storage_path=request.logical_path,
                    mime_type="application/zip",
                    file_size=prepared.metadata.byte_size,
                    file_hash=prepared.metadata.sha256,
                    storage_object_id=pending.storage_object_id,
                    version_id=pending.version_id,
                    first_replica=receipt.first_replica,
                    synchronization_state="pending",
                    content_base64=content_base64,
                )
                with session_scope(session_factory) as write_session:
                    if attempt_guard is not None:
                        attempt_guard(write_session)
                    def persist_archive(confirmed):
                        confirmed.object.linked_object_type = "contract_attachment_batch"
                        confirmed.object.linked_object_id = batch_id
                        current_batch = write_session.get(ContractAttachmentBatchRecord, batch_id)
                        if current_batch is None:
                            raise ContractAttachmentBatchNotFoundError(
                                f"合同附页批次 {batch_id} 不存在"
                            )
                        current_batch.archive_storage_object_id = confirmed.object.id
                        current_batch.archive_version_id = confirmed.version.id
                        current_batch.updated_at = now
                        current_batch.snapshot = {
                            **(current_batch.snapshot or {}),
                            "archive_generated_file": generated.model_dump(
                                mode="json",
                                exclude={"content_base64"},
                            ),
                        }
                        return _batch_output(write_session, current_batch)

                    finalized = file_service.finalize_generated_version(
                        write_session,
                        pending=pending,
                        receipt=receipt,
                        business_writer=persist_archive,
                    )
                return generated, finalized.business_result


def _read_contract_attachment_content(
    session: Session,
    record: ContractAttachmentFileRecord,
    *,
    storage: LocalStorageService,
    file_service: DurableFileService | None,
) -> bytes:
    if file_service is not None and record.version_id:
        with file_service.open_verified(session, record.version_id) as source:
            return source.read()
    return storage.read_file(record.storage_path)


def _persist_contract_attachment_batch(
    payload: ContractAttachmentGenerateRequest,
    *,
    generated_file: ContractAttachmentGeneratedFile,
    generated_docx_file: ContractAttachmentGeneratedFile,
    document_image_profile: dict[str, Any] | None = None,
    session_factory: sessionmaker[Session],
    session: Session | None = None,
):
    with (
        nullcontext(session)
        if session is not None
        else session_scope(session_factory)
    ) as session:
        draft_payload = payload.draft.model_dump(mode="json")
        line_ids = _contract_attachment_draft_line_ids(draft_payload)
        order_nos = _unique_texts(
            line.order_no for group in payload.draft.groups for line in group.lines
        ) or _unique_texts([str(payload.draft.snapshot.get("order_no") or "")])
        file_name_context = _contract_attachment_filename_context(payload.draft)
        # 覆盖语义：一份附页的物理路径由 (采购单, 附页编号) 唯一确定，是它跨多次「覆盖并生成」的稳定身份。
        # 当品名/目录标题变化使批次名改变时，若按新批次名新建批次，会与旧文件相同的 storage_path、
        # 或旧批次的外键引用冲突而报「批次名或文件记录已存在」。因此优先复用「同 storage_path 旧文件」
        # 所在的批次直接覆盖，既不新建批次、也不删除旧批次（避免外键问题）。
        file_document_number = _fit_column_text(payload.draft.document_number, 128) or ""
        file_name = _fit_column_text(generated_file.file_name, 255) or ""
        file_storage_path = _fit_column_text(generated_file.storage_path, 512) or ""
        file_mime_type = _fit_column_text(generated_file.mime_type, 128) or ""
        file_hash = _fit_column_text(generated_file.file_hash, 128) or ""
        existing_file_by_path = session.scalar(
            select(ContractAttachmentFileRecord).where(
                ContractAttachmentFileRecord.storage_path == file_storage_path
            )
        )
        if existing_file_by_path is not None and not _contract_attachment_same_line_set(
            _contract_attachment_file_line_ids(existing_file_by_path),
            line_ids,
        ):
            raise ContractAttachmentBatchConflictError("合同附页文件路径已被不同采购明细行占用，请重新生成附页目录")
        if payload.batch_id is None and existing_file_by_path is not None:
            payload = payload.model_copy(update={"batch_id": existing_file_by_path.batch_id})
        batch = _get_or_create_attachment_batch(session, payload)
        _rename_existing_contract_attachment_file_collisions(
            session,
            current_context=file_name_context,
            current_file_name=generated_file.file_name,
        )
        # 复用批次时刷新批次名（品名/标题可能已变），改名前确认不与其它批次撞名以免触发唯一约束。
        desired_batch_name = _fit_column_text(_attachment_batch_name(payload), 255) or ""
        if desired_batch_name and desired_batch_name != batch.batch_name:
            name_clash = session.scalar(
                select(ContractAttachmentBatchRecord.id).where(
                    ContractAttachmentBatchRecord.batch_name == desired_batch_name,
                    ContractAttachmentBatchRecord.id != batch.id,
                )
            )
            if name_clash is None:
                batch.batch_name = desired_batch_name
        # 复用既有批次时同样刷新供应商/快照，否则列表里的产品名称等仍停留在旧（英文）快照上。
        batch.supplier_name = _fit_column_text(payload.draft.supplier_name, 255) or ""
        batch.is_collapsed = payload.is_collapsed
        batch.updated_at = payload.now
        batch.snapshot = {
            **(batch.snapshot or {}),
            "document_number": payload.draft.document_number,
            "customer_id": payload.draft.customer_id,
            "customer_name": payload.draft.customer_name,
            "order_no": payload.draft.snapshot.get("order_no") if payload.draft.snapshot else None,
            "goods_name": payload.draft.goods_name,
            "groups": [group.model_dump(mode="json") for group in payload.draft.groups],
        }
        existing_file = session.scalar(
            select(ContractAttachmentFileRecord).where(
                ContractAttachmentFileRecord.batch_id == batch.id,
                ContractAttachmentFileRecord.document_number == file_document_number,
            )
        )
        if existing_file is None and existing_file_by_path is not None and existing_file_by_path.batch_id == batch.id:
            existing_file = existing_file_by_path
        if existing_file is not None and not _contract_attachment_same_line_set(
            _contract_attachment_file_line_ids(existing_file),
            line_ids,
        ):
            raise ContractAttachmentBatchConflictError("合同附页编号已被不同采购明细行占用，请重新生成附页目录")
        if _contract_attachment_document_number_conflicts(
            session,
            purchase_order_id=payload.draft.purchase_order_id,
            document_number=file_document_number,
            line_ids=line_ids,
            exclude_file_id=existing_file.id if existing_file is not None else None,
        ):
            raise ContractAttachmentBatchConflictError("合同附页编号已被不同采购明细行占用，请重新生成附页目录")
        invalidated_files = _invalidate_active_contract_attachment_files_for_lines(
            session,
            line_ids=line_ids,
            now=payload.now,
            exclude_file_id=existing_file.id if existing_file is not None else None,
        )
        file_snapshot = {
            "attachment_status": ATTACHMENT_STATUS_ACTIVE,
            "line_ids": line_ids,
            "order_nos": order_nos,
            ATTACHMENT_DIRECTORY_ENTERED_AT_KEY: str(
                payload.draft.snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY)
                if isinstance(payload.draft.snapshot, dict)
                else payload.now
            ).strip(),
            ATTACHMENT_DIRECTORY_READDED_AT_KEY: str(
                payload.draft.snapshot.get(ATTACHMENT_DIRECTORY_READDED_AT_KEY)
                if isinstance(payload.draft.snapshot, dict)
                else ""
            ).strip(),
            "draft": draft_payload,
            "generated_file": generated_file.model_dump(mode="json", exclude={"content_base64"}),
            "docx_generated_file": generated_docx_file.model_dump(
                mode="json",
                exclude={"content_base64"},
            ),
        }
        if document_image_profile is not None:
            file_snapshot["document_image_profile"] = deepcopy(document_image_profile)
        # Freeze stable provenance at publication, not when someone later
        # downloads a historical file under today's factory name.
        factory_sources = session.execute(
            select(PurchaseOrderLineRecord.id, PurchaseOrderLineRecord.factory_profile_id, PurchaseOrderLineRecord.snapshot)
            .where(PurchaseOrderLineRecord.id.in_(line_ids))
        ).all()
        factory_ids = {identity for _, identity, _ in factory_sources}
        bound_names = {str((snapshot or {}).get("__factory_binding_name__") or "").strip() for _, _, snapshot in factory_sources}
        displayed_names = {group.factory.strip() for group in payload.draft.groups}
        if (
            len(factory_sources) == len(set(line_ids))
            and len(factory_ids) == 1 and None not in factory_ids
            and displayed_names and "" not in displayed_names and displayed_names.issubset(bound_names)
        ):
            file_snapshot["collaboration_factory_id"] = next(iter(factory_ids))
        if existing_file is None:
            file_record = ContractAttachmentFileRecord(
                id=new_compact_id("contract-attachment-file"),
                batch_id=batch.id,
                purchase_order_id=payload.draft.purchase_order_id,
                document_number=file_document_number,
                file_name=file_name,
                storage_path=file_storage_path,
                storage_object_id=generated_file.storage_object_id,
                version_id=generated_file.version_id,
                docx_storage_object_id=generated_docx_file.storage_object_id,
                docx_version_id=generated_docx_file.version_id,
                mime_type=file_mime_type,
                file_size=generated_file.file_size,
                file_hash=file_hash,
                created_at=payload.now,
                snapshot=file_snapshot,
            )
            session.add(file_record)
        else:
            file_record = existing_file
            file_record.document_number = file_document_number
            file_record.file_name = file_name
            file_record.storage_path = file_storage_path
            file_record.storage_object_id = generated_file.storage_object_id
            file_record.version_id = generated_file.version_id
            file_record.docx_storage_object_id = generated_docx_file.storage_object_id
            file_record.docx_version_id = generated_docx_file.version_id
            file_record.mime_type = file_mime_type
            file_record.file_size = generated_file.file_size
            file_record.file_hash = file_hash
            file_record.created_at = payload.now
            file_record.snapshot = file_snapshot
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(
                    ShipmentWorklistRowRecord.source_attachment_file_id == file_record.id
                )
            ).all():
                session.delete(row)
        session.flush()
        _replace_attachment_file_line_relations(
            session,
            file_record=file_record,
            line_ids=line_ids,
        )
        batch.file_count = _batch_file_count(session, batch.id)
        _refresh_contract_attachment_batch_status(session, batch.id, updated_at=payload.now)
        for invalidated_file in invalidated_files:
            _refresh_contract_attachment_batch_status(session, invalidated_file.batch_id, updated_at=payload.now)
        batch.updated_at = payload.now
        shipment_rows = create_worklist_rows_from_contract_attachment(
            draft=payload.draft,
            batch=batch,
            file_record=file_record,
            session=session,
            now=payload.now,
        )
        _mark_contract_attachment_draft_generated(
            session,
            draft_id=payload.draft_id,
            line_ids=line_ids,
            batch=batch,
            file_record=file_record,
            draft_payload=draft_payload,
            now=payload.now,
        )
        touched_line_ids = list(line_ids)
        for invalidated_file in invalidated_files:
            touched_line_ids.extend(_contract_attachment_file_line_ids(invalidated_file))
        _recompute_pi_statuses_for_purchase_line_ids(
            session,
            touched_line_ids,
            fallback_purchase_order_id=payload.draft.purchase_order_id,
        )
        return _batch_output(session, batch), shipment_rows


def _replace_attachment_file_line_relations(
    session: Session,
    *,
    file_record: ContractAttachmentFileRecord,
    line_ids: list[str],
) -> None:
    _delete_attachment_file_line_relations(session, file_id=file_record.id)
    normalized_line_ids = _unique_texts(line_ids)
    lines = session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
    ).all()
    lines_by_id = {line.id: line for line in lines}
    missing_line_ids = [line_id for line_id in normalized_line_ids if line_id not in lines_by_id]
    if missing_line_ids:
        raise PurchaseOrderValidationError(
            "采购明细行不存在：" + ", ".join(missing_line_ids)
        )
    order_ids = {line.purchase_order_id for line in lines}
    orders = {
        order.id: order
        for order in session.scalars(
            select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))
        ).all()
    }
    for line_id in normalized_line_ids:
        line = lines_by_id[line_id]
        order = orders.get(line.purchase_order_id)
        if order is None:
            raise PurchaseOrderValidationError(f"采购订单不存在：{line.purchase_order_id}")
        if not line.source_pi_line_id:
            raise PurchaseOrderValidationError(
                f"采购明细 {line.id} 缺少来源 PI 行编号，不能生成合同附页"
            )
        session.add(
            ContractAttachmentFileLineRecord(
                id=new_compact_id("attachment-file-line"),
                file_id=file_record.id,
                purchase_order_line_id=line.id,
                source_pi_id=order.source_pi_id,
                source_pi_line_id=line.source_pi_line_id,
            )
        )
    session.flush()


def _delete_attachment_file_line_relations(
    session: Session,
    *,
    file_id: str,
) -> None:
    if session.info.get("staff"):
        for row in session.scalars(select(ContractAttachmentFileLineRecord).where(
            ContractAttachmentFileLineRecord.file_id == file_id
        )):
            session.delete(row)
        session.flush()
        return
    session.execute(
        delete(ContractAttachmentFileLineRecord).where(
            ContractAttachmentFileLineRecord.file_id == file_id
        )
    )


def _mark_contract_attachment_draft_generated(
    session: Session,
    *,
    draft_id: str | None,
    line_ids: list[str],
    batch: ContractAttachmentBatchRecord,
    file_record: ContractAttachmentFileRecord,
    draft_payload: dict[str, Any],
    now: str,
) -> None:
    record = session.get(ContractAttachmentDraftRecord, draft_id) if draft_id else None
    if record is None:
        draft_key = _contract_attachment_draft_key(None, line_ids=line_ids)
        record = session.scalar(
            select(ContractAttachmentDraftRecord).where(ContractAttachmentDraftRecord.draft_key == draft_key)
        )
    if record is None:
        return
    record.draft_key = _contract_attachment_draft_key(None, line_ids=line_ids)
    record.purchase_order_id = file_record.purchase_order_id
    record.purchase_order_no = batch.purchase_order_no
    record.document_number = file_record.document_number
    record.batch_name = batch.batch_name
    record.supplier_name = batch.supplier_name
    record.line_ids = line_ids
    record.draft_payload = draft_payload
    record.status = "generated"
    record.generated_batch_id = batch.id
    record.generated_file_id = file_record.id
    record.updated_at = now


def _invalidate_active_contract_attachment_files_for_lines(
    session: Session,
    *,
    line_ids: list[str],
    now: str,
    exclude_file_id: str | None = None,
) -> list[ContractAttachmentFileRecord]:
    selected = set(_unique_texts(line_ids))
    if not selected:
        return []
    files = session.scalars(select(ContractAttachmentFileRecord)).all()
    batch_ids = {file_record.batch_id for file_record in files}
    batches = {
        batch.id: batch
        for batch in session.scalars(select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.id.in_(batch_ids))).all()
    } if batch_ids else {}
    invalidated: list[ContractAttachmentFileRecord] = []
    for file_record in files:
        if exclude_file_id and file_record.id == exclude_file_id:
            continue
        batch = batches.get(file_record.batch_id)
        if _contract_attachment_file_status(file_record, batch) != ATTACHMENT_STATUS_ACTIVE:
            continue
        file_line_ids = set(_contract_attachment_file_line_ids(file_record))
        touched_line_ids = sorted(selected & file_line_ids)
        if not touched_line_ids:
            continue
        file_record.snapshot = {
            **(file_record.snapshot or {}),
            "attachment_status": ATTACHMENT_STATUS_INVALID,
            "invalidated_at": now,
            "invalidated_by_line_ids": touched_line_ids,
        }
        session.execute(
            delete(ShipmentWorklistRowRecord).where(
                ShipmentWorklistRowRecord.source_attachment_file_id == file_record.id
            )
        )
        _delete_attachment_file_line_relations(session, file_id=file_record.id)
        invalidated.append(file_record)
    if invalidated:
        session.flush()
    return invalidated


def _refresh_contract_attachment_batch_status(
    session: Session,
    batch_id: str,
    *,
    updated_at: str,
) -> None:
    batch = session.get(ContractAttachmentBatchRecord, batch_id)
    if batch is None:
        return
    files = session.scalars(
        select(ContractAttachmentFileRecord).where(ContractAttachmentFileRecord.batch_id == batch_id)
    ).all()
    batch.file_count = len(files)
    batch.status = (
        ATTACHMENT_STATUS_INVALID
        if files and all(_contract_attachment_file_status(file_record, batch) == ATTACHMENT_STATUS_INVALID for file_record in files)
        else "generated"
    )
    batch.updated_at = updated_at


def _attachment_batch_name(payload: ContractAttachmentGenerateRequest) -> str:
    business_order_no = _draft_business_order_no(payload.draft)
    goods_name = payload.draft.goods_name.strip()
    return (payload.batch_name or f"{business_order_no} {payload.draft.supplier_name} {goods_name}").strip()


def _get_or_create_attachment_batch(
    session: Session,
    payload: ContractAttachmentGenerateRequest,
) -> ContractAttachmentBatchRecord:
    if payload.batch_id:
        record = session.get(ContractAttachmentBatchRecord, payload.batch_id)
        if record is None:
            raise ContractAttachmentBatchNotFoundError(f"合同附页批次 {payload.batch_id} 不存在")
        if record.purchase_order_id != payload.draft.purchase_order_id:
            raise ContractAttachmentBatchConflictError("合同附页批次与采购来源不一致")
        return record
    batch_name = _fit_column_text(_attachment_batch_name(payload), 255) or ""
    if not batch_name:
        raise PurchaseOrderValidationError("批次名称不能为空")
    existing = session.scalar(
        select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.batch_name == batch_name)
    )
    if existing is not None:
        if existing.purchase_order_id != payload.draft.purchase_order_id:
            raise ContractAttachmentBatchConflictError("合同附页批次名已存在")
        existing.supplier_name = _fit_column_text(payload.draft.supplier_name, 255) or ""
        existing.is_collapsed = payload.is_collapsed
        existing.updated_at = payload.now
        existing.snapshot = {
            **(existing.snapshot or {}),
            "document_number": payload.draft.document_number,
            "customer_id": payload.draft.customer_id,
            "customer_name": payload.draft.customer_name,
            "order_no": payload.draft.snapshot.get("order_no") if payload.draft.snapshot else None,
            "goods_name": payload.draft.goods_name,
            "groups": [group.model_dump(mode="json") for group in payload.draft.groups],
        }
        return existing
    record = ContractAttachmentBatchRecord(
        id=new_compact_id("contract-attachment-batch"),
        batch_name=batch_name,
        purchase_order_id=payload.draft.purchase_order_id,
        purchase_order_no=_fit_column_text(payload.draft.purchase_order_no, 64) or "",
        supplier_name=_fit_column_text(payload.draft.supplier_name, 255) or "",
        status="generated",
        is_collapsed=payload.is_collapsed,
        file_count=0,
        created_by_account_id=_fit_column_text(payload.requested_by_account_id, 36),
        created_at=payload.now,
        updated_at=payload.now,
        snapshot={
            "document_number": payload.draft.document_number,
            "customer_id": payload.draft.customer_id,
            "customer_name": payload.draft.customer_name,
            "order_no": payload.draft.snapshot.get("order_no") if payload.draft.snapshot else None,
            "goods_name": payload.draft.goods_name,
            "groups": [group.model_dump(mode="json") for group in payload.draft.groups],
        },
    )
    session.add(record)
    session.flush()
    return record


def _batch_output(session: Session, record: ContractAttachmentBatchRecord) -> ContractAttachmentBatchOutput:
    files = session.scalars(
        select(ContractAttachmentFileRecord)
        .where(ContractAttachmentFileRecord.batch_id == record.id)
        .order_by(ContractAttachmentFileRecord.created_at.desc(), ContractAttachmentFileRecord.file_name)
    ).all()
    return ContractAttachmentBatchOutput(
        batch_id=record.id,
        batch_name=record.batch_name,
        purchase_order_id=record.purchase_order_id,
        purchase_order_no=record.purchase_order_no,
        supplier_name=record.supplier_name,
        status=record.status,
        is_collapsed=record.is_collapsed,
        file_count=len(files) if files or session.info.get("staff") else record.file_count,
        created_by_account_id=record.created_by_account_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
        archive_storage_object_id=None if session.info.get("staff") else record.archive_storage_object_id,
        archive_version_id=None if session.info.get("staff") else record.archive_version_id,
        files=[_batch_file_output(session, file_record, batch=record) for file_record in files],
        snapshot={},
    )


def _batch_file_output(
    session: Session,
    record: ContractAttachmentFileRecord,
    *,
    batch: ContractAttachmentBatchRecord | None = None,
    line_source_context: _ContractAttachmentLineSourceContext | None = None,
    shipment_statuses: list[str] | None = None,
) -> ContractAttachmentBatchFileOutput:
    snapshot = record.snapshot or {}
    is_invalid = _contract_attachment_file_status(record, None) == ATTACHMENT_STATUS_INVALID
    resolved_shipment_statuses = (
        shipment_statuses
        if shipment_statuses is not None
        else _contract_attachment_file_shipment_statuses(session, record.id)
    )
    shipment_delete_locked = _contract_attachment_file_delete_locked(resolved_shipment_statuses)
    return ContractAttachmentBatchFileOutput(
        file_id=record.id,
        document_number=record.document_number,
        file_name=_contract_attachment_download_file_name(record),
        storage_path=record.storage_path,
        mime_type=record.mime_type,
        file_size=record.file_size,
        file_hash=record.file_hash,
        storage_object_id=record.storage_object_id,
        version_id=record.version_id,
        docx_storage_object_id=record.docx_storage_object_id,
        docx_version_id=record.docx_version_id,
        created_at=record.created_at,
        status=LINE_STATUS_INVALID if is_invalid else "最新有效",
        invalidated_at=str(snapshot.get("invalidated_at") or "").strip() or None,
        snapshot={},
        directory_summary=_contract_attachment_file_directory_summary(
            session,
            record,
            batch=batch,
            line_source_context=line_source_context,
        ),
        shipment_statuses=resolved_shipment_statuses,
        shipment_delete_locked=shipment_delete_locked,
        shipment_delete_locked_reason=(
            "已经配货完成并进入出货，不能删除合同附页"
            if shipment_delete_locked
            else None
        ),
    )


def _legacy_contract_attachment_file_service(
    storage: LocalStorageService,
) -> DurableFileService:
    nas = NasReplicaAdapter(
        storage_root=storage.root,
        project_root=storage.root,
        runtime=storage.runtime,
    )
    return DurableFileService(mode="legacy_nas", nas=nas, r2=None)


def _contract_attachment_file_directory_summary(
    session: Session,
    record: ContractAttachmentFileRecord,
    *,
    batch: ContractAttachmentBatchRecord | None = None,
    line_source_context: _ContractAttachmentLineSourceContext | None = None,
) -> ContractAttachmentDirectorySummary:
    snapshot = record.snapshot if isinstance(record.snapshot, dict) else {}
    draft = snapshot.get("draft") if isinstance(snapshot.get("draft"), dict) else {}
    draft_snapshot = draft.get("snapshot") if isinstance(draft.get("snapshot"), dict) else {}
    groups = [group for group in draft.get("groups", []) if isinstance(group, dict)]
    line_ids = _contract_attachment_file_line_ids(record)
    if not line_ids:
        line_ids = _unique_texts(
            str(line.get("line_id") or "").strip()
            for group in groups
            for line in (group.get("lines") if isinstance(group.get("lines"), list) else [])
            if isinstance(line, dict)
        )
    line_source_context = line_source_context or _contract_attachment_line_source_context(session, line_ids)
    first_line_created_at = _contract_attachment_first_line_created_at(line_source_context)
    group_ids = _unique_texts(str(group.get("group_id") or "").strip() for group in groups)
    lines = [
        line
        for group in groups
        for line in (group.get("lines") if isinstance(group.get("lines"), list) else [])
        if isinstance(line, dict)
    ]
    order_nos = _unique_texts(str(line.get("order_no") or "").strip() for line in lines)
    if not order_nos:
        raw_order_nos = draft_snapshot.get("order_nos") or snapshot.get("order_nos")
        if isinstance(raw_order_nos, list):
            order_nos = _unique_texts(str(value or "").strip() for value in raw_order_nos)
    if not order_nos:
        order_nos = _unique_texts(
            [
                _summary_text(draft_snapshot.get("order_no")),
                _summary_text(snapshot.get("order_no")),
                _summary_text(draft.get("purchase_order_no")),
                batch.purchase_order_no if batch else "",
            ]
        )
    supplier_name = (
        _summary_text(draft.get("supplier_name"))
        or _summary_text(snapshot.get("supplier_name"))
        or (batch.supplier_name if batch else "")
    )
    factories = _unique_texts(_summary_text(group.get("factory")) for group in groups)
    categories = _unique_texts(_summary_text(group.get("product_category")) for group in groups)
    product_names = _unique_texts(_summary_text(group.get("product_name")) for group in groups)
    has_uncategorized_category = any(not _summary_text(group.get("product_category")) for group in groups)
    side_mark_candidates = _unique_texts(
        candidate
        for group in groups
        for candidate in _summary_text_list(group.get("side_mark_candidates"))
    )
    side_mark_image_candidates = _unique_texts(
        candidate
        for group in groups
        for candidate in _summary_text_list(group.get("side_mark_image_candidates"))
    )
    side_mark_selected = next(
        (_summary_text(group.get("side_mark_selected")) for group in groups if _summary_text(group.get("side_mark_selected"))),
        "",
    )
    side_mark_image_selected = next(
        (
            _summary_text(group.get("side_mark_image_selected"))
            for group in groups
            if _summary_text(group.get("side_mark_image_selected"))
        ),
        "",
    )
    mark_texts = _unique_texts(_summary_text(group.get("mark_text")) for group in groups)
    mark_image_paths = _unique_texts(
        path
        for group in groups
        for path in (
            _summary_text_list(group.get("mark_image_paths"))
            or [_summary_text(group.get("mark_image_path"))]
        )
    )
    source_pi_sequences = _contract_attachment_source_pi_sequences(
        line_source_context,
        line_ids=line_ids,
        snapshot_lines=lines,
    )
    purchase_contract_nos = _contract_attachment_summary_purchase_contract_nos(
        line_source_context,
        line_ids=line_ids,
        snapshot_lines=lines,
    )
    readded_at = (
        _summary_text(draft_snapshot.get(ATTACHMENT_DIRECTORY_READDED_AT_KEY))
        or _summary_text(snapshot.get(ATTACHMENT_DIRECTORY_READDED_AT_KEY))
    )
    entered_at = (
        _summary_text(draft_snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY))
        or _summary_text(snapshot.get(ATTACHMENT_DIRECTORY_ENTERED_AT_KEY))
        or record.created_at
    )
    goods_name = _summary_text(draft.get("goods_name")) or " / ".join(product_names)
    return ContractAttachmentDirectorySummary(
        purchase_order_id=_summary_text(draft.get("purchase_order_id")) or record.purchase_order_id,
        purchase_order_no=_summary_text(draft.get("purchase_order_no")) or (batch.purchase_order_no if batch else ""),
        document_number=_summary_text(draft.get("document_number")) or record.document_number,
        entered_at=entered_at,
        first_line_created_at=first_line_created_at,
        supplier_name=supplier_name,
        batch_name=batch.batch_name if batch else "",
        factory=" / ".join(factories) or supplier_name,
        order_nos=order_nos,
        purchase_contract_nos=purchase_contract_nos,
        product_category=" / ".join(categories) or ("未分类" if has_uncategorized_category else ""),
        has_uncategorized_category=has_uncategorized_category,
        goods_name=goods_name,
        mark_text="多个" if len(mark_texts) > 1 else (mark_texts[0] if mark_texts else ""),
        mark_image_path=mark_image_paths[0] if mark_image_paths else "",
        mark_image_paths=mark_image_paths,
        group_count=len(groups),
        line_count=len(line_ids) if line_ids else len(lines),
        group_ids=group_ids,
        line_ids=line_ids,
        source_pi_sequences=source_pi_sequences,
        readded_at=readded_at,
        side_mark_candidates=side_mark_candidates,
        side_mark_selected=side_mark_selected,
        side_mark_image_candidates=side_mark_image_candidates,
        side_mark_image_selected=side_mark_image_selected,
    )


def _contract_attachment_line_source_context(
    session: Session,
    line_ids: list[str],
) -> _ContractAttachmentLineSourceContext:
    normalized_line_ids = _unique_texts(line_ids)
    if not normalized_line_ids:
        return _ContractAttachmentLineSourceContext(
            lines_by_id={},
            orders_by_id={},
            source_pis_by_id={},
        )
    line_records = session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(normalized_line_ids))
    ).all()
    lines_by_id = {line.id: line for line in line_records}
    order_ids = {line.purchase_order_id for line in line_records}
    orders_by_id = {order.id: order for order in session.scalars(
        select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))
    ).all()} if order_ids else {}
    source_pi_ids = {order.source_pi_id for order in orders_by_id.values() if order.source_pi_id}
    source_pis_by_id = {pi.id: pi for pi in session.scalars(
        select(BusinessPiRecord).where(BusinessPiRecord.id.in_(source_pi_ids))
    ).all()} if source_pi_ids else {}
    return _ContractAttachmentLineSourceContext(
        lines_by_id=lines_by_id,
        orders_by_id=orders_by_id,
        source_pis_by_id=source_pis_by_id,
    )


def _contract_attachment_first_line_created_at(
    context: _ContractAttachmentLineSourceContext,
) -> str:
    if not context.lines_by_id:
        return ""
    created_values = _unique_texts(
        _purchase_order_line_created_at(
            line,
            fallback_confirmed_at=context.orders_by_id.get(line.purchase_order_id).confirmed_at
            if context.orders_by_id.get(line.purchase_order_id) is not None
            else "",
        )
        for line in context.lines_by_id.values()
    )
    return min(created_values, key=_timestamp_sort_value) if created_values else ""


def _contract_attachment_summary_purchase_contract_nos(
    context: _ContractAttachmentLineSourceContext,
    *,
    line_ids: list[str],
    snapshot_lines: list[dict[str, Any]],
) -> list[str]:
    normalized_line_ids = _unique_texts(line_ids)
    values: list[str] = []
    for line_id in normalized_line_ids:
        line = context.lines_by_id.get(line_id)
        if line is not None:
            order = context.orders_by_id.get(line.purchase_order_id)
            source_pi = context.source_pis_by_id.get(order.source_pi_id) if order is not None else None
            values.append(
                purchase_contract_no_for_purchase_line(
                    line,
                    order,
                    source_pi,
                )
            )
    if not normalized_line_ids:
        values.extend(
            _summary_text(line.get("purchase_contract_no") or line.get("purchaseContractNo"))
            for line in snapshot_lines
        )
    return _unique_texts(values)


def _contract_attachment_source_pi_sequences(
    context: _ContractAttachmentLineSourceContext,
    *,
    line_ids: list[str],
    snapshot_lines: list[dict[str, Any]],
) -> list[int]:
    normalized_line_ids = _unique_texts(line_ids)
    snapshot_lines_by_id = {
        _summary_text(line.get("line_id")): line
        for line in snapshot_lines
        if _summary_text(line.get("line_id"))
    }
    if not normalized_line_ids:
        return [
            sequence
            for sequence in (_source_pi_sequence(line, fallback=0) for line in snapshot_lines)
            if sequence > 0
        ]

    sequences: list[int] = []
    for line_id in normalized_line_ids:
        line_record = context.lines_by_id.get(line_id)
        order = context.orders_by_id.get(line_record.purchase_order_id) if line_record is not None else None
        source_pi = context.source_pis_by_id.get(order.source_pi_id) if order is not None else None
        sequence = _source_pi_sequence_for_purchase_line(line_record, source_pi)
        if sequence <= 0:
            sequence = _source_pi_sequence(snapshot_lines_by_id.get(line_id, {}), fallback=0)
        if sequence <= 0 and line_record is not None:
            sequence = _purchase_line_source_pi_sequence(line_record)
        if sequence > 0:
            sequences.append(sequence)
    return sequences


def _source_pi_sequence_for_purchase_line(
    line: PurchaseOrderLineRecord | None,
    source_pi: BusinessPiRecord | None,
) -> int:
    if line is None or source_pi is None:
        return 0
    source_lines = _source_pi_payload_lines(
        source_pi.pi_payload if isinstance(source_pi.pi_payload, dict) else {}
    ) or _source_pi_payload_lines(
        source_pi.snapshot if isinstance(source_pi.snapshot, dict) else {}
    )
    if not source_lines:
        return 0

    line_snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
    source_pi_line_id = _snapshot_first_text(
        line_snapshot,
        "source_pi_line_id",
        "sourcePiLineId",
    )
    if source_pi_line_id:
        for index, source_line in enumerate(source_lines):
            if _payload_text(source_line, "line_id", "lineId", "id") == source_pi_line_id:
                return _source_pi_sequence(source_line, fallback=index + 1)

    source_pi_line_key = _snapshot_first_text(line_snapshot, "source_pi_line_key")
    if source_pi_line_key:
        for index, source_line in enumerate(source_lines):
            if source_pi_line_key_for_purchase_line(
                source_line=source_line,
                source_index=index,
            ) == source_pi_line_key:
                return _source_pi_sequence(source_line, fallback=index + 1)

    natural_key = _source_line_match_key(
        {
            "product_id": line.product_id,
            "item_no": line.item_no,
        }
    )
    natural_matches = [
        (index, source_line)
        for index, source_line in enumerate(source_lines)
        if _source_line_match_key(source_line) == natural_key
    ]
    if len(natural_matches) == 1:
        index, source_line = natural_matches[0]
        return _source_pi_sequence(source_line, fallback=index + 1)
    return 0


def _summary_text(value: object) -> str:
    return str(value or "").strip()


def _summary_text_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [_summary_text(item) for item in value if _summary_text(item)]
    text = _summary_text(value)
    return [text] if text else []


def _contract_attachment_file_shipment_statuses(session: Session, file_id: str) -> list[str]:
    purchase_line_ids = session.scalars(
        select(ContractAttachmentFileLineRecord.purchase_order_line_id).where(
            ContractAttachmentFileLineRecord.file_id == file_id
        )
    ).all()
    if not purchase_line_ids:
        return []
    statuses = session.scalars(
        select(ShipmentRecord.status)
        .join(ShipmentAllocationRecord, ShipmentAllocationRecord.shipment_id == ShipmentRecord.id)
        .join(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id,
        )
        .where(
            ShipmentWorklistRowRecord.source_purchase_order_line_id.in_(purchase_line_ids),
            ShipmentAllocationRecord.reserved_quantity > 0,
        )
    ).all()
    return _unique_texts(str(status or "") for status in statuses)


def _contract_attachment_file_shipment_statuses_by_file_id(
    session: Session,
    file_ids: list[str],
) -> dict[str, list[str]]:
    """Load shipment status facts for a page of attachment files in one query.

    The directory is a read model.  It must not issue one shipment query for every
    file row, especially when a parent ORDER NO contains many generated files.
    Keep the single-file helper above for detail endpoints and legacy callers.
    """
    normalized_file_ids = _unique_texts(file_ids)
    if not normalized_file_ids:
        return {}
    rows = session.execute(
        select(
            ContractAttachmentFileLineRecord.file_id,
            ShipmentRecord.status,
        )
        .join(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.source_purchase_order_line_id
            == ContractAttachmentFileLineRecord.purchase_order_line_id,
        )
        .join(
            ShipmentAllocationRecord,
            ShipmentAllocationRecord.worklist_row_id == ShipmentWorklistRowRecord.id,
        )
        .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
        .where(
            ContractAttachmentFileLineRecord.file_id.in_(normalized_file_ids),
            ShipmentAllocationRecord.reserved_quantity > 0,
        )
    ).all()
    statuses_by_file_id: dict[str, list[str]] = defaultdict(list)
    for file_id, status in rows:
        normalized_status = _summary_text(status)
        if normalized_status and normalized_status not in statuses_by_file_id[file_id]:
            statuses_by_file_id[file_id].append(normalized_status)
    return dict(statuses_by_file_id)


def _contract_attachment_file_delete_locked(shipment_statuses: list[str]) -> bool:
    blocked_statuses = {"完成", "进仓", "出货中", "等待发票", "已完成"}
    return any(status in blocked_statuses for status in shipment_statuses)


def _batch_file_count(session: Session, batch_id: str) -> int:
    return len(
        session.scalars(
            select(ContractAttachmentFileRecord.id).where(ContractAttachmentFileRecord.batch_id == batch_id)
        ).all()
    )


def _attachment_defaults_by_product_id(
    session: Session,
    *,
    product_ids: list[str],
    customer_key: str | None,
) -> dict[str, ProductAttachmentDefault]:
    if not product_ids:
        return {}
    customer_key = _clean_text(customer_key)
    rows = session.scalars(
        select(ProductAttachmentDefault).where(ProductAttachmentDefault.product_id.in_(product_ids))
    ).all()
    rows_by_product: dict[str, list[ProductAttachmentDefault]] = defaultdict(list)
    for row in rows:
        rows_by_product[row.product_id].append(row)
    by_product: dict[str, ProductAttachmentDefault] = {}
    for product_id, product_rows in rows_by_product.items():
        selected = _select_attachment_default_for_customer(product_rows, customer_key)
        if selected is not None:
            by_product[product_id] = selected
    return by_product


def _shared_attachment_defaults_by_product_id(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    customer_key: str | None,
    product_overrides: dict[str, ProductOverride],
) -> dict[str, EffectiveAttachmentDefaults]:
    result: dict[str, EffectiveAttachmentDefaults] = {}
    for line in lines:
        if not line.product_id or line.product_id in result:
            continue
        result[line.product_id] = resolve_effective_attachment_defaults(
            session,
            product_id=line.product_id,
            category=_line_contract_attachment_category(line, product_overrides.get(line.product_id)),
            customer_key=customer_key,
        )
    return result


def _attachment_default_for_line(
    defaults: dict[str, Any],
    line: PurchaseOrderLineRecord,
) -> Any:
    return defaults.get(line.id) or defaults.get(line.product_id)


def _contract_attachment_category_header_toggle_for_lines(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    product_overrides: dict[str, ProductOverride],
) -> bool:
    category_names = _unique_texts(
        _line_contract_attachment_category(line, product_overrides.get(line.product_id))
        for line in lines
    )
    if not category_names:
        return False
    from ..products.standards import standards
    records = standards(session, category_names).values()
    return any(bool(record.show_purchase_contract_no_in_header) for record in records)


def _product_overrides_by_product_id(
    session: Session,
    *,
    product_ids: list[str],
) -> dict[str, ProductOverride]:
    if not product_ids:
        return {}
    rows = session.scalars(
        select(ProductOverride).where(ProductOverride.product_id.in_(product_ids))
    ).all()
    return {row.product_id: row for row in rows}


def _products_by_product_id(
    session: Session,
    *,
    product_ids: list[str],
) -> dict[str, Product]:
    if not product_ids:
        return {}
    rows = session.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    return {row.id: row for row in rows}


def _contract_attachment_templates_by_product_id(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    customer_key: str | None,
    product_overrides: dict[str, ProductOverride],
) -> dict[str, ContractAttachmentTemplate]:
    if session.info.get("staff"):
        return {}
    result: dict[str, ContractAttachmentTemplate] = {}
    for line in lines:
        if line.product_id in result:
            continue
        template = resolve_contract_attachment_template(
            session,
            customer_key=customer_key,
            product_id=line.product_id,
            category=_line_contract_attachment_category(line, product_overrides.get(line.product_id)),
        )
        if template is not None:
            result[line.product_id] = template
    return result


def _attachment_read_key(line, order, bindings):
    if order and (line.product_id, order.customer_id) in bindings:
        return order.customer_id
    return _customer_key_for_line_order(line, order)


def _attachment_defaults_by_line_id(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    orders_by_id: dict[str, PurchaseOrderRecord],
) -> dict[str, ProductAttachmentDefault]:
    product_ids = sorted({line.product_id for line in lines if line.product_id})
    if not product_ids:
        return {}
    rows = session.scalars(
        select(ProductAttachmentDefault).where(ProductAttachmentDefault.product_id.in_(product_ids))
    ).all()
    rows_by_product: dict[str, list[ProductAttachmentDefault]] = defaultdict(list)
    for row in rows:
        rows_by_product[row.product_id].append(row)
    result: dict[str, ProductAttachmentDefault] = {}
    bindings = {(r.product_id, r.customer_key) for r in rows} if session.info.get("staff") else set()
    for line in lines:
        customer_key = _attachment_read_key(line, orders_by_id.get(line.purchase_order_id), bindings)
        selected = _select_attachment_default_for_customer(rows_by_product.get(line.product_id, []), customer_key)
        if selected is not None:
            result[line.id] = selected
    return result


def _shared_attachment_defaults_by_line_id(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    orders_by_id: dict[str, PurchaseOrderRecord],
    product_overrides: dict[str, ProductOverride],
) -> dict[str, EffectiveAttachmentDefaults]:
    result: dict[str, EffectiveAttachmentDefaults] = {}
    bindings = set()
    if session.info.get("staff"):
        bindings = set(session.execute(select(
            ProductAttachmentDefault.product_id, ProductAttachmentDefault.customer_key
        ).where(ProductAttachmentDefault.product_id.in_([line.product_id for line in lines]))))
    for line in lines:
        if not line.product_id:
            continue
        result[line.id] = resolve_effective_attachment_defaults(
            session,
            product_id=line.product_id,
            category=_line_contract_attachment_category(line, product_overrides.get(line.product_id)),
            customer_key=_attachment_read_key(line, orders_by_id.get(line.purchase_order_id), bindings),
        )
    return result


def _select_attachment_default_for_customer(
    rows: list[ProductAttachmentDefault],
    customer_key: str | None,
) -> ProductAttachmentDefault | None:
    normalized_customer_key = _clean_text(customer_key)
    selected_rows: list[ProductAttachmentDefault] = []
    for row in rows:
        if normalized_customer_key and row.customer_key == normalized_customer_key:
            selected_rows.append(row)
            break
    for row in rows:
        if not row.customer_key:
            selected_rows.append(row)
            break
    if not selected_rows:
        return None
    return _merged_attachment_default_rows(
        selected_rows,
        product_id=selected_rows[0].product_id,
        customer_key=normalized_customer_key or None,
    )


def _merged_attachment_default_rows(
    rows: list[ProductAttachmentDefault],
    *,
    product_id: str,
    customer_key: str | None,
    shared_only: bool = False,
) -> ProductAttachmentDefault | None:
    rows = [row for row in rows if row is not None]
    if not rows:
        return None
    merged = ProductAttachmentDefault(
        id=rows[0].id,
        product_id=product_id,
        customer_key=customer_key,
        product_image_paths=[],
        packing_image_paths=[],
        product_requirements=[],
        other_requirements=[],
        show_color_quantity_note=True,
        updated_at=rows[0].updated_at,
    )
    for default_field in (
        "delivery_place",
        "color_quantity_note",
        "packing_text",
        "quality_text",
        "side_mark_image_path",
        "side_mark_text",
    ):
        value = _first_attachment_default_text(rows, default_field)
        if value:
            setattr(merged, default_field, value)
    color_row = next((row for row in rows if _clean_text(row.color_quantity_note)), None)
    if color_row is not None:
        merged.show_color_quantity_note = color_row.show_color_quantity_note
    for row in rows:
        paths = _unique_texts(row.packing_image_paths or [])
        if paths:
            merged.packing_image_paths = paths
            break
    for row in rows:
        requirements = [
            requirement
            for requirement in row.other_requirements or []
            if str(requirement.get("text", "")).strip()
        ]
        if requirements:
            merged.other_requirements = requirements
            break
    if not shared_only:
        for row in rows:
            requirements = [
                requirement
                for requirement in row.product_requirements or []
                if str(requirement.get("text", "")).strip()
            ]
            if requirements:
                merged.product_requirements = requirements
                break
    return merged


def _first_attachment_default_text(rows: list[ProductAttachmentDefault], field: str) -> str:
    for row in rows:
        value = _clean_text(getattr(row, field, ""))
        if value:
            return value
    return ""


def _contract_attachment_templates_by_line_id(
    session: Session,
    *,
    lines: list[PurchaseOrderLineRecord],
    orders_by_id: dict[str, PurchaseOrderRecord],
    product_overrides: dict[str, ProductOverride],
) -> dict[str, ContractAttachmentTemplate]:
    if session.info.get("staff"):
        return {}
    result: dict[str, ContractAttachmentTemplate] = {}
    for line in lines:
        template = resolve_contract_attachment_template(
            session,
            customer_key=_customer_key_for_line_order(line, orders_by_id.get(line.purchase_order_id)),
            product_id=line.product_id,
            category=_line_contract_attachment_category(line, product_overrides.get(line.product_id)),
        )
        if template is not None:
            result[line.id] = template
    return result


def _contract_template_for_line(
    templates: dict[str, ContractAttachmentTemplate],
    line: PurchaseOrderLineRecord,
) -> ContractAttachmentTemplate | None:
    return templates.get(line.id) or templates.get(line.product_id)


def _apply_shared_attachment_default_fields(
    record: ProductAttachmentDefault,
    group: ContractAttachmentProductGroup,
    *,
    updated_at: str,
) -> None:
    record.override_fields = list(SHARED_ATTACHMENT_FIELDS)
    record.delivery_place = _clean_text(group.delivery_place)
    record.color_quantity_note = _clean_text(group.color_quantity_note)
    record.show_color_quantity_note = group.show_color_quantity_note
    record.packing_text = _clean_text(group.packing_text)
    record.packing_image_paths = _unique_texts(group.packing_image_paths)
    record.quality_text = _clean_text(group.quality_text)
    record.other_requirements = [
        requirement.model_dump(mode="json")
        for requirement in group.other_requirements
        if requirement.text.strip()
    ]
    # 主唛跟随 PI/采购明细来源，不进入产品库附页兜底规则；避免同品类历史维护值
    # 把 BOD/TENE 这类组合唛头带回新的合同附页。
    record.mark_text = None
    record.mark_image_path = None
    record.side_mark_image_path = _clean_text(group.side_mark_image_path)
    record.side_mark_text = _clean_text(group.side_mark_text)
    record.updated_at = updated_at


def _upsert_contract_attachment_category_default(
    session: Session,
    *,
    category: str,
    group: ContractAttachmentProductGroup,
    show_purchase_contract_no_in_header: bool,
    updated_at: str,
    updated_by_account_id: str | None,
) -> ContractAttachmentCategoryDefaultRecord:
    from ..products.standards import for_save
    record = for_save(session, category, updated_at)
    record.packing_text = _clean_text(group.packing_text)
    record.delivery_place = _clean_text(group.delivery_place)
    record.color_quantity_note = _clean_text(group.color_quantity_note)
    record.show_color_quantity_note = bool(group.show_color_quantity_note)
    record.packing_image_paths = _unique_texts(group.packing_image_paths)
    record.quality_text = _clean_text(group.quality_text)
    record.other_requirements = [
        requirement.model_dump(mode="json")
        for requirement in group.other_requirements
        if requirement.text.strip()
    ]
    record.side_mark_text = _clean_text(group.side_mark_text)
    record.side_mark_image_path = _clean_text(group.side_mark_image_path)
    record.show_purchase_contract_no_in_header = bool(show_purchase_contract_no_in_header)
    record.updated_by_account_id = _fit_column_text(updated_by_account_id, 36)
    record.updated_at = updated_at
    return record


def _contract_attachment_category_default_output(
    record: ContractAttachmentCategoryDefaultRecord,
) -> ContractAttachmentCategoryDefaultOutput:
    return ContractAttachmentCategoryDefaultOutput(
        category=record.category,
        delivery_place=record.delivery_place or "",
        color_quantity_note=record.color_quantity_note or "",
        show_color_quantity_note=bool(record.show_color_quantity_note),
        packing_text=record.packing_text or "",
        packing_image_paths=_unique_texts(record.packing_image_paths or []),
        quality_text=record.quality_text or "",
        other_requirements=[
            ContractAttachmentRequirementRow.model_validate(requirement)
            for requirement in record.other_requirements or []
            if str(requirement.get("text", "")).strip()
        ],
        side_mark_text=record.side_mark_text or "",
        side_mark_image_path=record.side_mark_image_path or "",
        show_purchase_contract_no_in_header=bool(record.show_purchase_contract_no_in_header),
        updated_by_account_id=record.updated_by_account_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _contract_attachment_default_save_group(
    payload: ContractAttachmentCategoryDefaultSaveRequest,
) -> ContractAttachmentProductGroup:
    group = next((group for group in payload.draft.groups if group.group_id == payload.group_id), None)
    if group is None:
        raise PurchaseOrderValidationError(f"合同附页分组不存在：{payload.group_id}")
    return group


def _contract_attachment_group_product_ids(group: ContractAttachmentProductGroup) -> list[str]:
    product_ids = _unique_texts(line.product_id for line in group.lines if line.product_id)
    if not product_ids:
        raise PurchaseOrderValidationError("保存产品库附页信息至少需要一个产品")
    return product_ids


def _save_shared_attachment_defaults_for_products(
    session: Session,
    *,
    product_ids: list[str],
    group: ContractAttachmentProductGroup,
    updated_at: str,
    refs=(),
) -> None:
    from ..products.standards import current
    from ..products.standard_images import bind
    for product_id in product_ids:
        record = _get_or_create_attachment_default(
            session,
            product_id=product_id,
            customer_key=None,
            updated_at=updated_at,
        )
        _apply_shared_attachment_default_fields(record, group, updated_at=updated_at)
        bind(session, record, refs, [current(session, group.product_category)])


def _get_or_create_attachment_default(
    session: Session,
    *,
    product_id: str,
    customer_key: str | None,
    updated_at: str,
) -> ProductAttachmentDefault:
    if session.info.get("staff"):
        from ..accounts.models import Account
        session.get(Account, session.info["actor_id"], with_for_update=True)
    record = session.scalar(
        select(ProductAttachmentDefault).where(
            ProductAttachmentDefault.product_id == product_id,
            ProductAttachmentDefault.customer_key == customer_key,
        )
    )
    if record is not None:
        return record
    record = ProductAttachmentDefault(
        id=new_compact_id("product-attachment-default"),
        product_id=product_id,
        customer_key=customer_key,
        override_fields=[],
        product_image_paths=[],
        packing_image_paths=[],
        product_requirements=[],
        other_requirements=[],
        updated_at=updated_at,
    )
    session.add(record)
    # autoflush is disabled on the session factory, so flush eagerly: explicit
    # default-save flows may look up the same key again before commit. Without
    # this flush the later lookup can miss the pending row and add a duplicate.
    session.flush()
    return record


def _draft_with_resolved_graphic_assets(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
) -> ContractAttachmentFromPurchaseOrderOutput:
    references_by_module: dict[str, set[str]] = defaultdict(set)
    for group in draft.groups:
        references_by_module["packing"].update(extract_slash_asset_references(group.packing_text))
        references_by_module["quality"].update(extract_slash_asset_references(group.quality_text))
        references_by_module["side_mark"].update(extract_slash_asset_references(group.side_mark_text))
        for line in group.lines:
            for requirement in line.requirements:
                references_by_module["other"].update(extract_slash_asset_references(requirement.text))
    for requirement in draft.document_other_requirements:
        references_by_module["other"].update(extract_slash_asset_references(requirement.text))
    all_references = {reference for references in references_by_module.values() for reference in references}
    if not all_references:
        return draft
    with session_factory() as session:
        reference_map = get_contract_graphic_asset_reference_map(session, all_references)
    errors: list[str] = []
    for module, references in references_by_module.items():
        for reference in sorted(references):
            asset = reference_map.get(reference)
            if asset is None:
                errors.append(f"找不到图形资产 /{reference}")
                continue
            if not asset_type_allowed_in_module(str(asset.get("asset_type") or ""), module):
                errors.append(
                    f"/{reference} 是{asset.get('asset_type')}，只能放在包装模块，不能放在{_graphic_module_label(module)}"
                )
    if errors:
        raise PurchaseOrderValidationError("；".join(errors))
    snapshot = dict(draft.snapshot or {})
    snapshot["contract_graphic_asset_references"] = reference_map
    return draft.model_copy(update={"snapshot": snapshot})


def _graphic_module_label(module: str) -> str:
    return {
        "packing": "包装模块",
        "quality": "品质模块",
        "other": "其他要求模块",
        "side_mark": "侧唛模块",
        "color_quantity": "颜色数量模块",
    }.get(module, module)


def _draft_business_order_no(draft: ContractAttachmentFromPurchaseOrderOutput) -> str:
    snapshot = draft.snapshot if isinstance(draft.snapshot, dict) else {}
    order_no = snapshot.get("order_no") or snapshot.get("orderNo")
    return _filter_temporary_purchase_order_no(order_no or draft.purchase_order_no)


def _contract_attachment_draft_with_refreshed_links(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None,
) -> tuple[ContractAttachmentFromPurchaseOrderOutput, _ContractAttachmentRefreshStats]:
    fresh_groups = _fresh_contract_attachment_groups_by_line_signature(
        draft,
        session_factory=session_factory,
        mark_image_service=mark_image_service,
    )
    stats = _ContractAttachmentRefreshStats()
    if not fresh_groups:
        return _draft_with_preserved_source_baselines(draft), stats
    groups: list[ContractAttachmentProductGroup] = []
    changed = False
    for group in draft.groups:
        fresh_group = fresh_groups.get(_contract_attachment_group_line_signature(group))
        if fresh_group is None:
            next_group = group.model_copy(
                update={
                    "source_baseline": _normalize_contract_attachment_source_baseline(
                        group.source_baseline,
                        fallback_group=group,
                    )
                }
            )
        else:
            next_group, group_stats = _contract_attachment_group_with_refreshed_links(
                group,
                fresh_group=fresh_group,
            )
            stats.add(group_stats)
        if next_group != group:
            changed = True
        groups.append(next_group)
    if not changed:
        return draft, stats
    refreshed = draft.model_copy(update={"groups": groups})
    return _contract_attachment_draft_with_recomputed_document_other_requirements(refreshed), stats


def _fresh_contract_attachment_groups_by_line_signature(
    draft: ContractAttachmentFromPurchaseOrderOutput,
    *,
    session_factory: sessionmaker[Session],
    mark_image_service: MarkImageService | None,
) -> dict[tuple[str, ...], ContractAttachmentProductGroup]:
    requested_line_ids = _unique_texts(
        line.line_id
        for group in draft.groups
        for line in group.lines
        if line.line_id
    )
    if not requested_line_ids:
        return {}
    with session_factory() as session:
        rows = session.scalars(
            select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(requested_line_ids))
        ).all()
        lines_by_id = {line.id: line for line in rows}
        order_ids = sorted({line.purchase_order_id for line in rows})
        orders_by_id = {
            order.id: order
            for order in session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))).all()
        } if order_ids else {}
        product_ids = sorted({line.product_id for line in rows if line.product_id})
        product_overrides = _product_overrides_by_product_id(session, product_ids=product_ids)
        products = _products_by_product_id(session, product_ids=product_ids)
        attachment_defaults = _shared_attachment_defaults_by_line_id(
            session,
            lines=rows,
            orders_by_id=orders_by_id,
            product_overrides=product_overrides,
        )
        product_attachment_defaults = _attachment_defaults_by_line_id(
            session,
            lines=rows,
            orders_by_id=orders_by_id,
        )
        contract_templates = _contract_attachment_templates_by_line_id(
            session,
            lines=rows,
            orders_by_id=orders_by_id,
            product_overrides=product_overrides,
        )
        from .personal_colors import personal_rules
        colors = personal_rules(session) if session.info.get("staff") else None
        output: dict[tuple[str, ...], ContractAttachmentProductGroup] = {}
        for group in draft.groups:
            line_records = [
                lines_by_id[line.line_id]
                for line in group.lines
                if line.line_id in lines_by_id and lines_by_id[line.line_id].purchase_order_id in orders_by_id
            ]
            if not line_records:
                continue
            fresh = _contract_attachment_output_from_line_records(
                line_records=line_records,
                orders_by_id=orders_by_id,
                document_number=draft.document_number,
                special_terms=draft.special_terms,
                attachment_defaults=attachment_defaults,
                product_attachment_defaults=product_attachment_defaults,
                contract_templates=contract_templates,
                product_overrides=product_overrides,
                products=products,
                mark_image_service=mark_image_service,
                color_unit_replacements=colors,
            )
            signature = _contract_attachment_group_line_signature(group)
            fresh_group = next(
                (
                    candidate
                    for candidate in fresh.groups
                    if _contract_attachment_group_line_signature(candidate) == signature
                ),
                fresh.groups[0] if fresh.groups else None,
            )
            if fresh_group is not None:
                output[signature] = fresh_group
        return output


def _timestamp() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _delete_contract_attachment_storage_file(
    session: Session,
    file_record: ContractAttachmentFileRecord,
    *,
    deleted_at: str,
    recovery_days: int,
) -> bool:
    storage_object_ids = {
        value
        for value in (file_record.storage_object_id, file_record.docx_storage_object_id)
        if value
    }
    version_ids = {
        value
        for value in (file_record.version_id, file_record.docx_version_id)
        if value
    }
    if storage_object_ids:
        version_ids.update(
            session.scalars(
                select(StorageFileVersionRecord.id).where(
                    StorageFileVersionRecord.storage_object_id.in_(storage_object_ids)
                )
            ).all()
        )
    from ..accounts.deletion import allow_link_removal, require_management
    require_management(session, "contract_attachment_files", file_record.id)
    owner_id = _contract_attachment_owner_id(file_record.purchase_order_id, file_record.document_number)
    allow_link_removal(session, "contract_attachment", owner_id, {"pdf", "docx"})
    links = soft_delete_matching_links(
        session,
        version_ids=version_ids,
        owner_type="contract_attachment",
        owner_id=owner_id if session.info.get("staff") else None,
        roles={"pdf", "docx"},
        now=_deletion_datetime(deleted_at),
        recovery_days=recovery_days,
    )
    return bool(links)


def _soft_delete_contract_attachment_batch_archive(
    session: Session,
    batch: ContractAttachmentBatchRecord,
    *,
    deleted_at: str,
    recovery_days: int,
) -> None:
    version_ids = {batch.archive_version_id} if batch.archive_version_id else set()
    if batch.archive_storage_object_id:
        version_ids.update(
            session.scalars(
                select(StorageFileVersionRecord.id).where(
                    StorageFileVersionRecord.storage_object_id == batch.archive_storage_object_id
                )
            ).all()
        )
    from ..accounts.deletion import allow_link_removal, require_management
    require_management(session, "contract_attachment_batches", batch.id)
    allow_link_removal(session, "contract_attachment_batch", batch.id, {"archive"})
    soft_delete_matching_links(
        session,
        version_ids=version_ids,
        owner_type="contract_attachment_batch",
        owner_id=batch.id,
        roles={"archive"},
        now=_deletion_datetime(deleted_at),
        recovery_days=recovery_days,
    )


def _deletion_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _delete_synthetic_sales_context(session: Session, *, purchase_order_id: str) -> None:
    contract_id = _stable_business_id("contract", purchase_order_id)
    contract = session.get(Contract, contract_id)
    quote_id = contract.quote_version_id if contract is not None else None
    inquiry_id = ""
    if quote_id:
        quote = session.get(QuoteVersionRecord, quote_id)
        inquiry_id = quote.inquiry_id if quote is not None else ""
    quote_has_other_contracts = bool(
        quote_id
        and session.scalar(
            select(Contract.id).where(
                Contract.quote_version_id == quote_id,
                Contract.id != contract_id,
            )
        )
    )
    inquiry_has_other_quotes = bool(
        inquiry_id
        and quote_id
        and session.scalar(
            select(QuoteVersionRecord.id).where(
                QuoteVersionRecord.inquiry_id == inquiry_id,
                QuoteVersionRecord.id != quote_id,
            )
        )
    )
    for item in session.scalars(select(ContractItem).where(ContractItem.contract_id == contract_id)).all():
        session.delete(item)
    if contract is not None:
        session.delete(contract)
    if quote_id and not quote_has_other_contracts:
        quote = session.get(QuoteVersionRecord, quote_id)
        if quote is not None:
            session.delete(quote)
    if inquiry_id and not quote_has_other_contracts and not inquiry_has_other_quotes:
        inquiry = session.get(Inquiry, inquiry_id)
        if inquiry is not None:
            session.delete(inquiry)


def _stable_business_id(prefix: str, source: str) -> str:
    digest = hashlib.sha1(source.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}-{digest}"


def _contract_attachment_group(
    *,
    group_index: int,
    factory: str,
    product_name: str,
    lines: list[PurchaseOrderLineRecord],
    special_terms: list[str],
    defaults: dict[str, EffectiveAttachmentDefaults],
    product_defaults: dict[str, ProductAttachmentDefault],
    contract_templates: dict[str, ContractAttachmentTemplate],
    product_overrides: dict[str, ProductOverride],
    products: dict[str, Product],
    fallback_mark_text: str,
    fallback_mark_image_path: str,
    orders_by_id: dict[str, PurchaseOrderRecord] | None = None,
    color_unit_replacements: dict[str, str] | None = None,
) -> ContractAttachmentProductGroup:
    first_line = lines[0]
    product_override = product_overrides.get(first_line.product_id)
    product = products.get(first_line.product_id)
    group_values = _contract_attachment_group_values_for_lines(
        lines,
        defaults,
        contract_templates,
        orders_by_id=orders_by_id,
        fallback_mark_text=fallback_mark_text,
        fallback_mark_image_path=fallback_mark_image_path,
    )
    line_outputs = [
        _contract_attachment_line(
            line_index=index,
            line=line,
            special_terms=special_terms,
            attachment_default=_attachment_default_for_line(product_defaults, line),
            contract_template=_contract_template_for_line(contract_templates, line),
            product_override=product_overrides.get(line.product_id),
            product=products.get(line.product_id),
            order=(orders_by_id or {}).get(line.purchase_order_id),
            fallback_mark_text=fallback_mark_text,
            fallback_mark_image_path=fallback_mark_image_path,
            color_unit_replacements=color_unit_replacements,
        )
        for index, line in enumerate(lines, start=1)
    ]
    total_quantity, unit = _group_total_quantity(lines)
    product_category = _line_contract_attachment_category(first_line, product_override)
    group = ContractAttachmentProductGroup(
        group_id=f"contract-attachment-group-{group_index}",
        factory=factory,
        product_name=product_name or _line_chinese_product_name(first_line, product_override, product),
        product_category=product_category,
        delivery_date=_default_attachment_delivery_date(),
        delivery_place=str(group_values["delivery_place"]),
        color_quantity_note=str(group_values["color_quantity_note"]),
        show_color_quantity_note=bool(group_values["show_color_quantity_note"]),
        mark_text=str(group_values["mark_text"]),
        mark_image_path=str(group_values["mark_image_path"]),
        mark_image_paths=list(group_values.get("mark_image_paths") or []),
        side_mark_image_path=str(group_values["side_mark_image_path"]),
        side_mark_text=str(group_values["side_mark_text"]),
        side_mark_candidates=list(group_values.get("side_mark_candidates") or []),
        side_mark_selected=str(group_values.get("side_mark_selected") or ""),
        side_mark_image_candidates=list(group_values.get("side_mark_image_candidates") or []),
        side_mark_image_selected=str(group_values.get("side_mark_image_selected") or ""),
        total_quantity=total_quantity,
        unit=unit,
        subtotal_text=_group_subtotal_text(line_outputs),
        lines=line_outputs,
        packing_text=str(group_values["packing_text"]),
        packing_image_paths=list(group_values["packing_image_paths"]),
        quality_text=str(group_values["quality_text"]),
        other_requirements=list(group_values["other_requirements"]),
    )
    return group.model_copy(
        update={
            "source_baseline": _contract_attachment_group_source_baseline(
                group,
                field_sources=dict(group_values.get("field_sources") or {}),
            )
        }
    )


def _contract_attachment_document_other_requirements(
    *,
    special_terms: list[str],
    groups: list[ContractAttachmentProductGroup],
) -> list[ContractAttachmentRequirementRow]:
    rows: list[ContractAttachmentRequirementRow] = [
        ContractAttachmentRequirementRow(text=term.strip(), font_size=10, alignment="left")
        for term in special_terms
        if term.strip()
    ]
    # group.other_requirements is the attachment-level default resolved from the
    # same source chain as packing/quality. Product-line requirements remain on
    # line.requirements and are not aggregated here.
    for group in groups:
        rows.extend(
            requirement
            for requirement in group.other_requirements
            if requirement.text.strip()
        )
    unique_rows: list[ContractAttachmentRequirementRow] = []
    seen: set[tuple[str, int, bool, str]] = set()
    for row in rows:
        key = (row.text.strip(), row.font_size, bool(row.bold), row.alignment.strip())
        if not key[0] or key in seen:
            continue
        seen.add(key)
        unique_rows.append(row)
    return unique_rows


def _draft_with_selected_side_marks(
    draft: ContractAttachmentFromPurchaseOrderOutput,
) -> ContractAttachmentFromPurchaseOrderOutput:
    groups: list[ContractAttachmentProductGroup] = []
    for group in draft.groups:
        selected_text = _clean_text(group.side_mark_selected)
        selected_image = _clean_text(group.side_mark_image_selected)
        text_candidates = _unique_texts(group.side_mark_candidates)
        image_candidates = _unique_texts(group.side_mark_image_candidates)
        update: dict[str, object] = {}
        if len(text_candidates) > 1 and selected_text:
            update["side_mark_text"] = selected_text
            update["side_mark_selected"] = selected_text
        elif len(text_candidates) == 1:
            if not _clean_text(group.side_mark_text):
                update["side_mark_text"] = text_candidates[0]
            if not selected_text:
                update["side_mark_selected"] = text_candidates[0]
        if len(image_candidates) > 1 and selected_image:
            update["side_mark_image_path"] = selected_image
            update["side_mark_image_selected"] = selected_image
        elif len(image_candidates) == 1:
            if not _clean_text(group.side_mark_image_path):
                update["side_mark_image_path"] = image_candidates[0]
            if not selected_image:
                update["side_mark_image_selected"] = image_candidates[0]
        groups.append(group.model_copy(update=update) if update else group)
    return draft.model_copy(update={"groups": groups})


def _validate_contract_attachment_side_mark_selection(draft: ContractAttachmentFromPurchaseOrderOutput) -> None:
    for group in draft.groups:
        if len(_unique_texts(group.side_mark_candidates)) > 1 and not _clean_text(group.side_mark_selected):
            raise PurchaseOrderValidationError("请先在附页维护中选择侧唛后再生成")
        if len(_unique_texts(group.side_mark_image_candidates)) > 1 and not _clean_text(group.side_mark_image_selected):
            raise PurchaseOrderValidationError("请先在附页维护中选择侧唛后再生成")


def _contract_attachment_product_group_signature(
    line: PurchaseOrderLineRecord,
    attachment_default: EffectiveAttachmentDefaults | ProductAttachmentDefault | None,
    contract_template: ContractAttachmentTemplate | None,
    *,
    fallback_mark_text: str,
    fallback_mark_image_path: str,
) -> AttachmentGroupSignature:
    values = _contract_attachment_group_values(
        line,
        attachment_default,
        contract_template,
        fallback_mark_text=fallback_mark_text,
        fallback_mark_image_path=fallback_mark_image_path,
        include_defaults=False,
    )
    return AttachmentGroupSignature(
        packing_text=_template_text_without_slash_asset_references(values["packing_text"]),
        quality_text=_template_text_without_slash_asset_references(values["quality_text"]),
        other_requirements=tuple(
            (
                _template_text_without_slash_asset_references(requirement.text),
                requirement.font_size,
                bool(requirement.bold),
                _template_text(requirement.alignment),
            )
            for requirement in values["other_requirements"]
        ),
    )


def _find_compatible_contract_attachment_bucket(
    buckets: list[dict[str, object]],
    *,
    factory: str,
    product_category: str,
    group_signature: AttachmentGroupSignature,
) -> dict[str, object] | None:
    for bucket in buckets:
        if bucket["factory"] != factory or bucket["product_category"] != product_category:
            continue
        if attachment_group_signatures_are_compatible(
            bucket["group_signature"],
            group_signature,
        ):
            return bucket
    return None


def _merge_contract_attachment_group_signature(
    left: AttachmentGroupSignature,
    right: AttachmentGroupSignature,
) -> AttachmentGroupSignature:
    return merge_attachment_group_signatures(left, right)


def _contract_attachment_group_values_for_lines(
    lines: list[PurchaseOrderLineRecord],
    defaults: dict[str, EffectiveAttachmentDefaults],
    contract_templates: dict[str, ContractAttachmentTemplate],
    *,
    orders_by_id: dict[str, PurchaseOrderRecord] | None = None,
    fallback_mark_text: str,
    fallback_mark_image_path: str,
) -> dict[str, object]:
    first_line = lines[0]
    first_order = (orders_by_id or {}).get(first_line.purchase_order_id)
    values = _contract_attachment_group_values(
        first_line,
        _attachment_default_for_line(defaults, first_line),
        _contract_template_for_line(contract_templates, first_line),
        fallback_mark_text=_line_or_order_mark_text(first_line, first_order) or fallback_mark_text,
        fallback_mark_image_path=_line_or_order_mark_image_path(first_line, first_order) or fallback_mark_image_path,
        include_defaults=False,
    )
    field_sources = dict(values.get("field_sources") or {})
    side_mark_texts = _unique_texts([str(values.get("side_mark_text") or "")])
    side_mark_image_paths = _unique_texts([str(values.get("side_mark_image_path") or "")])
    mark_texts = _unique_texts([str(values.get("mark_text") or "")])
    mark_image_paths = _unique_texts([str(values.get("mark_image_path") or "")])
    values["packing_image_paths"] = _unique_texts([str(path) for path in values.get("packing_image_paths") or []])
    for line in lines[1:]:
        order = (orders_by_id or {}).get(line.purchase_order_id)
        candidate = _contract_attachment_group_values(
            line,
            _attachment_default_for_line(defaults, line),
            _contract_template_for_line(contract_templates, line),
            fallback_mark_text=_line_or_order_mark_text(line, order) or fallback_mark_text,
            fallback_mark_image_path=_line_or_order_mark_image_path(line, order) or fallback_mark_image_path,
            include_defaults=False,
        )
        candidate_sources = dict(candidate.get("field_sources") or {})
        values["packing_image_paths"] = _unique_texts(
            [
                *[str(path) for path in values.get("packing_image_paths") or []],
                *[str(path) for path in candidate.get("packing_image_paths") or []],
            ]
        )
        field_sources["packing_image_paths"] = _merge_attachment_field_source(
            field_sources.get("packing_image_paths"),
            candidate_sources.get("packing_image_paths"),
        )
        for key in ("packing_text", "quality_text"):
            if not _group_value_present(values[key]) and _group_value_present(candidate[key]):
                values[key] = candidate[key]
                if candidate_sources.get(key):
                    field_sources[key] = candidate_sources[key]
            elif _template_text_without_slash_asset_references(
                values[key]
            ) == _template_text_without_slash_asset_references(candidate[key]) and _slash_asset_reference_count(
                candidate[key]
            ) > _slash_asset_reference_count(values[key]):
                values[key] = candidate[key]
                if candidate_sources.get(key):
                    field_sources[key] = candidate_sources[key]
        if not _group_value_present(values["other_requirements"]) and _group_value_present(
            candidate["other_requirements"]
        ):
            values["other_requirements"] = candidate["other_requirements"]
            if candidate_sources.get("other_requirements"):
                field_sources["other_requirements"] = candidate_sources["other_requirements"]
        for key in ("side_mark_text", "side_mark_image_path"):
            field_sources[key] = _merge_attachment_field_source(
                field_sources.get(key),
                candidate_sources.get(key),
            )
        side_mark_texts.extend(_unique_texts([str(candidate.get("side_mark_text") or "")]))
        side_mark_image_paths.extend(_unique_texts([str(candidate.get("side_mark_image_path") or "")]))
        mark_texts.extend(_unique_texts([str(candidate.get("mark_text") or "")]))
        mark_image_paths.extend(_unique_texts([str(candidate.get("mark_image_path") or "")]))
    defaulted = _contract_attachment_group_values(
        first_line,
        _attachment_default_for_line(defaults, first_line),
        _contract_template_for_line(contract_templates, first_line),
        fallback_mark_text=_line_or_order_mark_text(first_line, first_order) or fallback_mark_text,
        fallback_mark_image_path=_line_or_order_mark_image_path(first_line, first_order) or fallback_mark_image_path,
        include_defaults=True,
    )
    for key in ("packing_text", "quality_text"):
        if not _group_value_present(values[key]):
            values[key] = defaulted[key]
            default_source = dict(defaulted.get("field_sources") or {}).get(key)
            if default_source:
                field_sources[key] = default_source
    side_mark_text_candidates = _unique_texts(side_mark_texts)
    side_mark_image_candidates = _unique_texts(side_mark_image_paths)
    values["side_mark_candidates"] = side_mark_text_candidates
    values["side_mark_image_candidates"] = side_mark_image_candidates
    if len(side_mark_text_candidates) == 1:
        values["side_mark_text"] = side_mark_text_candidates[0]
        values["side_mark_selected"] = side_mark_text_candidates[0]
    elif len(side_mark_text_candidates) > 1:
        values["side_mark_text"] = ""
        values["side_mark_selected"] = ""
    else:
        values["side_mark_text"] = ""
        values["side_mark_selected"] = ""
    if len(side_mark_image_candidates) == 1:
        values["side_mark_image_path"] = side_mark_image_candidates[0]
        values["side_mark_image_selected"] = side_mark_image_candidates[0]
    elif len(side_mark_image_candidates) > 1:
        values["side_mark_image_path"] = ""
        values["side_mark_image_selected"] = ""
    else:
        values["side_mark_image_path"] = ""
        values["side_mark_image_selected"] = ""
    if mark_texts:
        values["mark_text"] = "\n\n".join(_unique_texts(mark_texts))
    if mark_image_paths:
        values["mark_image_path"] = mark_image_paths[0]
        values["mark_image_paths"] = _unique_texts(mark_image_paths)
    else:
        values["mark_image_paths"] = []
    values["field_sources"] = field_sources
    return values


def _group_value_present(value: object) -> bool:
    if isinstance(value, list):
        return bool(value)
    return bool(str(value).strip()) if value is not None else False


def _merge_attachment_field_source(
    current: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
) -> dict[str, Any]:
    if not current:
        return candidate or {}
    if not candidate or candidate == current:
        return current
    sources: list[dict[str, Any]] = []
    for source in [*current.get("sources", [current]), *candidate.get("sources", [candidate])]:
        normalized = {
            "source": source.get("source"),
            "source_id": source.get("source_id"),
            "source_updated_at": source.get("source_updated_at"),
        }
        if normalized not in sources:
            sources.append(normalized)
    if len(sources) == 1:
        return sources[0]
    return {
        "source": "merged",
        "source_id": None,
        "source_updated_at": None,
        "sources": sources,
    }


def _contract_attachment_group_values(
    line: PurchaseOrderLineRecord,
    attachment_default: EffectiveAttachmentDefaults | ProductAttachmentDefault | None,
    contract_template: ContractAttachmentTemplate | None,
    *,
    fallback_mark_text: str,
    fallback_mark_image_path: str,
    include_defaults: bool = True,
) -> dict[str, object]:
    snapshot = line.snapshot or {}
    tracks_edited_fields = _snapshot_tracks_edited_fields(snapshot)
    field_sources = _effective_attachment_field_sources(attachment_default)
    local_packing_text = _line_snapshot_text(line, "packing_text", "packingRequirement", default="")
    if _field_is_edited(snapshot, "packing_text"):
        packing_text = local_packing_text
        field_sources["packing_text"] = _purchase_snapshot_field_source(line)
    elif not tracks_edited_fields and local_packing_text:
        packing_text = local_packing_text
        field_sources["packing_text"] = _purchase_snapshot_field_source(line)
    else:
        packing_text = (
            _shared_attachment_value(attachment_default, "packing_text")
            or (contract_template.packing_text if contract_template is not None else None)
            or ""
        )
    local_quality_text = _line_snapshot_text(line, "quality_text", "qualityRequirement", default="")
    if _field_is_edited(snapshot, "quality_text"):
        quality_text = local_quality_text
        field_sources["quality_text"] = _purchase_snapshot_field_source(line)
    elif not tracks_edited_fields and local_quality_text:
        quality_text = local_quality_text
        field_sources["quality_text"] = _purchase_snapshot_field_source(line)
    else:
        quality_text = (
            _shared_attachment_value(attachment_default, "quality_text")
            or (contract_template.quality_text if contract_template is not None else None)
            or ""
        )
    group_color_detail = _line_snapshot_text(line, "color_detail", "colorDetail", "colors", default="")
    resolved_show_color_note = _shared_attachment_value(attachment_default, "show_color_quantity_note")
    show_color_note = (
        resolved_show_color_note
        if resolved_show_color_note is not None
        else contract_template.show_color_quantity_note if contract_template is not None else bool(group_color_detail)
    )
    packing_image_paths = _shared_attachment_value(attachment_default, "packing_image_paths") or _line_snapshot_list(
        line,
        "packing_image_paths",
        "packingImages",
    )
    if packing_image_paths and not _shared_attachment_value(attachment_default, "packing_image_paths"):
        field_sources["packing_image_paths"] = _purchase_snapshot_field_source(line)
    return {
        "delivery_place": _shared_attachment_value(attachment_default, "delivery_place")
        or (contract_template.delivery_place if contract_template else None)
        or DEFAULT_DELIVERY_PLACE,
        "color_quantity_note": _shared_attachment_value(attachment_default, "color_quantity_note")
        or (contract_template.color_quantity_note if contract_template else None)
        or CONTRACT_ATTACHMENT_COLOR_NOTE,
        "show_color_quantity_note": bool(show_color_note),
        "packing_text": packing_text or (DEFAULT_PACKING_TEXT if include_defaults else ""),
        "packing_image_paths": packing_image_paths,
        "quality_text": quality_text or (DEFAULT_QUALITY_TEXT if include_defaults else ""),
        "other_requirements": _contract_attachment_other_requirement_rows(contract_template, attachment_default),
        "mark_text": _line_snapshot_text(line, "mark", "shipping_mark", "markText", default="")
        or fallback_mark_text,
        "mark_image_path": _line_snapshot_text(
            line,
            "mark_image_path",
            "markImagePath",
            "mark_image_url",
            "markImageUrl",
            default="",
        )
        or fallback_mark_image_path,
        "mark_image_paths": _unique_texts(
            [
                _line_snapshot_text(line, "mark_image_path", "markImagePath", "mark_image_url", "markImageUrl", default=""),
                fallback_mark_image_path,
            ]
        ),
        "side_mark_image_path": _shared_attachment_value(attachment_default, "side_mark_image_path") or "",
        "side_mark_text": _shared_attachment_value(attachment_default, "side_mark_text")
        or (contract_template.side_mark_text if contract_template else None)
        or "",
        "field_sources": field_sources,
    }


def _contract_attachment_other_requirement_rows(
    contract_template: ContractAttachmentTemplate | None,
    attachment_default: EffectiveAttachmentDefaults | ProductAttachmentDefault | None,
) -> list[ContractAttachmentRequirementRow]:
    raw_requirements = _shared_attachment_value(attachment_default, "other_requirements")
    if raw_requirements:
        rows = [
            ContractAttachmentRequirementRow.model_validate(requirement)
            for requirement in raw_requirements
            if str(requirement.get("text", "")).strip()
        ]
        if rows:
            return rows
    if contract_template is None or not contract_template.other_requirements_text:
        return []
    return [
        ContractAttachmentRequirementRow(text=line.strip(), font_size=10, bold=False, alignment="left")
        for line in contract_template.other_requirements_text.splitlines()
        if line.strip()
    ]


def _shared_attachment_value(
    attachment_default: EffectiveAttachmentDefaults | ProductAttachmentDefault | None,
    field_name: str,
) -> Any:
    if attachment_default is None:
        return None
    value = getattr(attachment_default, field_name, None)
    if isinstance(attachment_default, EffectiveAttachmentDefaults):
        return value.value if value is not None else None
    return value


def _effective_attachment_field_sources(
    attachment_default: EffectiveAttachmentDefaults | ProductAttachmentDefault | None,
) -> dict[str, dict[str, Any]]:
    if not isinstance(attachment_default, EffectiveAttachmentDefaults):
        return {}
    return {
        field_name: {
            "source": metadata["source"],
            "source_id": metadata["source_id"],
            "source_updated_at": metadata["source_updated_at"],
        }
        for field_name, metadata in attachment_default.as_dict().items()
    }


def _purchase_snapshot_field_source(line: PurchaseOrderLineRecord) -> dict[str, Any]:
    return {
        "source": "purchase_snapshot",
        "source_id": line.id,
        "source_updated_at": None,
    }


def _contract_attachment_product_requirement_rows(
    attachment_default: ProductAttachmentDefault | None,
) -> list[ContractAttachmentRequirementRow]:
    if attachment_default is None or not attachment_default.product_requirements:
        return []
    return [
        ContractAttachmentRequirementRow.model_validate(requirement)
        for requirement in attachment_default.product_requirements
        if str(requirement.get("text", "")).strip()
    ]


def _line_product_requirement_text(
    line: PurchaseOrderLineRecord,
    attachment_default: ProductAttachmentDefault | None,
) -> str:
    return "\n".join(requirement.text for requirement in _line_product_requirement_rows(line, attachment_default))


def _line_product_requirement_rows(
    line: PurchaseOrderLineRecord,
    attachment_default: ProductAttachmentDefault | None,
) -> list[ContractAttachmentRequirementRow]:
    snapshot = line.snapshot or {}
    local_text_present = "product_requirement_text" in snapshot
    use_local_text = _field_is_edited(snapshot, "product_requirement") or (
        not _snapshot_tracks_edited_fields(snapshot) and local_text_present
    )
    if not use_local_text:
        return _contract_attachment_product_requirement_rows(attachment_default)
    return [
        ContractAttachmentRequirementRow(text=text.strip(), font_size=10, bold=False, alignment="left")
        for text in str(snapshot.get("product_requirement_text") or "").splitlines()
        if text.strip()
    ]


def _template_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _template_text_without_slash_asset_references(value: object) -> str:
    return strip_slash_asset_references(_template_text(value)).strip()


def _slash_asset_reference_count(value: object) -> int:
    return len(extract_slash_asset_references(_template_text(value)))


def _contract_attachment_line(
    *,
    line_index: int,
    line: PurchaseOrderLineRecord,
    special_terms: list[str],
    attachment_default: ProductAttachmentDefault | None,
    contract_template: ContractAttachmentTemplate | None,
    product_override: ProductOverride | None,
    product: Product | None,
    fallback_mark_text: str,
    fallback_mark_image_path: str,
    order: PurchaseOrderRecord | None = None,
    color_unit_replacements: dict[str, str] | None = None,
) -> ContractAttachmentSpecificationLine:
    moq_remark = _line_moq_remark(line, product_override)
    requirements = _line_product_requirement_rows(line, attachment_default)
    package_count = _line_snapshot_text(line, "packages", "cartons", "outer_cartons", default="")
    package_unit = _line_snapshot_text(line, "package_unit", "packageUnit", default="")
    subtotal_text = _line_snapshot_text(line, "subtotal_text", "subtotalText", default="")
    if not subtotal_text:
        if package_count:
            subtotal_text = f"小计 {package_count}{package_unit}".strip()
        else:
            subtotal_text = f"小计 {_display_quantity(line.quantity)}{line.unit}".strip()
    return ContractAttachmentSpecificationLine(
        line_id=line.id,
        purchase_order_id=line.purchase_order_id,
        purchase_order_no=order.purchase_order_no if order is not None else "",
        order_no=_purchase_order_business_order_no(order) if order is not None else "",
        product_id=line.product_id,
        item_no=line.item_no,
        specification=_line_chinese_specification(line, product_override, product),
        chinese_packing=_line_chinese_packing(line, product_override, product),
        quantity=_display_quantity(line.quantity),
        unit=line.unit,
        outer_count=package_count,
        mark=_line_or_order_mark_text(line, order) or fallback_mark_text,
        mark_image_path=_line_or_order_mark_image_path(line, order) or fallback_mark_image_path,
        image_paths=_contract_attachment_line_image_paths(line, attachment_default),
        image_urls=_line_snapshot_list(line, "photo_urls", "photoUrls", "image_urls", "imageUrls"),
        requirements=requirements,
        # 颜色清单来自 PI，先本地化转换（英文颜色/单位→中文、三位色号加 B）再填入附页。
        color_detail=transform_color_list(
            _line_snapshot_text(line, "color_detail", "colorDetail", "colors", default=""),
            unit_replacements=color_unit_replacements,
        ),
        subtotal_text=subtotal_text,
        moq_remark=moq_remark,
        estimated_gross_weight=_line_snapshot_text(
            line,
            "gross_weight",
            "grossWeight",
            "estimated_gross_weight",
            "estimatedGrossWeight",
            default="",
        ),
        estimated_net_weight=_line_snapshot_text(
            line,
            "net_weight",
            "netWeight",
            "estimated_net_weight",
            "estimatedNetWeight",
            default="",
        ),
        source_pi_sequence=_purchase_line_source_pi_sequence(line),
        readded_at=_purchase_line_readded_at(line),
    )


def _contract_attachment_line_image_paths(
    line: PurchaseOrderLineRecord,
    attachment_default: ProductAttachmentDefault | None,
) -> list[str]:
    # 规则：PI 行有「自定义图片」就用 PI 的；没有自定义则用产品本身的默认图，且只取一张
    # （产品本身图一般只有一张，避免把「产品默认图 + PI 自定义图」或产品多张图凑成一行多张）。
    # 约定：`PRODUCTS/` 前缀 = 产品库自带默认图；非该前缀 = 运营在 PI 行上传的自定义图。
    line_images = _unique_texts(_line_snapshot_list(line, "photos", "photoUrls", "image_paths", "images", "photoPaths"))
    custom_images = [path for path in line_images if not path.strip().upper().startswith("PRODUCTS/")]
    if custom_images:
        return custom_images
    if line_images:
        return line_images[:1]
    return []


def _line_product_name(line: PurchaseOrderLineRecord) -> str:
    return line.product_name or _line_snapshot_text(line, "product_name", "english_name", default=line.item_no)


def _line_chinese_product_name(
    line: PurchaseOrderLineRecord,
    product_override: ProductOverride | None = None,
    product: Product | None = None,
) -> str:
    snapshot = line.snapshot or {}
    local_name = _line_snapshot_text(line, "chinese_name", "chineseName", "chn_name", "product_chinese_name", default="")
    product_name = _first_text(
        product_override.chinese_name if product_override else None,
        product.chinese_name if product else None,
    )
    if _field_is_edited(snapshot, "chinese_product_name"):
        return local_name
    # 历史数据里 chinese_name 常被填成英文品名本身（如「Cotton Lace」「Stone Claw chain」），
    # 而采购行快照里的这个英文回退值优先级最高，会把产品主数据里正确的中文名挡住。
    # 因此优先返回「不等于英文品名」的候选，让真正的中文胜出；只有当所有候选都只是英文回退时，
    # 才退回第一个非空值（说明该产品确实还没有中文名）。
    english_refs = {
        ref.strip().casefold()
        for ref in (
            line.product_name or "",
            _line_snapshot_text(line, "product_name", "english_name", default=""),
            (product_override.display_name or "") if product_override else "",
        )
        if ref and ref.strip()
    }
    if not _snapshot_tracks_edited_fields(snapshot) and local_name:
        if local_name.casefold() not in english_refs or not product_name:
            return local_name
    return product_name


def _group_chinese_product_name(
    lines: list[PurchaseOrderLineRecord],
    product_overrides: dict[str, ProductOverride],
    products: dict[str, Product],
) -> str:
    names = _unique_texts(
        _line_chinese_product_name(line, product_overrides.get(line.product_id), products.get(line.product_id))
        for line in lines
    )
    return " / ".join(names)


def _line_contract_attachment_category(
    line: PurchaseOrderLineRecord,
    product_override: ProductOverride | None = None,
) -> str:
    return product_override.category.strip() if product_override is not None and product_override.category else ""


def _line_chinese_specification(
    line: PurchaseOrderLineRecord,
    product_override: ProductOverride | None = None,
    product: Product | None = None,
) -> str:
    specification = _line_snapshot_text(
        line,
        "chinese_specification",
        "chineseSpecification",
        "chn_specification",
        "CHNSpecification",
        default="",
    )
    if not specification:
        specification = _line_snapshot_text(
            line,
            "display_specification",
            "displaySpecification",
            "specification",
            default="",
        )
    snapshot = line.snapshot or {}
    if _field_is_edited(snapshot, "specification"):
        return specification
    product_specification = _first_text(
        product_override.chinese_specification if product_override else None,
        product_override.display_specification if product_override else None,
        _product_raw_text(product, "CHNSpecification", "chinese_specification"),
    )
    if product_specification:
        return product_specification
    if not _snapshot_tracks_edited_fields(snapshot) and specification:
        return specification
    return ""


def _line_chinese_packing(
    line: PurchaseOrderLineRecord,
    product_override: ProductOverride | None = None,
    product: Product | None = None,
) -> str:
    packing = _line_snapshot_text(
        line,
        "chinese_packing",
        "chinesePacking",
        "chn_packing",
        "CHNPacking",
        default="",
    )
    snapshot = line.snapshot or {}
    if _field_is_edited(snapshot, "chinese_packing"):
        return packing
    product_packing = _first_text(
        product_override.chinese_packing if product_override else None,
        product_override.packing if product_override else None,
        product.packing if product else None,
    )
    if product_packing:
        return product_packing
    if not _snapshot_tracks_edited_fields(snapshot) and packing:
        return packing
    return ""


def _product_raw_text(product: Product | None, *keys: str) -> str:
    if product is None:
        return ""
    return _snapshot_first_text(product.raw_snapshot or {}, *keys)


def _line_moq_remark(
    line: PurchaseOrderLineRecord,
    product_override: ProductOverride | None = None,
) -> str:
    local_moq = _line_snapshot_text(line, "moq_remark", "moqRemark", "moq", default="")
    snapshot = line.snapshot or {}
    if _field_is_edited(snapshot, "moq_remark"):
        return local_moq
    if product_override is not None and product_override.moq_remark:
        return product_override.moq_remark.strip()
    if not _snapshot_tracks_edited_fields(snapshot) and local_moq:
        return local_moq
    return ""


def _first_text(*values: object) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text.upper() != "NULL":
            return text
    return ""


def _line_snapshot_text(line: PurchaseOrderLineRecord, *keys: str, default: str = "") -> str:
    value = _snapshot_lookup(line.snapshot or {}, *keys)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _line_snapshot_list(line: PurchaseOrderLineRecord, *keys: str) -> list[str]:
    value = _snapshot_lookup(line.snapshot or {}, *keys)
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]
    return [str(value).strip()]


def _purchase_order_snapshot_value(order: PurchaseOrderRecord, *keys: str, default: str = "") -> str:
    value = _snapshot_lookup(order.snapshot or {}, *keys)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _snapshot_lookup(snapshot: dict, *keys: str):
    for key in keys:
        if key in snapshot:
            return snapshot[key]
        for value in snapshot.values():
            if isinstance(value, dict):
                nested = _snapshot_lookup(value, key)
                if nested is not None:
                    return nested
    return None


def _group_total_quantity(
    lines: list[PurchaseOrderLineRecord] | list[ContractAttachmentSpecificationLine],
) -> tuple[str, str]:
    units = {line.unit for line in lines}
    if len(units) != 1:
        return "多单位明细见上方", ""
    try:
        total = sum((Decimal(line.quantity) for line in lines), Decimal("0"))
        if not total.is_finite():
            raise InvalidOperation
        return _display_quantity(total), lines[0].unit
    except InvalidOperation as exc:
        raise PurchaseOrderValidationError("无法重新合计剩余明细，请先核对附页中的数量") from exc


def _group_subtotal_text(lines: list[ContractAttachmentSpecificationLine]) -> str:
    subtotals = [line.subtotal_text for line in lines if line.subtotal_text]
    return "；".join(subtotals)


def _default_attachment_delivery_date() -> str:
    return (datetime.now(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=35)).isoformat()


def _clean_text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _fit_column_text(value: str | None, limit: int) -> str | None:
    """Fit defensive metadata copies into fixed-width columns.

    Full business values stay in JSON snapshots; these columns are lookup and
    compatibility metadata, so truncating them prevents database write failures.
    """
    if value is None:
        return None
    text = str(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _fit_file_name(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    stem, separator, suffix = value.rpartition(".")
    extension = f".{suffix}" if separator else ""
    source_stem = stem if separator else value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    prefix_limit = max(1, limit - len(extension) - len(digest) - 1)
    return f"{source_stem[:prefix_limit]}-{digest}{extension}"


def _mark_cache_key(mark_text: str) -> str:
    if not mark_text.strip():
        return ""
    return hashlib.sha1(mark_text.strip().encode("utf-8")).hexdigest()[:16]
