"""Shared generation exclusion and immutable reuse for internal/external callers."""

from contextlib import contextmanager
from hashlib import sha256
from tempfile import SpooledTemporaryFile
from threading import Lock

from sqlalchemy import select, text

from mu_contract_api.modules.inbound_orders.artifacts import InboundOrderArtifact
from mu_contract_api.modules.inbound_orders.models import (
    InboundOrderDocumentResultRecord as Document,
    InboundOrderGenerationBatchRecord as Batch,
)
from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord as Version

_local_locks = [Lock() for _ in range(64)]


@contextmanager
def generation_lock(factory, order_nos):
    from mu_contract_api.modules.inbound_orders.service import InboundOrderGenerationBusyError

    keys = sorted(
        {
            int.from_bytes(sha256(("inbound:" + value).encode()).digest()[:8], "big", signed=True)
            for value in order_nos
        }
    )
    with factory() as session:
        engine = session.get_bind()
    if engine.dialect.name != "postgresql":
        # SQLite is used only by isolated tests; production exclusion is shared
        # across API workers via PostgreSQL advisory locks, not Python globals.
        acquired = []
        try:
            for index in sorted({key % len(_local_locks) for key in keys}):
                lock = _local_locks[index]
                if not lock.acquire(blocking=False):
                    raise InboundOrderGenerationBusyError()
                acquired.append(lock)
            yield
        finally:
            for lock in reversed(acquired):
                lock.release()
        return
    with engine.connect() as connection:
        acquired = []
        try:
            for key in keys:
                if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
                    raise InboundOrderGenerationBusyError()
                acquired.append(key)
            connection.commit()  # no business transaction held during rendering
            yield
        finally:
            connection.rollback()
            for key in reversed(acquired):
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            connection.commit()


def existing_single_download(session, plan, service, limits):
    """Reuse a matching child PDF even if another row/parent generated it.

    The document hash includes source IDs, carton totals, mark, contract and
    settings; template version is additionally required. Never take latest as
    a substitute for matching inputs. A missing replica is an error, not a cue
    to silently replace its version.
    """
    from mu_contract_api.modules.inbound_orders.service import InboundOrderDownload

    if plan.issues or len(plan.documents) != 1:
        return None
    record = session.scalar(
        select(Document)
        .join(Batch, Batch.id == Document.batch_id)
        .join(
            Version,
            Version.id == Document.version_id,
        )
        .where(
            Batch.status == "success",
            Batch.template_version == plan.template_version,
            Document.document_fingerprint == plan.documents[0].fingerprint,
            Version.status == "confirmed",
            Version.storage_object_id == Document.storage_object_id,
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(1)
    )
    if not record:
        return None
    version = session.get(Version, record.version_id)
    if version.byte_size > limits.max_output_bytes:
        from mu_contract_api.modules.inbound_orders.limits import InboundOrderResourceLimitError

        raise InboundOrderResourceLimitError("已有进仓单超出下载限制，未重新生成替代版本")
    output = SpooledTemporaryFile(max_size=limits.spool_memory_bytes, mode="w+b")
    try:
        digest = sha256()
        total = 0
        with service.open_verified(session, record.version_id) as source:
            while chunk := source.read(64 * 1024):
                total += len(chunk)
                if total > limits.max_output_bytes:
                    raise ValueError("已有进仓单超出下载限制")
                digest.update(chunk)
                output.write(chunk)
        if (
            total != version.byte_size
            or digest.hexdigest() != version.sha256
            or version.sha256 != record.pdf_sha256
        ):
            raise ValueError("已有进仓单校验失败")
        output.seek(0)
        return InboundOrderDownload(
            artifact=InboundOrderArtifact(
                file=output,
                media_type="application/pdf",
                file_name=record.file_name,
                rendered_results=[],
                rendered_files=[],
                document_count=1,
                total_pdf_bytes=total,
                content_length=total,
            ),
            batch_id=record.batch_id,
        )
    except BaseException:
        output.close()
        raise
