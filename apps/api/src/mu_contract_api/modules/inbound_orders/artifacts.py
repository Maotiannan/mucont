from __future__ import annotations

from dataclasses import dataclass
import hashlib
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO, Iterator, Protocol
from zipfile import ZIP_DEFLATED, ZipFile

from mu_contract_api.modules.inbound_orders.limits import (
    InboundOrderResourceLimitError,
    InboundOrderRuntimeLimits,
)
from mu_contract_api.modules.inbound_orders.rendering import RenderedInboundOrder
from mu_contract_api.modules.inbound_orders.schemas import (
    InboundOrderDocumentPlan,
    InboundOrderPlan,
)


class InboundOrderRenderer(Protocol):
    def render(self, document: InboundOrderDocumentPlan) -> RenderedInboundOrder: ...


class InboundOrderArchiveError(RuntimeError):
    pass


@dataclass
class InboundOrderRenderedArtifact:
    file: BinaryIO
    file_name: str
    pdf_sha256: str
    page_count: int
    content_length: int

    def metadata(self) -> dict[str, Any]:
        return {
            "pdf_sha256": self.pdf_sha256,
            "page_count": self.page_count,
            "pdf_bytes": self.content_length,
        }


@dataclass
class InboundOrderArtifact:
    file: BinaryIO
    media_type: str
    file_name: str
    rendered_results: list[dict[str, Any]]
    rendered_files: list[InboundOrderRenderedArtifact]
    document_count: int
    total_pdf_bytes: int
    content_length: int

    def iter_chunks(self, size: int = 64 * 1024) -> Iterator[bytes]:
        while chunk := self.file.read(size):
            yield chunk

    def close(self) -> None:
        seen: set[int] = set()
        for handle in [self.file, *(item.file for item in self.rendered_files)]:
            identity = id(handle)
            if identity in seen:
                continue
            seen.add(identity)
            handle.close()


def render_artifact(
    plan: InboundOrderPlan,
    renderer: InboundOrderRenderer,
    limits: InboundOrderRuntimeLimits,
) -> InboundOrderArtifact:
    output: BinaryIO | None = None
    rendered_files: list[InboundOrderRenderedArtifact] = []
    try:
        document_count = len(plan.documents)
        if not document_count:
            raise ValueError("没有可生成的进仓单")
        if document_count > limits.max_documents:
            raise InboundOrderResourceLimitError(
                f"单次最多生成 {limits.max_documents} 份进仓单"
            )

        rendered_results: list[dict[str, Any]] = []
        total_pdf_bytes = 0
        if document_count == 1:
            result = renderer.render(plan.documents[0])
            total_pdf_bytes = _checked_total(0, len(result.content), limits.max_output_bytes)
            rendered_file = _spool_rendered(result, limits=limits)
            rendered_files.append(rendered_file)
            rendered_results.append(rendered_file.metadata())
            output = rendered_file.file
            media_type = "application/pdf"
            file_name = result.file_name
        else:
            output = SpooledTemporaryFile(max_size=limits.spool_memory_bytes, mode="w+b")
            with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
                for document in plan.documents:
                    result = renderer.render(document)
                    total_pdf_bytes = _checked_total(
                        total_pdf_bytes,
                        len(result.content),
                        limits.max_output_bytes,
                    )
                    try:
                        archive.writestr(result.file_name, result.content)
                    except Exception as error:
                        raise InboundOrderArchiveError("进仓单压缩包组装失败") from error
                    rendered_file = _spool_rendered(result, limits=limits)
                    rendered_files.append(rendered_file)
                    rendered_results.append(rendered_file.metadata())
            media_type = "application/zip"
            file_name = "进仓单批量下载.zip"

        assert output is not None
        content_length = (
            rendered_files[0].content_length
            if document_count == 1
            else output.tell()
        )
        output.seek(0)
        return InboundOrderArtifact(
            file=output,
            media_type=media_type,
            file_name=file_name,
            rendered_results=rendered_results,
            rendered_files=rendered_files,
            document_count=document_count,
            total_pdf_bytes=total_pdf_bytes,
            content_length=content_length,
        )
    except Exception:
        seen: set[int] = set()
        for handle in [output, *(item.file for item in rendered_files)]:
            if handle is None or id(handle) in seen:
                continue
            seen.add(id(handle))
            handle.close()
        raise


def _checked_total(current: int, added: int, maximum: int) -> int:
    total = current + added
    if total > maximum:
        raise InboundOrderResourceLimitError(
            f"生成的 PDF 总大小超过允许的 {maximum} 字节，请减少本次生成数量"
        )
    return total


def _spool_rendered(
    result: RenderedInboundOrder,
    *,
    limits: InboundOrderRuntimeLimits,
) -> InboundOrderRenderedArtifact:
    output = SpooledTemporaryFile(max_size=limits.spool_memory_bytes, mode="w+b")
    output.write(result.content)
    output.seek(0)
    return InboundOrderRenderedArtifact(
        file=output,
        file_name=result.file_name,
        pdf_sha256=hashlib.sha256(result.content).hexdigest(),
        page_count=result.page_count,
        content_length=len(result.content),
    )
