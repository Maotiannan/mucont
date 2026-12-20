from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.core.database import Base
from mu_contract_api.modules.accounts import models as account_models  # noqa: F401
from mu_contract_api.modules.customers import models as customer_models  # noqa: F401
from mu_contract_api.modules.documents import models as document_models  # noqa: F401
from mu_contract_api.modules.factories import models as factory_models  # noqa: F401
from mu_contract_api.modules.inbound_orders import models as inbound_models  # noqa: F401
from mu_contract_api.modules.orders import models as order_models  # noqa: F401
from mu_contract_api.modules.platform import models as platform_models  # noqa: F401
from mu_contract_api.modules.products import models as product_models  # noqa: F401
from mu_contract_api.modules.products.contract_graphics import extract_slash_asset_references
from mu_contract_api.modules.real_flow import models as real_flow_models  # noqa: F401
from mu_contract_api.modules.sales import models as sales_models  # noqa: F401
from mu_contract_api.modules.shipments import models as shipment_models  # noqa: F401


@dataclass(frozen=True)
class DatabaseFileReference:
    logical_path: str
    owner_type: str
    owner_id: str
    source: str
    link_owner_type: str
    link_owner_id: str
    role: str
    link_key: str
    link_kind: str = "snapshot"
    update_table: str | None = None
    update_object_column: str | None = None
    update_version_column: str | None = None
    pinned_business_version_id: str | None = None

    def to_report(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExternalFileUrl:
    owner_type: str
    owner_id: str
    source: str
    url: str

    def to_report(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class ApiRouteReference:
    owner_type: str
    owner_id: str
    source: str
    route: str

    def to_report(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class GraphicAssetReference:
    asset_id: str
    owner_type: str
    owner_id: str
    reference_name: str
    source: str
    version_id: str

    def to_report(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class GraphicAliasResolution:
    reference_name: str
    resolved_reference_name: str
    owner_type: str
    owner_id: str
    source: str

    def to_report(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class ReferenceIssue:
    code: str
    owner_type: str
    owner_id: str
    source: str
    value: str

    def to_report(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class CollectedDatabaseReferences:
    references: tuple[DatabaseFileReference, ...]
    external_urls: tuple[ExternalFileUrl, ...]
    api_route_references: tuple[ApiRouteReference, ...]
    graphic_asset_references: tuple[GraphicAssetReference, ...]
    graphic_alias_resolutions: tuple[GraphicAliasResolution, ...]
    issues: tuple[ReferenceIssue, ...]


@dataclass(frozen=True)
class TypedPathSpec:
    table: str
    column: str
    role: str
    object_column: str | None = None
    version_column: str | None = None


TYPED_PATH_SPECS = (
    TypedPathSpec("product_photos", "storage_path", "photo"),
    TypedPathSpec("customer_marks", "asset_path", "mark"),
    TypedPathSpec("contract_files", "storage_path", "contract_file", "storage_object_id", "version_id"),
    TypedPathSpec("storage_objects", "storage_path", "legacy_registry"),
    TypedPathSpec(
        "document_jobs",
        "result_file_path",
        "result",
        "result_storage_object_id",
        "result_version_id",
    ),
    TypedPathSpec("generated_files", "storage_path", "generated", "storage_object_id", "version_id"),
    TypedPathSpec(
        "contract_attachment_files",
        "storage_path",
        "pdf",
        "storage_object_id",
        "version_id",
    ),
    TypedPathSpec("factory_profile_attachments", "storage_path", "source", "storage_object_id"),
    TypedPathSpec("contract_graphic_asset_versions", "original_storage_path", "original"),
    TypedPathSpec("contract_graphic_asset_versions", "preview_storage_path", "preview"),
    TypedPathSpec(
        "packing_detail_files",
        "storage_path",
        "packing_detail",
        "storage_object_id",
        "version_id",
    ),
    TypedPathSpec("packing_detail_replacement_audits", "old_storage_path", "replaced_snapshot"),
    TypedPathSpec("invoice_draft_lines", "image_path", "product_image"),
)


JSON_COLUMNS: Mapping[str, tuple[str, ...]] = {
    "products": ("raw_snapshot",),
    "product_import_records": ("raw_snapshot",),
    "product_attachment_defaults": (
        "product_image_paths",
        "packing_image_paths",
        "product_requirements",
        "other_requirements",
        "mark_image_path",
        "side_mark_image_path",
        "packing_text",
        "quality_text",
        "side_mark_text",
    ),
    "contract_attachment_category_defaults": (
        "packing_image_paths",
        "other_requirements",
        "side_mark_image_path",
        "packing_text",
        "quality_text",
        "side_mark_text",
    ),
    "contract_attachment_templates": (
        "packing_text",
        "quality_text",
        "other_requirements_text",
        "side_mark_text",
    ),
    "customers": ("source_payload",),
    "customer_marks": ("text_payload",),
    "template_profiles": ("reference_paths",),
    "business_pi_records": ("pi_payload", "snapshot", "generated_files"),
    "business_workflow_runs": ("snapshot", "generated_files"),
    "generated_files": ("snapshot",),
    "document_jobs": ("payload_snapshot",),
    "purchase_orders": ("snapshot",),
    "purchase_order_lines": ("packing", "snapshot"),
    "contracts": ("snapshot",),
    "contract_items": ("snapshot",),
    "quote_versions": ("snapshot",),
    "contract_attachment_batches": ("snapshot",),
    "contract_attachment_drafts": ("draft_payload",),
    "contract_attachment_files": ("snapshot",),
    "shipment_worklist_rows": ("snapshot",),
    "details": ("snapshot",),
    "shipment_allocations": ("source_snapshot",),
    "shipments": ("shipment_editing_payload", "invoice_editing_payload"),
    "invoice_batches": ("header_snapshot",),
    "invoice_draft_lines": ("snapshot",),
    "invoice_sets": ("snapshot",),
    "manual_review_evidence": ("preview_reference", "review_context"),
    "inbound_order_generation_batches": (
        "settings_snapshot",
        "issues_snapshot",
        "plan_snapshot",
    ),
    "inbound_order_document_results": ("source_snapshot",),
}


OBJECT_REFERENCE_SPECS: Mapping[str, tuple[tuple[str, str | None, str], ...]] = {
    "factory_profile_attachments": (("storage_object_id", None, "source"),),
    "inbound_order_document_results": (("storage_object_id", "version_id", "pdf"),),
    "inbound_order_generation_batches": (
        ("archive_storage_object_id", "archive_version_id", "archive"),
    ),
    "contract_attachment_batches": (
        ("archive_storage_object_id", "archive_version_id", "archive"),
    ),
    "business_pi_records": (
        ("current_pdf_storage_object_id", "current_pdf_version_id", "pdf"),
        ("current_xlsx_storage_object_id", "current_xlsx_version_id", "xlsx"),
    ),
}


PATH_KEYS = frozenset(
    {
        "asset_path",
        "configured_path",
        "file_path",
        "image_path",
        "image_paths",
        "mark_image_path",
        "mark_image_paths",
        "original_storage_path",
        "packing_image_paths",
        "photo_paths",
        "photo_urls",
        "photos",
        "preview_storage_path",
        "product_image_paths",
        "reference_paths",
        "result_file_path",
        "side_mark_image_path",
        "storage_path",
        "template_reference_paths",
    }
)
COMPACT_PATH_KEYS = frozenset(key.replace("_", "") for key in PATH_KEYS)
GRAPHIC_REFERENCE_KEYS = frozenset(
    {
        "mark_text",
        "other_requirements",
        "other_requirements_text",
        "packing_text",
        "product_requirements",
        "quality_text",
        "side_mark_text",
    }
)
NON_DURABLE_API_ROUTE_PREFIXES = ("/products/photos/",)


def collect_database_file_references(
    session: Session,
    *,
    graphic_reference_aliases: Mapping[str, str] | None = None,
) -> CollectedDatabaseReferences:
    references: list[DatabaseFileReference] = []
    external_urls: list[ExternalFileUrl] = []
    api_route_references: list[ApiRouteReference] = []
    graphic_references: list[GraphicAssetReference] = []
    graphic_alias_resolutions: list[GraphicAliasResolution] = []
    issues: list[ReferenceIssue] = []
    graphic_assets = _graphic_assets(session)
    normalized_graphic_aliases = dict(graphic_reference_aliases or {})
    active_graphic_version_ids = {
        item["version_id"] for item in graphic_assets.values()
    }

    for spec in TYPED_PATH_SPECS:
        table = Base.metadata.tables[spec.table]
        for row in session.execute(select(table)).mappings():
            value = row.get(spec.column)
            owner_type, owner_id, role, link_key, link_kind = _typed_owner(
                spec,
                row,
                active_graphic_version_ids=active_graphic_version_ids,
            )
            _classify_path_value(
                value,
                owner_type=spec.table,
                owner_id=str(row["id"]),
                source=spec.column,
                link_owner_type=owner_type,
                link_owner_id=owner_id,
                role=role,
                link_key=link_key,
                link_kind=link_kind,
                references=references,
                external_urls=external_urls,
                api_route_references=api_route_references,
                issues=issues,
                update_table=spec.table if spec.object_column else None,
                update_object_column=spec.object_column,
                update_version_column=spec.version_column,
            )

    for table_name, columns in JSON_COLUMNS.items():
        table = Base.metadata.tables[table_name]
        for row in session.execute(select(table)).mappings():
            owner_id = str(row["id"])
            for column in columns:
                _walk_json_value(
                    row.get(column),
                    owner_row=row,
                    owner_type=table_name,
                    owner_id=owner_id,
                    source=column,
                    path_context=column in PATH_KEYS or column.endswith(("_path", "_paths")),
                    graphic_context=column in GRAPHIC_REFERENCE_KEYS,
                    graphic_assets=graphic_assets,
                    graphic_reference_aliases=normalized_graphic_aliases,
                    references=references,
                    external_urls=external_urls,
                    api_route_references=api_route_references,
                    graphic_references=graphic_references,
                    graphic_alias_resolutions=graphic_alias_resolutions,
                    issues=issues,
                )

    references.extend(_collect_object_id_references(session))
    references.extend(_collect_invoice_slot_references(session))
    references.extend(_collect_signature_references(session, issues))
    return CollectedDatabaseReferences(
        references=tuple(sorted(_dedupe_references(references), key=_reference_sort_key)),
        external_urls=tuple(sorted(set(external_urls), key=lambda item: tuple(asdict(item).values()))),
        api_route_references=tuple(
            sorted(set(api_route_references), key=lambda item: tuple(asdict(item).values()))
        ),
        graphic_asset_references=tuple(
            sorted(set(graphic_references), key=lambda item: tuple(asdict(item).values()))
        ),
        graphic_alias_resolutions=tuple(
            sorted(
                set(graphic_alias_resolutions),
                key=lambda item: tuple(asdict(item).values()),
            )
        ),
        issues=tuple(sorted(set(issues), key=lambda item: tuple(asdict(item).values()))),
    )


def _typed_owner(
    spec: TypedPathSpec,
    row: Mapping[str, Any],
    *,
    active_graphic_version_ids: set[str],
) -> tuple[str, str, str, str, str]:
    row_id = str(row["id"])
    if spec.table == "generated_files":
        return (
            str(row.get("object_type") or "generated_file"),
            str(row.get("object_id") or row_id),
            str(row.get("output_kind") or spec.role),
            row_id,
            "snapshot",
        )
    if spec.table == "product_photos" and row.get("product_id"):
        return "product", str(row["product_id"]), "photo", row_id, "current"
    if spec.table == "customer_marks" and row.get("customer_id"):
        return "customer", str(row["customer_id"]), "mark", row_id, "current"
    if spec.table == "contract_files":
        return (
            "contract",
            str(row["contract_id"]),
            str(row.get("file_kind") or spec.role),
            row_id,
            "snapshot",
        )
    if spec.table == "document_jobs":
        return (
            str(row.get("object_type") or spec.table),
            str(row.get("object_id") or row_id),
            spec.role,
            row_id,
            "current",
        )
    if spec.table == "contract_attachment_files":
        owner_id = hashlib.sha256(
            f"{row['purchase_order_id']}\0{row['document_number']}".encode("utf-8")
        ).hexdigest()
        return "contract_attachment", owner_id, spec.role, "current", "current"
    if spec.table == "storage_objects" and row.get("linked_object_type") and row.get(
        "linked_object_id"
    ):
        return (
            str(row["linked_object_type"]),
            str(row["linked_object_id"]),
            spec.role,
            row_id,
            "snapshot",
        )
    if spec.table == "factory_profile_attachments":
        return "factory_attachment", row_id, spec.role, "current", "current"
    if spec.table == "contract_graphic_asset_versions":
        is_active = row_id in active_graphic_version_ids
        return (
            "contract_graphic_asset",
            str(row["asset_id"]),
            spec.role,
            spec.role if is_active else row_id,
            "current" if is_active else "snapshot",
        )
    if spec.table == "packing_detail_files":
        return "invoice_set", str(row["invoice_set_id"]), spec.role, "current", "current"
    if spec.table == "packing_detail_replacement_audits":
        return spec.table, row_id, spec.role, spec.column, "snapshot"
    return spec.table, row_id, spec.role, spec.column, "current"


def _walk_json_value(
    value: Any,
    *,
    owner_row: Mapping[str, Any],
    owner_type: str,
    owner_id: str,
    source: str,
    path_context: bool,
    graphic_context: bool,
    graphic_assets: Mapping[str, Mapping[str, str]],
    graphic_reference_aliases: Mapping[str, str],
    references: list[DatabaseFileReference],
    external_urls: list[ExternalFileUrl],
    api_route_references: list[ApiRouteReference],
    graphic_references: list[GraphicAssetReference],
    graphic_alias_resolutions: list[GraphicAliasResolution],
    issues: list[ReferenceIssue],
) -> None:
    if isinstance(value, Mapping):
        for key in sorted(value, key=str):
            normalized_key = str(key)
            _walk_json_value(
                value[key],
                owner_row=owner_row,
                owner_type=owner_type,
                owner_id=owner_id,
                source=f"{source}.{normalized_key}",
                path_context=_is_path_key(normalized_key),
                graphic_context=(
                    graphic_context or normalized_key in GRAPHIC_REFERENCE_KEYS
                ),
                graphic_assets=graphic_assets,
                graphic_reference_aliases=graphic_reference_aliases,
                references=references,
                external_urls=external_urls,
                api_route_references=api_route_references,
                graphic_references=graphic_references,
                graphic_alias_resolutions=graphic_alias_resolutions,
                issues=issues,
            )
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _walk_json_value(
                item,
                owner_row=owner_row,
                owner_type=owner_type,
                owner_id=owner_id,
                source=f"{source}[{index}]",
                path_context=path_context,
                graphic_context=graphic_context,
                graphic_assets=graphic_assets,
                graphic_reference_aliases=graphic_reference_aliases,
                references=references,
                external_urls=external_urls,
                api_route_references=api_route_references,
                graphic_references=graphic_references,
                graphic_alias_resolutions=graphic_alias_resolutions,
                issues=issues,
            )
        return
    if not isinstance(value, str):
        return

    slash_references = (
        []
        if not graphic_context
        or (path_context and value.startswith("/") and "/" in value[1:])
        else extract_slash_asset_references(value)
    )
    for reference_name in slash_references:
        asset = graphic_assets.get(reference_name)
        resolved_reference_name = reference_name
        if asset is None and reference_name in graphic_reference_aliases:
            resolved_reference_name = graphic_reference_aliases[reference_name]
            asset = graphic_assets.get(resolved_reference_name)
            if asset is not None:
                graphic_alias_resolutions.append(
                    GraphicAliasResolution(
                        reference_name=reference_name,
                        resolved_reference_name=resolved_reference_name,
                        owner_type=owner_type,
                        owner_id=owner_id,
                        source=source,
                    )
                )
        if asset is None:
            issues.append(
                ReferenceIssue(
                    code="missing_graphic_asset",
                    owner_type=owner_type,
                    owner_id=owner_id,
                    source=source,
                    value=f"/{reference_name}",
                )
            )
            continue
        graphic_references.append(
            GraphicAssetReference(
                asset_id=asset["asset_id"],
                owner_type=owner_type,
                owner_id=owner_id,
                reference_name=reference_name,
                source=source,
                version_id=asset["version_id"],
            )
        )
        references.append(
            DatabaseFileReference(
                logical_path=asset["original_storage_path"],
                owner_type=owner_type,
                owner_id=owner_id,
                source=source,
                link_owner_type=owner_type,
                link_owner_id=owner_id,
                role=f"graphic_asset:{reference_name}",
                link_key=source,
                pinned_business_version_id=asset["version_id"],
            )
        )

    if path_context:
        context = _json_file_context(
            owner_type=owner_type,
            owner_id=owner_id,
            owner_row=owner_row,
            source=source,
            value=value,
        )
        _classify_path_value(
            value,
            owner_type=owner_type,
            owner_id=owner_id,
            source=source,
            link_owner_type=context["link_owner_type"],
            link_owner_id=context["link_owner_id"],
            role=context["role"],
            link_key=context["link_key"],
            references=references,
            external_urls=external_urls,
            api_route_references=api_route_references,
            issues=issues,
            link_kind=context["link_kind"],
            update_table=context["update_table"],
            update_object_column=context["update_object_column"],
            update_version_column=context["update_version_column"],
        )


def _classify_path_value(
    value: Any,
    *,
    owner_type: str,
    owner_id: str,
    source: str,
    link_owner_type: str,
    link_owner_id: str,
    role: str,
    link_key: str,
    references: list[DatabaseFileReference],
    external_urls: list[ExternalFileUrl],
    api_route_references: list[ApiRouteReference],
    issues: list[ReferenceIssue],
    link_kind: str = "snapshot",
    update_table: str | None = None,
    update_object_column: str | None = None,
    update_version_column: str | None = None,
) -> None:
    raw_value = str(value or "").strip()
    if not raw_value:
        return
    parsed = urlparse(raw_value)
    if parsed.scheme in {"http", "https"}:
        external_urls.append(
            ExternalFileUrl(
                owner_type=owner_type,
                owner_id=owner_id,
                source=source,
                url=raw_value,
            )
        )
        return
    api_path = _storage_path_from_local_url(raw_value)
    if api_path is not None:
        raw_value = api_path
    elif _is_non_durable_api_route(raw_value):
        api_route_references.append(
            ApiRouteReference(
                owner_type=owner_type,
                owner_id=owner_id,
                source=source,
                route=raw_value,
            )
        )
        return
    if raw_value.startswith("/") or _looks_like_windows_absolute(raw_value):
        if extract_slash_asset_references(raw_value) == [raw_value[1:]]:
            return
        issues.append(
            ReferenceIssue(
                code="absolute_path",
                owner_type=owner_type,
                owner_id=owner_id,
                source=source,
                value=raw_value,
            )
        )
        return
    logical_path = _normalize_logical_path(raw_value)
    if logical_path is None:
        issues.append(
            ReferenceIssue(
                code="invalid_path",
                owner_type=owner_type,
                owner_id=owner_id,
                source=source,
                value=raw_value,
            )
        )
        return
    references.append(
        DatabaseFileReference(
            logical_path=logical_path,
            owner_type=owner_type,
            owner_id=owner_id,
            source=source,
            link_owner_type=link_owner_type,
            link_owner_id=link_owner_id,
            role=role,
            link_key=link_key,
            link_kind=link_kind,
            update_table=update_table,
            update_object_column=update_object_column,
            update_version_column=update_version_column,
        )
    )


def _json_file_context(
    *,
    owner_type: str,
    owner_id: str,
    owner_row: Mapping[str, Any],
    source: str,
    value: str,
) -> dict[str, str | None]:
    context: dict[str, str | None] = {
        "link_owner_type": owner_type,
        "link_owner_id": owner_id,
        "role": _source_role(source),
        "link_key": source,
        "link_kind": "snapshot",
        "update_table": None,
        "update_object_column": None,
        "update_version_column": None,
    }
    suffix = PurePosixPath(value.strip().replace("\\", "/")).suffix.lower()
    if (
        owner_type == "business_pi_records"
        and source.startswith("generated_files")
        and suffix in {".pdf", ".xlsx"}
    ):
        role = suffix.removeprefix(".")
        context.update(
            {
                "link_owner_type": "business_pi",
                "role": role,
                "link_key": "current",
                "link_kind": "current",
                "update_table": owner_type,
                "update_object_column": f"current_{role}_storage_object_id",
                "update_version_column": f"current_{role}_version_id",
            }
        )
    elif owner_type in {"contract_attachment_files", "contract_attachment_drafts"}:
        attachment_owner_id = hashlib.sha256(
            f"{owner_row['purchase_order_id']}\0{owner_row['document_number']}".encode("utf-8")
        ).hexdigest()
        is_generated_docx = suffix == ".docx" and "docx" in source.lower()
        context.update(
            {
                "link_owner_type": "contract_attachment",
                "link_owner_id": attachment_owner_id,
                "role": "docx" if is_generated_docx else context["role"],
                "link_key": "current" if is_generated_docx else source,
                "link_kind": "current" if is_generated_docx else "snapshot",
            }
        )
        if owner_type == "contract_attachment_files" and is_generated_docx:
            context.update(
                {
                    "update_table": owner_type,
                    "update_object_column": "docx_storage_object_id",
                    "update_version_column": "docx_version_id",
                }
            )
    elif owner_type == "contract_attachment_batches" and suffix == ".zip":
        context.update(
            {
                "link_owner_type": "contract_attachment_batch",
                "role": "archive",
                "link_key": "current",
                "link_kind": "current",
                "update_table": owner_type,
                "update_object_column": "archive_storage_object_id",
                "update_version_column": "archive_version_id",
            }
        )
    elif owner_type == "inbound_order_document_results" and suffix == ".pdf":
        context.update(
            {
                "link_owner_type": "inbound_order_batch",
                "link_owner_id": str(owner_row["batch_id"]),
                "role": "document_pdf",
                "link_key": owner_id,
                "link_kind": "current",
                "update_table": owner_type,
                "update_object_column": "storage_object_id",
                "update_version_column": "version_id",
            }
        )
    elif (
        owner_type == "inbound_order_generation_batches"
        and suffix in {".pdf", ".zip"}
        and any(token in source.lower() for token in ("archive", "download"))
    ):
        context.update(
            {
                "link_owner_type": "inbound_order_batch",
                "role": "archive",
                "link_key": "current",
                "link_kind": "current",
                "update_table": owner_type,
                "update_object_column": "archive_storage_object_id",
                "update_version_column": "archive_version_id",
            }
        )
    return context


def _collect_object_id_references(session: Session) -> list[DatabaseFileReference]:
    storage_table = Base.metadata.tables["storage_objects"]
    storage_paths = {
        str(row["id"]): str(row["storage_path"])
        for row in session.execute(select(storage_table)).mappings()
    }
    references: list[DatabaseFileReference] = []
    for table_name, specs in OBJECT_REFERENCE_SPECS.items():
        table = Base.metadata.tables[table_name]
        for row in session.execute(select(table)).mappings():
            for object_column, version_column, role in specs:
                object_id = str(row.get(object_column) or "")
                if not object_id or object_id not in storage_paths:
                    continue
                references.append(
                    DatabaseFileReference(
                        logical_path=storage_paths[object_id],
                        owner_type=table_name,
                        owner_id=str(row["id"]),
                        source=object_column,
                        link_owner_type=table_name,
                        link_owner_id=str(row["id"]),
                        role=role,
                        link_key=object_column,
                        update_table=table_name,
                        update_object_column=object_column,
                        update_version_column=version_column,
                    )
                )
    return references


def _collect_invoice_slot_references(session: Session) -> list[DatabaseFileReference]:
    slot_table = Base.metadata.tables["invoice_file_slots"]
    generated_table = Base.metadata.tables["generated_files"]
    generated_paths = {
        str(row["id"]): str(row["storage_path"])
        for row in session.execute(select(generated_table)).mappings()
    }
    return [
        DatabaseFileReference(
            logical_path=generated_paths[str(row["generated_file_id"])],
            owner_type="invoice_file_slots",
            owner_id=str(row["id"]),
            source="generated_file_id",
            link_owner_type="invoice_batch",
            link_owner_id=str(row["invoice_batch_id"]),
            role=str(row.get("output_kind") or "invoice_file"),
            link_key=str(row.get("scope_key") or row["id"]),
        )
        for row in session.execute(select(slot_table)).mappings()
        if row.get("generated_file_id") and str(row["generated_file_id"]) in generated_paths
    ]


def _collect_signature_references(
    session: Session,
    issues: list[ReferenceIssue],
) -> list[DatabaseFileReference]:
    signature_table = Base.metadata.tables["contract_signatures"]
    file_table = Base.metadata.tables["contract_files"]
    files_by_contract_hash: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in session.execute(select(file_table)).mappings():
        files_by_contract_hash.setdefault(
            (str(row["contract_id"]), str(row["file_hash"])), []
        ).append(row)
    references: list[DatabaseFileReference] = []
    for row in session.execute(select(signature_table)).mappings():
        matches = files_by_contract_hash.get(
            (str(row["contract_id"]), str(row["signed_file_hash"])), []
        )
        if len(matches) != 1:
            issues.append(
                ReferenceIssue(
                    code="missing_reference" if not matches else "conflicting_reference",
                    owner_type="contract_signatures",
                    owner_id=str(row["id"]),
                    source="signed_file_hash",
                    value=str(row["signed_file_hash"]),
                )
            )
            continue
        match = matches[0]
        references.append(
            DatabaseFileReference(
                logical_path=str(match["storage_path"]),
                owner_type="contract_signatures",
                owner_id=str(row["id"]),
                source="signed_file_hash",
                link_owner_type="contract_signature",
                link_owner_id=str(row["id"]),
                role="signed_contract",
                link_key="current",
            )
        )
    return references


def _graphic_assets(session: Session) -> dict[str, dict[str, str]]:
    asset_table = Base.metadata.tables["contract_graphic_assets"]
    version_table = Base.metadata.tables["contract_graphic_asset_versions"]
    versions = {
        str(row["id"]): row
        for row in session.execute(select(version_table)).mappings()
    }
    output: dict[str, dict[str, str]] = {}
    for asset in session.execute(select(asset_table)).mappings():
        if not asset.get("is_active"):
            continue
        version = versions.get(str(asset.get("active_version_id") or ""))
        if version is None:
            continue
        output[str(asset["reference_name"])] = {
            "asset_id": str(asset["id"]),
            "version_id": str(version["id"]),
            "original_storage_path": str(version["original_storage_path"]),
        }
    return output


def _is_path_key(key: str) -> bool:
    normalized = key.strip().lower()
    compact = normalized.replace("_", "").replace("-", "")
    return (
        normalized in PATH_KEYS
        or compact in COMPACT_PATH_KEYS
        or normalized.endswith(("_path", "_paths"))
        or compact.endswith(("path", "paths"))
    )


def _source_role(source: str) -> str:
    return source.rsplit(".", 1)[-1].split("[", 1)[0][:64]


def _storage_path_from_local_url(value: str) -> str | None:
    if not value.startswith("/") or "?" not in value:
        return None
    parsed = urlparse(value)
    values = parse_qs(parsed.query).get("storage_path")
    return values[0].strip() if values else None


def _is_non_durable_api_route(value: str) -> bool:
    path = urlparse(value).path
    return any(path.startswith(prefix) for prefix in NON_DURABLE_API_ROUTE_PREFIXES)


def _looks_like_windows_absolute(value: str) -> bool:
    return len(value) >= 3 and value[0].isalpha() and value[1:3] in {":/", ":\\"}


def _normalize_logical_path(value: str) -> str | None:
    normalized = value.strip().replace("\\", "/")
    if normalized.startswith("storage/"):
        normalized = normalized.removeprefix("storage/")
    if normalized.startswith("reference-cases/"):
        normalized = normalized.removeprefix("reference-cases/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return None
    return path.as_posix()


def _dedupe_references(
    references: list[DatabaseFileReference],
) -> list[DatabaseFileReference]:
    return list({tuple(asdict(item).values()): item for item in references}.values())


def _reference_sort_key(item: DatabaseFileReference) -> tuple[str, ...]:
    return tuple(str(value or "") for value in asdict(item).values())
