"""Conservative render reuse; version publication and lineage remain per generation."""
import hashlib
import json
import platform
import subprocess
from functools import lru_cache
from importlib.metadata import version as package_version
from pathlib import Path

from sqlalchemy import select

from mu_contract_api.core.version import read_version
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord
from mu_contract_api.modules.file_storage.schemas import ReplicaIntegrityError, ReplicaUnavailableError


@lru_cache(maxsize=1)
def _renderer_revision():
    # Any application render/helper change invalidates old cache entries automatically.
    root = Path(__file__).parents[2]
    digest = hashlib.sha256()
    for source in sorted(root.rglob("*.py")):
        digest.update(str(source.relative_to(root)).encode())
        digest.update(source.read_bytes())
    for name in ("openpyxl", "Pillow", "pydantic"):
        digest.update(f"{name}:{package_version(name)}".encode())
    digest.update(platform.python_version().encode())
    digest.update(read_version().encode())
    return digest.hexdigest()


@lru_cache(maxsize=1)
def _pdf_engine_revision():
    try:
        result = subprocess.run(["soffice", "--version"], capture_output=True, timeout=5, check=True)
        return result.stdout.decode().strip()
    except (OSError, subprocess.SubprocessError):
        # Unknown converter identity disables PDF reuse, never bypasses rendering.
        return None


def render_fingerprint(slot, *, contexts, template_sha256, payments=None):
    pdf_revision = _pdf_engine_revision() if slot.output_kind.endswith("pdf") else "xlsx"
    if pdf_revision is None:
        return None
    if not slot.output_kind.startswith("general_") and slot.scope_key not in contexts:
        return None  # Preserve the original renderer's per-file validation/error path.
    selected = list(contexts.values()) if slot.output_kind.startswith("general_") else [contexts[slot.scope_key]]
    inputs = []
    for context in selected:
        data = context.model_dump(mode="json")
        # confirmed_version is lineage metadata, never printed in the workbook.
        data.pop("confirmed_version", None)
        # Both renderers have a differential regression proving carrier independence.
        if slot.output_kind in {"inv_xlsx", "pd_xlsx"}:
            data.pop("carrier", None)
        inputs.append(data)
    payload = {"schema": 1, "renderer": _renderer_revision(), "converter": pdf_revision,
        "template": template_sha256, "scope": slot.scope_key, "kind": slot.output_kind, "inputs": inputs}
    if payments and slot.output_kind in {'ci_xlsx', 'inv_xlsx', 'customer_combined_pdf', 'general_inv_xlsx'}:
        from mu_contract_api.modules.invoice_sync.prepayment_workflow import display_fingerprint
        payload['payments'] = display_fingerprint({context.customer_id: payments[context.customer_id]
            for context in selected if context.customer_id in payments})
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def reusable_render(slot, *, fingerprint, session_factory, file_service):
    if fingerprint is None:
        return None
    with session_factory() as session:
        previous = session.scalar(select(GeneratedFileRecord).where(
            GeneratedFileRecord.object_type == "invoice_batch",
            GeneratedFileRecord.object_id == slot.invoice_batch_id,
            GeneratedFileRecord.output_kind == slot.output_kind,
            GeneratedFileRecord.snapshot["render_fingerprint"].as_string() == fingerprint,
        ).order_by(GeneratedFileRecord.created_at.desc(), GeneratedFileRecord.id.desc()).limit(1))
        if previous is None or previous.version_id is None:
            return None
        version = session.get(StorageFileVersionRecord, previous.version_id)
        if (version is None or version.status != "confirmed" or version.sha256 != previous.file_hash
            or version.byte_size != previous.file_size or version.storage_object_id != previous.storage_object_id):
            return None
        try:
            with file_service.open_verified(session, version.id) as handle:
                content = handle.read()
        except (FileNotFoundError, OSError, ReplicaIntegrityError, ReplicaUnavailableError):
            return None
        if len(content) != previous.file_size or hashlib.sha256(content).hexdigest() != previous.file_hash:
            return None
        return RenderedDocument(file_name=previous.file_name, storage_path=previous.storage_path,
            mime_type=previous.mime_type, content=content, file_size=previous.file_size, file_hash=previous.file_hash,
            snapshot={**(previous.snapshot or {}), "reused_from": {
                "generated_file_id": previous.id, "version_id": previous.version_id,
                "confirmed_version": previous.version_number,
            }})
