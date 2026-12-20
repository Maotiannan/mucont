from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Callable, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.file_storage.models import (
    StorageFileReplicaRecord,
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
)
from mu_contract_api.modules.file_storage.repository import link_version
from mu_contract_api.modules.file_storage.schemas import FileOwner
from mu_contract_api.modules.muledger_order_feed.models import (
    MuLedgerOrderEvent,
    MuLedgerOrderProjection,
)
from mu_contract_api.modules.muledger_order_feed.service import (
    record_deactivation_in_transaction,
    record_formal_generation_in_transaction,
    record_order_change_in_transaction,
)
from mu_contract_api.modules.platform.models import AuditLogRecord, StorageObjectRecord
from mu_contract_api.modules.products.catalog import customer_quote_line_key
from mu_contract_api.modules.products.models import Product, ProductCustomerQuotePrice
from mu_contract_api.modules.real_flow.models import (
    BusinessPiGenerationVersion,
    BusinessPiRecord,
    BusinessWorkflowRun,
)
from mu_contract_api.modules.real_flow.schemas import BusinessPiDraftInput
from mu_contract_api.modules.real_flow.service import (
    _link_pi_image_versions,
    _normalize_pi_lines,
    _pi_payload_without_line_lock_fields,
    _pi_source_content_hash,
    compute_pi_snapshot_for_record,
)


BEIJING_TZ = ZoneInfo("Asia/Shanghai")


class PiRecordExpectation(BaseModel):
    pi_id: str = Field(min_length=1, max_length=64)
    order_no: str = Field(min_length=1, max_length=128)
    total_amount: str
    line_count: int = Field(ge=0)
    updated_at: datetime
    pi_payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    generated_files_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    projection_source_version: int = Field(ge=1)
    projection_last_event_cursor: int = Field(ge=1)
    current_pdf_storage_object_id: str | None = None
    current_pdf_version_id: str | None = None
    current_xlsx_storage_object_id: str | None = None
    current_xlsx_version_id: str | None = None


class PiRecoveryTotals(BaseModel):
    total_amount: str
    total_packages: str
    total_volume: str
    total_gross_weight: str
    total_net_weight: str


class PiRecoveryFile(BaseModel):
    role: Literal["pdf", "xlsx"]
    storage_object_id: str = Field(min_length=1, max_length=36)
    version_id: str = Field(min_length=1, max_length=36)
    storage_path: str = Field(min_length=1, max_length=512)
    file_name: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=128)
    byte_size: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    first_replica: Literal["nas", "r2"]
    required_verified_replicas: list[Literal["nas", "r2"]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_replicas(self) -> PiRecoveryFile:
        if len(self.required_verified_replicas) != len(set(self.required_verified_replicas)):
            raise ValueError("required file replicas must be unique")
        if self.first_replica not in self.required_verified_replicas:
            raise ValueError("first replica must be included in required verified replicas")
        return self


class PiQuoteEvidence(BaseModel):
    pi_line_id: str = Field(min_length=1, max_length=128)
    product_id: str = Field(min_length=1, max_length=64)
    customer_key: str = Field(min_length=1, max_length=255)
    unit_price: Decimal
    currency: str = Field(min_length=1, max_length=8)


class PiImageEvidence(BaseModel):
    pi_line_id: str = Field(min_length=1, max_length=128)
    storage_path: str = Field(min_length=1, max_length=512)
    storage_object_id: str = Field(min_length=1, max_length=36)
    version_id: str = Field(min_length=1, max_length=36)
    byte_size: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    required_verified_replicas: list[Literal["nas", "r2"]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_replicas(self) -> PiImageEvidence:
        if len(self.required_verified_replicas) != len(set(self.required_verified_replicas)):
            raise ValueError("required image replicas must be unique")
        return self


class PiRecoveryTarget(BaseModel):
    pi_id: str = Field(min_length=1, max_length=64)
    source_pi_id: str = Field(min_length=1, max_length=64)
    source_generation_event_cursor: int = Field(ge=1)
    source_generation_version: int = Field(ge=1)
    status: str = Field(min_length=1, max_length=64)
    created_by_account_id: str | None = Field(default=None, max_length=64)
    record_created_at: datetime
    feed_pi_created_at: datetime
    generated_at: datetime
    pi: BusinessPiDraftInput
    expected_totals: PiRecoveryTotals
    snapshot_extensions: dict[str, Any] = Field(default_factory=dict)
    files: list[PiRecoveryFile] = Field(min_length=2, max_length=2)
    image_evidence: list[PiImageEvidence] = Field(min_length=1)
    quote_evidence: list[PiQuoteEvidence] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_target(self) -> PiRecoveryTarget:
        if (
            self.record_created_at.tzinfo is not None
            and self.record_created_at.utcoffset() is not None
        ):
            raise ValueError("record creation time must preserve the timezone-naive database value")
        if self.feed_pi_created_at.tzinfo is None or self.feed_pi_created_at.utcoffset() is None:
            raise ValueError("feed PI creation time must be timezone-aware")
        if self.generated_at.tzinfo is None or self.generated_at.utcoffset() is None:
            raise ValueError("generation time must be timezone-aware")
        record_instant = self.record_created_at.replace(tzinfo=BEIJING_TZ).astimezone(UTC)
        feed_instant = self.feed_pi_created_at.astimezone(UTC)
        if _truncate_to_milliseconds(record_instant) != _truncate_to_milliseconds(feed_instant):
            raise ValueError("record and feed PI creation times must describe the same instant")
        roles = [file.role for file in self.files]
        if sorted(roles) != ["pdf", "xlsx"]:
            raise ValueError("recovered PI must have exactly one PDF and one XLSX")
        if not self.pi.order_no.strip():
            raise ValueError("recovered PI ORDER NO must not be blank")
        line_ids = [str(line.line_id or "").strip() for line in self.pi.lines]
        if not line_ids or any(not line_id for line_id in line_ids):
            raise ValueError("every recovered PI line must retain its historic line ID")
        if len(line_ids) != len(set(line_ids)):
            raise ValueError("recovered PI line IDs must be unique")
        evidence_ids = [item.pi_line_id for item in self.quote_evidence]
        if set(evidence_ids) != set(line_ids):
            raise ValueError("quote evidence must cover every recovered PI line exactly")
        expected_images = {
            (str(line.line_id), path.strip())
            for line in self.pi.lines
            for path in line.image_paths
            if path.strip()
        }
        image_evidence = [
            (item.pi_line_id, item.storage_path.strip()) for item in self.image_evidence
        ]
        if len(image_evidence) != len(set(image_evidence)):
            raise ValueError("image evidence entries must be unique")
        if set(image_evidence) != expected_images:
            raise ValueError("image evidence must cover every recovered PI line image exactly")
        return self


class PiIdentityRecoveryManifest(BaseModel):
    schema_version: Literal[1]
    incident_id: str = Field(min_length=1, max_length=128)
    survivor: PiRecordExpectation
    obsolete: PiRecordExpectation
    recovery: PiRecoveryTarget

    @model_validator(mode="after")
    def validate_identities(self) -> PiIdentityRecoveryManifest:
        ids = {self.survivor.pi_id, self.obsolete.pi_id, self.recovery.pi_id}
        if len(ids) != 3:
            raise ValueError("survivor, obsolete and recovered PI IDs must be distinct")
        if _normalize_order_no(self.survivor.order_no) != _normalize_order_no(
            self.obsolete.order_no
        ):
            raise ValueError("survivor and obsolete PI must describe the same ORDER NO collision")
        if _normalize_order_no(self.recovery.pi.order_no) == _normalize_order_no(
            self.survivor.order_no
        ):
            raise ValueError("recovered PI ORDER NO must differ from the collided ORDER NO")
        return self


def repair_pi_identity_collision(
    session_factory: sessionmaker[Session],
    *,
    manifest: PiIdentityRecoveryManifest,
    apply: bool,
    now: datetime | None = None,
    before_commit: Callable[[], None] | None = None,
) -> dict[str, Any]:
    repaired_at = _as_aware_utc(now or datetime.now(UTC))
    session = session_factory()
    try:
        survivor = _locked_pi_record(session, manifest.survivor.pi_id)
        recovered = _locked_pi_record(session, manifest.recovery.pi_id)
        obsolete = _locked_pi_record(session, manifest.obsolete.pi_id)

        _assert_record_matches(
            survivor,
            manifest.survivor,
            session=session,
            label="保留 PI",
        )
        if recovered is not None:
            if obsolete is not None:
                raise RuntimeError("恢复 PI 已存在，但待删除的旧 PI 仍存在，拒绝继续")
            _assert_recovered_record(session, recovered, manifest=manifest)
            session.rollback()
            return _report(
                manifest, mode="apply" if apply else "dry-run", status="already_recovered"
            )

        _assert_record_matches(
            obsolete,
            manifest.obsolete,
            session=session,
            label="待删除 PI",
        )
        _assert_collision_set(session, manifest)
        target_owner = session.scalar(
            select(BusinessPiRecord).where(
                func.upper(func.trim(BusinessPiRecord.order_no))
                == _normalize_order_no(manifest.recovery.pi.order_no)
            )
        )
        if target_owner is not None:
            raise RuntimeError(
                f"待恢复 ORDER NO {manifest.recovery.pi.order_no.strip()} 已被 PI {target_owner.id} 使用"
            )

        normalized_pi, clean_payload, snapshot, source_content_hash = _validated_recovery_payload(
            manifest.recovery
        )
        _assert_historical_generation(session, manifest, source_content_hash=source_content_hash)
        _assert_quote_evidence(session, manifest.recovery, normalized_pi=normalized_pi)
        _assert_file_evidence(session, manifest.recovery, already_recovered=False)
        _assert_image_evidence(session, manifest.recovery, already_recovered=False)

        if not apply:
            session.rollback()
            return _report(manifest, mode="dry-run", status="ready")

        if (
            record_deactivation_in_transaction(
                session,
                pi_id=manifest.obsolete.pi_id,
                reason="PI_DELETED",
                occurred_at=repaired_at,
            )
            is None
        ):
            raise RuntimeError("旧 PI 的 MU Ledger 停用事件写入失败")
        obsolete_workflow = session.get(BusinessWorkflowRun, manifest.obsolete.pi_id)
        if obsolete_workflow is not None:
            raise RuntimeError("待删除 PI 存在未列入恢复清单的工作流记录")
        session.delete(obsolete)
        session.flush()

        generated_files = _generated_file_payloads(
            manifest.recovery,
            source_content_hash=source_content_hash,
        )
        record_created_at = manifest.recovery.record_created_at
        generated_at = _as_database_naive_utc(manifest.recovery.generated_at)
        recovered = BusinessPiRecord(
            id=manifest.recovery.pi_id,
            order_no=normalized_pi.order_no,
            customer_name=normalized_pi.customer.name,
            status=manifest.recovery.status,
            total_amount=snapshot["total_amount"],
            purchase_contract_no=None,
            remark=None,
            price_changed_since_generation=False,
            pi_payload=clean_payload,
            snapshot=snapshot,
            generated_files=generated_files,
            current_pdf_storage_object_id=_file_for_role(
                manifest.recovery, "pdf"
            ).storage_object_id,
            current_pdf_version_id=_file_for_role(manifest.recovery, "pdf").version_id,
            current_xlsx_storage_object_id=_file_for_role(
                manifest.recovery, "xlsx"
            ).storage_object_id,
            current_xlsx_version_id=_file_for_role(manifest.recovery, "xlsx").version_id,
            created_by_account_id=manifest.recovery.created_by_account_id,
            created_at=record_created_at,
            updated_at=generated_at,
        )
        session.add(recovered)
        session.add(
            BusinessWorkflowRun(
                id=manifest.recovery.pi_id,
                workflow_kind="pi",
                business_key=normalized_pi.order_no,
                status="generated",
                snapshot=deepcopy(snapshot),
                generated_files=deepcopy(generated_files),
                created_by_account_id=manifest.recovery.created_by_account_id,
                created_at=generated_at,
                updated_at=generated_at,
            )
        )
        session.flush()

        for file in manifest.recovery.files:
            storage_object = session.get(StorageObjectRecord, file.storage_object_id)
            assert storage_object is not None
            storage_object.linked_object_type = "business_pi"
            storage_object.linked_object_id = manifest.recovery.pi_id
            storage_object.updated_at = repaired_at.isoformat()
            link_version(
                session,
                version_id=file.version_id,
                owner=FileOwner(
                    object_type="business_pi",
                    object_id=manifest.recovery.pi_id,
                    role=file.role,
                ),
                now=repaired_at,
            )

        _link_pi_image_versions(
            session,
            pi_id=manifest.recovery.pi_id,
            pi_payload=clean_payload,
        )
        if (
            record_order_change_in_transaction(
                session,
                pi_id=manifest.recovery.pi_id,
                order_no=normalized_pi.order_no,
                previous_order_no=None,
                pi_created_at=_as_aware_utc(manifest.recovery.feed_pi_created_at),
                occurred_at=repaired_at,
            )
            is None
        ):
            raise RuntimeError("恢复 PI 的 MU Ledger 关联事件写入失败")
        if (
            record_formal_generation_in_transaction(
                session,
                pi_id=manifest.recovery.pi_id,
                order_no=normalized_pi.order_no,
                pi_created_at=_as_aware_utc(manifest.recovery.feed_pi_created_at),
                amount=snapshot["total_amount"],
                currency=normalized_pi.currency,
                generation_run_id=manifest.recovery.pi_id,
                generated_at=_as_aware_utc(manifest.recovery.generated_at),
            )
            is None
        ):
            raise RuntimeError("恢复 PI 的 MU Ledger 正式金额事件写入失败")

        _append_generation_history_if_available(
            session,
            manifest=manifest,
            pi_payload=clean_payload,
            snapshot=snapshot,
            generated_files=generated_files,
            source_content_hash=source_content_hash,
        )
        session.add(
            AuditLogRecord(
                id=str(uuid4()),
                actor_account_id=manifest.recovery.created_by_account_id,
                action="pi.identity_collision.recover",
                object_type="pi",
                object_id=manifest.recovery.pi_id,
                before={
                    "survivor_pi_id": manifest.survivor.pi_id,
                    "obsolete_pi_id": manifest.obsolete.pi_id,
                    "historic_source_pi_id": manifest.recovery.source_pi_id,
                },
                after={
                    "recovered_pi_id": manifest.recovery.pi_id,
                    "order_no": normalized_pi.order_no,
                    "total_amount": snapshot["total_amount"],
                    "line_count": len(normalized_pi.lines),
                },
                event_metadata={
                    "incident_id": manifest.incident_id,
                    "source_generation_event_cursor": manifest.recovery.source_generation_event_cursor,
                    "file_version_ids": [file.version_id for file in manifest.recovery.files],
                },
                correlation_id=f"pi-identity-recovery:{manifest.incident_id}",
                created_at=repaired_at.isoformat(),
            )
        )
        session.flush()
        _assert_record_matches(
            survivor,
            manifest.survivor,
            session=session,
            label="保留 PI",
        )
        _assert_recovered_record(session, recovered, manifest=manifest)
        if session.get(BusinessPiRecord, manifest.obsolete.pi_id) is not None:
            raise RuntimeError("旧 PI 未在恢复事务中删除")
        if before_commit is not None:
            before_commit()
        session.commit()
        return _report(manifest, mode="apply", status="recovered")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _validated_recovery_payload(
    target: PiRecoveryTarget,
) -> tuple[BusinessPiDraftInput, dict[str, Any], dict[str, Any], str]:
    normalized_pi = _normalize_pi_lines(target.pi, identity_seed=target.pi_id)
    clean_payload = _pi_payload_without_line_lock_fields(normalized_pi.model_dump(mode="json"))
    snapshot = compute_pi_snapshot_for_record(normalized_pi)
    snapshot.update(deepcopy(target.snapshot_extensions))
    expected = target.expected_totals.model_dump(mode="json")
    actual = {key: str(snapshot.get(key) or "") for key in expected}
    if actual != expected:
        raise RuntimeError(f"恢复 PI 汇总与证据不一致：expected={expected}, actual={actual}")
    return normalized_pi, clean_payload, snapshot, _pi_source_content_hash(clean_payload)


def _assert_record_matches(
    record: BusinessPiRecord | None,
    expected: PiRecordExpectation,
    *,
    session: Session,
    label: str,
) -> None:
    if record is None:
        raise RuntimeError(f"{label} {expected.pi_id} 不存在")
    lines = record.pi_payload.get("lines") if isinstance(record.pi_payload, dict) else None
    actual = {
        "order_no": record.order_no.strip(),
        "total_amount": record.total_amount,
        "line_count": len(lines) if isinstance(lines, list) else -1,
        "updated_at": _as_database_naive_utc(record.updated_at),
        "pi_payload_sha256": _canonical_sha256(record.pi_payload),
        "snapshot_sha256": _canonical_sha256(record.snapshot),
        "generated_files_sha256": _canonical_sha256(record.generated_files),
        "current_pdf_storage_object_id": record.current_pdf_storage_object_id,
        "current_pdf_version_id": record.current_pdf_version_id,
        "current_xlsx_storage_object_id": record.current_xlsx_storage_object_id,
        "current_xlsx_version_id": record.current_xlsx_version_id,
    }
    wanted = {
        "order_no": expected.order_no.strip(),
        "total_amount": expected.total_amount,
        "line_count": expected.line_count,
        "updated_at": _as_database_naive_utc(expected.updated_at),
        "pi_payload_sha256": expected.pi_payload_sha256,
        "snapshot_sha256": expected.snapshot_sha256,
        "generated_files_sha256": expected.generated_files_sha256,
        "current_pdf_storage_object_id": expected.current_pdf_storage_object_id,
        "current_pdf_version_id": expected.current_pdf_version_id,
        "current_xlsx_storage_object_id": expected.current_xlsx_storage_object_id,
        "current_xlsx_version_id": expected.current_xlsx_version_id,
    }
    if actual != wanted:
        mismatches = sorted(key for key in wanted if actual[key] != wanted[key])
        raise RuntimeError(
            f"{label} {expected.pi_id} 状态与恢复清单不一致：{', '.join(mismatches)}"
        )
    projection = session.get(MuLedgerOrderProjection, expected.pi_id)
    if (
        projection is None
        or not projection.active
        or _normalize_order_no(projection.order_no) != _normalize_order_no(expected.order_no)
        or projection.source_version != expected.projection_source_version
        or projection.last_event_cursor != expected.projection_last_event_cursor
    ):
        raise RuntimeError(f"{label} {expected.pi_id} 的 MU Ledger 投影与恢复清单不一致")


def _assert_collision_set(session: Session, manifest: PiIdentityRecoveryManifest) -> None:
    records = list(
        session.scalars(
            select(BusinessPiRecord)
            .where(
                func.upper(func.trim(BusinessPiRecord.order_no))
                == _normalize_order_no(manifest.survivor.order_no)
            )
            .with_for_update()
        ).all()
    )
    actual_ids = {record.id for record in records}
    expected_ids = {manifest.survivor.pi_id, manifest.obsolete.pi_id}
    if actual_ids != expected_ids:
        raise RuntimeError("冲突 ORDER NO 的实际 PI 集合与恢复清单不一致")


def _assert_historical_generation(
    session: Session,
    manifest: PiIdentityRecoveryManifest,
    *,
    source_content_hash: str,
) -> None:
    target = manifest.recovery
    event = session.get(MuLedgerOrderEvent, target.source_generation_event_cursor)
    if (
        event is None
        or event.source_pi_id != target.source_pi_id
        or event.source_version != target.source_generation_version
        or event.event_type != "PI_FORMAL_PDF_GENERATED"
    ):
        raise RuntimeError("历史正式 PI 事件与恢复清单不一致")
    payload = event.payload if isinstance(event.payload, dict) else {}
    order = payload.get("order") if isinstance(payload.get("order"), dict) else {}
    official = (
        payload.get("officialAmount") if isinstance(payload.get("officialAmount"), dict) else {}
    )
    if (
        _normalize_order_no(order.get("orderNo")) != _normalize_order_no(target.pi.order_no)
        or Decimal(str(official.get("value"))) != Decimal(target.expected_totals.total_amount)
        or str(official.get("currency") or "") != target.pi.currency
        or str(official.get("generationRunId") or "") != target.source_pi_id
        or _as_aware_utc(_parse_iso_datetime(official.get("generatedAt")))
        != _as_aware_utc(target.generated_at)
    ):
        raise RuntimeError("历史正式 PI 金额、名称或生成时间与恢复清单不一致")
    if len(source_content_hash) != 64:
        raise RuntimeError("恢复 PI 内容摘要无效")


def _assert_quote_evidence(
    session: Session,
    target: PiRecoveryTarget,
    *,
    normalized_pi: BusinessPiDraftInput,
) -> None:
    lines_by_id = {str(line.line_id): line for line in normalized_pi.lines}
    for expected in target.quote_evidence:
        line = lines_by_id[expected.pi_line_id]
        if (
            line.product_id != expected.product_id
            or Decimal(line.unit_price) != expected.unit_price
        ):
            raise RuntimeError(f"PI 行 {expected.pi_line_id} 与报价证据不一致")
        product = session.get(Product, expected.product_id)
        if product is None or product.item_no.strip() != line.item_no.strip():
            raise RuntimeError(f"PI 行 {expected.pi_line_id} 与产品证据不一致")
        scoped_key = customer_quote_line_key(
            target.source_pi_id, expected.pi_line_id, expected.product_id, expected.customer_key
        )
        quote = session.scalar(
            select(ProductCustomerQuotePrice)
            .where(ProductCustomerQuotePrice.pi_line_id.in_((scoped_key, expected.pi_line_id)))
            .order_by((ProductCustomerQuotePrice.pi_line_id == scoped_key).desc())
        )
        if (
            quote is None
            or quote.product_id != expected.product_id
            or quote.customer_key != expected.customer_key
            or Decimal(quote.unit_price) != expected.unit_price
            or quote.currency != expected.currency
        ):
            raise RuntimeError(f"PI 行 {expected.pi_line_id} 的客户报价证据不一致")


def _assert_file_evidence(
    session: Session,
    target: PiRecoveryTarget,
    *,
    already_recovered: bool,
) -> None:
    for expected in target.files:
        storage_object = session.get(StorageObjectRecord, expected.storage_object_id)
        version = session.get(StorageFileVersionRecord, expected.version_id)
        if (
            storage_object is None
            or version is None
            or version.storage_object_id != expected.storage_object_id
            or storage_object.storage_path != expected.storage_path
            or storage_object.active_version_id != expected.version_id
            or version.file_name != expected.file_name
            or version.content_type != expected.mime_type
            or version.byte_size != expected.byte_size
            or version.sha256 != expected.sha256
            or version.status != "confirmed"
        ):
            raise RuntimeError(f"PI {expected.role.upper()} 文件账本与恢复清单不一致")
        expected_owner = target.pi_id if already_recovered else target.source_pi_id
        if (
            storage_object.linked_object_type != "business_pi"
            or storage_object.linked_object_id != expected_owner
        ):
            raise RuntimeError(f"PI {expected.role.upper()} 文件旧归属与恢复清单不一致")
        replicas = {
            replica.replica_name: replica
            for replica in session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == expected.version_id
                )
            ).all()
        }
        for replica_name in expected.required_verified_replicas:
            replica = replicas.get(replica_name)
            if (
                replica is None
                or replica.state != "verified"
                or replica.expected_byte_size != expected.byte_size
                or replica.expected_sha256 != expected.sha256
            ):
                raise RuntimeError(f"PI {expected.role.upper()} 文件副本未验证：{replica_name}")
        links = list(
            session.scalars(
                select(StorageObjectLinkRecord).where(
                    StorageObjectLinkRecord.storage_object_id == expected.storage_object_id,
                    StorageObjectLinkRecord.deleted_at.is_(None),
                )
            ).all()
        )
        if already_recovered:
            if not any(
                link.owner_type == "business_pi"
                and link.owner_id == target.pi_id
                and link.role == expected.role
                and link.version_id == expected.version_id
                for link in links
            ):
                raise RuntimeError(f"恢复 PI 缺少 {expected.role.upper()} 文件链接")
        elif links:
            raise RuntimeError(f"PI {expected.role.upper()} 文件存在未列入清单的活动链接")


def _assert_recovered_record(
    session: Session,
    record: BusinessPiRecord,
    *,
    manifest: PiIdentityRecoveryManifest,
) -> None:
    target = manifest.recovery
    normalized_pi, clean_payload, snapshot, source_content_hash = _validated_recovery_payload(
        target
    )
    generated_files = _generated_file_payloads(target, source_content_hash=source_content_hash)
    expected_values = {
        "order_no": normalized_pi.order_no,
        "customer_name": normalized_pi.customer.name,
        "status": target.status,
        "total_amount": snapshot["total_amount"],
        "pi_payload": clean_payload,
        "snapshot": snapshot,
        "generated_files": generated_files,
        "current_pdf_storage_object_id": _file_for_role(target, "pdf").storage_object_id,
        "current_pdf_version_id": _file_for_role(target, "pdf").version_id,
        "current_xlsx_storage_object_id": _file_for_role(target, "xlsx").storage_object_id,
        "current_xlsx_version_id": _file_for_role(target, "xlsx").version_id,
        "created_at": target.record_created_at,
        "updated_at": _as_database_naive_utc(target.generated_at),
    }
    actual_values = {key: getattr(record, key) for key in expected_values}
    if actual_values != expected_values:
        mismatches = sorted(
            key for key in expected_values if actual_values[key] != expected_values[key]
        )
        raise RuntimeError(f"恢复 PI {target.pi_id} 状态不完整：{', '.join(mismatches)}")
    workflow = session.get(BusinessWorkflowRun, target.pi_id)
    if (
        workflow is None
        or workflow.workflow_kind != "pi"
        or workflow.business_key != normalized_pi.order_no
        or workflow.status != "generated"
        or workflow.snapshot != snapshot
        or workflow.generated_files != generated_files
    ):
        raise RuntimeError("恢复 PI 的正式生成工作流不完整")
    projection = session.get(MuLedgerOrderProjection, target.pi_id)
    if (
        projection is None
        or not projection.active
        or projection.order_no != normalized_pi.order_no
        or projection.source_version != 2
        or Decimal(projection.official_amount or -1) != Decimal(snapshot["total_amount"])
        or projection.currency != normalized_pi.currency
        or projection.official_generation_run_id != target.pi_id
    ):
        raise RuntimeError("恢复 PI 的 MU Ledger 投影不完整")
    _assert_file_evidence(session, target, already_recovered=True)
    _assert_image_evidence(session, target, already_recovered=True)


def _assert_image_evidence(
    session: Session,
    target: PiRecoveryTarget,
    *,
    already_recovered: bool,
) -> None:
    for expected in target.image_evidence:
        storage_object = session.get(StorageObjectRecord, expected.storage_object_id)
        version = session.get(StorageFileVersionRecord, expected.version_id)
        if (
            storage_object is None
            or version is None
            or storage_object.storage_path != expected.storage_path
            or storage_object.active_version_id != expected.version_id
            or version.storage_object_id != expected.storage_object_id
            or version.byte_size != expected.byte_size
            or version.sha256 != expected.sha256
            or version.status != "confirmed"
        ):
            raise RuntimeError(
                f"PI 行图片证据 {expected.pi_line_id} / {expected.storage_path} 与恢复清单不一致"
            )
        replicas = {
            replica.replica_name: replica
            for replica in session.scalars(
                select(StorageFileReplicaRecord).where(
                    StorageFileReplicaRecord.version_id == expected.version_id
                )
            ).all()
        }
        for replica_name in expected.required_verified_replicas:
            replica = replicas.get(replica_name)
            if (
                replica is None
                or replica.state != "verified"
                or replica.expected_byte_size != expected.byte_size
                or replica.expected_sha256 != expected.sha256
            ):
                raise RuntimeError(
                    "PI 行图片证据 "
                    f"{expected.pi_line_id} / {expected.storage_path} 副本未验证：{replica_name}"
                )
        if not already_recovered:
            continue
        link = session.scalar(
            select(StorageObjectLinkRecord).where(
                StorageObjectLinkRecord.owner_type == "pi_line",
                StorageObjectLinkRecord.owner_id == f"{target.pi_id}:{expected.pi_line_id}",
                StorageObjectLinkRecord.role == "image",
                StorageObjectLinkRecord.version_id == expected.version_id,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        if link is None:
            raise RuntimeError(
                f"恢复 PI 行 {expected.pi_line_id} 缺少图片链接：{expected.storage_path}"
            )


def _append_generation_history_if_available(
    session: Session,
    *,
    manifest: PiIdentityRecoveryManifest,
    pi_payload: dict[str, Any],
    snapshot: dict[str, Any],
    generated_files: list[dict[str, Any]],
    source_content_hash: str,
) -> None:
    if not inspect(session.connection()).has_table(BusinessPiGenerationVersion.__tablename__):
        return
    target = manifest.recovery
    existing = session.scalar(
        select(BusinessPiGenerationVersion).where(
            BusinessPiGenerationVersion.pi_id == target.pi_id,
            BusinessPiGenerationVersion.source_content_hash == source_content_hash,
            BusinessPiGenerationVersion.generated_at == _as_database_naive_utc(target.generated_at),
        )
    )
    if existing is not None:
        return
    session.add(
        BusinessPiGenerationVersion(
            id=str(uuid4()),
            pi_id=target.pi_id,
            order_no=target.pi.order_no.strip(),
            source_content_hash=source_content_hash,
            pi_payload=deepcopy(pi_payload),
            snapshot=deepcopy(snapshot),
            generated_files=deepcopy(generated_files),
            created_by_account_id=target.created_by_account_id,
            generated_at=_as_database_naive_utc(target.generated_at),
        )
    )


def _generated_file_payloads(
    target: PiRecoveryTarget,
    *,
    source_content_hash: str,
) -> list[dict[str, Any]]:
    image_profile = target.snapshot_extensions.get("document_image_profile")
    output: list[dict[str, Any]] = []
    for file in target.files:
        output.append(
            {
                "file_name": file.file_name,
                "storage_path": file.storage_path,
                "mime_type": file.mime_type,
                "file_size": file.byte_size,
                "file_hash": file.sha256,
                "source_content_hash": source_content_hash,
                "document_image_profile": deepcopy(image_profile),
                "storage_object_id": file.storage_object_id,
                "version_id": file.version_id,
                "first_replica": file.first_replica,
                "synchronization_state": "pending",
            }
        )
    return output


def _file_for_role(target: PiRecoveryTarget, role: Literal["pdf", "xlsx"]) -> PiRecoveryFile:
    return next(file for file in target.files if file.role == role)


def _locked_pi_record(session: Session, pi_id: str) -> BusinessPiRecord | None:
    return session.scalar(
        select(BusinessPiRecord).where(BusinessPiRecord.id == pi_id).with_for_update()
    )


def _report(
    manifest: PiIdentityRecoveryManifest,
    *,
    mode: Literal["dry-run", "apply"],
    status: Literal["ready", "recovered", "already_recovered"],
) -> dict[str, Any]:
    return {
        "schema": "mucontract-pi-identity-recovery-report-v1",
        "incident_id": manifest.incident_id,
        "mode": mode,
        "status": status,
        "survivor": {
            "pi_id": manifest.survivor.pi_id,
            "order_no": manifest.survivor.order_no,
            "total_amount": manifest.survivor.total_amount,
        },
        "recovered": {
            "pi_id": manifest.recovery.pi_id,
            "order_no": manifest.recovery.pi.order_no,
            "total_amount": manifest.recovery.expected_totals.total_amount,
            "line_count": len(manifest.recovery.pi.lines),
        },
        "changes": {
            "delete_obsolete_pi": manifest.obsolete.pi_id,
            "restore_pi": manifest.recovery.pi_id,
            "relink_file_versions": [file.version_id for file in manifest.recovery.files],
        },
    }


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_order_no(value: object) -> str:
    return str(value or "").strip().upper()


def _parse_iso_datetime(value: object) -> datetime:
    normalized = str(value or "").strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise RuntimeError("恢复证据包含无效时间") from exc


def _as_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _as_database_naive_utc(value: datetime) -> datetime:
    return _as_aware_utc(value).replace(tzinfo=None)


def _truncate_to_milliseconds(value: datetime) -> datetime:
    return value.replace(microsecond=(value.microsecond // 1000) * 1000)
