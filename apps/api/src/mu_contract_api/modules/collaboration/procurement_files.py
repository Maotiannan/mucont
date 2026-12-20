"""Factory-scoped historical files. Reads never render or reassign old artifacts."""

from collections import defaultdict
from hashlib import sha256
from urllib.parse import quote

from sqlalchemy import JSON, func, select, true, union

from mu_contract_api.modules.collaboration.auth import PREFIX, fail
from mu_contract_api.modules.collaboration.schemas import ContractModel, Page
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord as Version
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileRecord as Attachment,
    ContractAttachmentFileLineRecord as Link,
)
from mu_contract_api.modules.orders.purchase_catalog import _Items
from mu_contract_api.modules.orders.service import _contract_attachment_file_line_ids

MAX_FILE_BYTES = 64 * 1024 * 1024


def mark_pdf(session, principal, factory_id, line_id, renderer):
    import io
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas
    from mu_contract_api.modules.collaboration.purchases import get_purchase_line
    from mu_contract_api.modules.marks.service import MarkImageGenerationError

    line = get_purchase_line(session, principal, factory_id, line_id)
    if not line.mark:
        fail(422, "validation_failed", "此采购行未填写唛头")
    try:
        image = ImageReader(io.BytesIO(renderer.render_png_bytes(line.mark)))
    except MarkImageGenerationError:
        fail(503, "source_unavailable", "唛头模板暂不可用")
    # Keep the original MU image at its physical size. The requested outer
    # margin is two source-image pixels, not two PDF points or CSS pixels.
    pixel_width, pixel_height = image.getSize()
    width = 171.75
    height = width * pixel_height / pixel_width
    margin = 2 * width / pixel_width
    page_width, page_height = width + 2 * margin, height + 2 * margin
    output = io.BytesIO()
    pdf = Canvas(output, pagesize=(page_width, page_height), invariant=1)
    pdf.setFillColorRGB(1, 1, 1)
    pdf.rect(0, 0, page_width, page_height, fill=1, stroke=0)
    pdf.drawImage(image, margin, margin, width=width, height=height, mask="auto")
    pdf.showPage()
    pdf.save()
    return output.getvalue(), f"{line.order_no} {line.mark} 唛头.pdf"


class SharedFile(ContractModel):
    version_id: str
    content_hash: str
    file_name: str
    content_type: str
    byte_size: int
    download_path: str


class AttachmentView(ContractModel):
    attachment_id: str
    factory_id: str
    purchase_order_line_ids: list[str]
    generated_at: str
    historical: bool
    pdf: SharedFile | None
    word: SharedFile | None


def factory_aliases(session):
    """Exact frozen names may resolve only to a single ID, including inactive IDs.

    Never break a same-name tie by status, caller scope, current purchase or PI.
    A name change makes an unresolved old artifact unavailable, not reassigned.
    """
    aliases = defaultdict(set)
    for row in session.scalars(select(FactoryProfileRecord).where(FactoryProfileRecord.status != "deleted")):
        for name in (row.short_name, row.full_name):
            if name and name.strip():
                aliases[name.strip()].add(row.id)
    return aliases


def attachment_factory(record, aliases):
    frozen = (record.snapshot or {}).get("collaboration_factory_id")
    if frozen:
        return frozen
    # Reading is not an ownership migration. Legacy names are resolved only
    # by the explicit, audited onboarding action and frozen there permanently.
    return None


def legacy_attachment_factory(record, aliases):
    snapshot = record.snapshot or {}
    draft = snapshot.get("draft") or {}
    if not isinstance(draft, dict):
        return None
    groups = draft.get("groups")
    if isinstance(groups, list) and groups:
        identities = []
        for group in groups:
            if not isinstance(group, dict):
                return None
            # Only explicitly frozen group metadata is authoritative. Do not
            # follow today's line/product binding back into a historical PDF.
            frozen_id = group.get("factory_profile_id")
            candidates = aliases.get(str(group.get("factory") or "").strip(), set())
            if frozen_id:
                if candidates and frozen_id not in candidates:
                    return None
                identities.append(frozen_id)
            elif len(candidates) == 1:
                identities.append(next(iter(candidates)))
            else:
                return None
        return identities[0] if len(set(identities)) == 1 else None
    candidates = aliases.get(
        str(draft.get("supplier_name") or snapshot.get("supplier_name") or "").strip(), set()
    )
    return next(iter(candidates)) if len(candidates) == 1 else None


def attachment_links():
    # Reuse existing PG/SQLite source extraction, including invalidated files
    # whose live relational links were removed. UNION eliminates duplicate IDs.
    items = _Items(func.mucont_attachment_lines_json(Attachment.snapshot, type_=JSON)).table_valued(
        "value"
    )
    return union(
        select(Link.file_id.label("file_id"), Link.purchase_order_line_id.label("line_id")),
        select(Attachment.id, items.c.value).select_from(Attachment).join(items, true()),
    ).cte("collaboration_attachment_links")


def latest_attachment_times(session, lines, factory_id):
    if not lines:
        return {}
    links = attachment_links()
    aliases = factory_aliases(session)
    rows = session.execute(
        select(links.c.line_id, Attachment)
        .join(
            Attachment,
            Attachment.id == links.c.file_id,
        )
        .where(links.c.line_id.in_(lines))
    ).all()
    times = {}
    for line_id, record in rows:
        if attachment_factory(record, aliases) == factory_id:
            times[line_id] = max(times.get(line_id, ""), record.created_at)
    return times


def _file(record, version, factory_id, kind):
    if not version or version.status != "confirmed":
        return None
    object_id = record.storage_object_id if kind == "pdf" else record.docx_storage_object_id
    expected_type = (
        "application/pdf"
        if kind == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    if version.storage_object_id != object_id or version.content_type != expected_type:
        return None
    return SharedFile(
        version_id=version.id,
        content_hash="sha256:" + version.sha256,
        file_name=version.file_name,
        content_type=version.content_type,
        byte_size=version.byte_size,
        download_path=f"{PREFIX}/factories/{quote(factory_id, safe='')}/attachments/{quote(record.id, safe='')}/versions/{quote(version.id, safe='')}/content",
    )


def _views(session, records, factory_id):
    version_ids = {
        value
        for record in records
        for value in (record.version_id, record.docx_version_id)
        if value
    }
    versions = (
        {row.id: row for row in session.scalars(select(Version).where(Version.id.in_(version_ids)))}
        if version_ids
        else {}
    )
    links = defaultdict(set)
    if records:
        for file_id, line_id in session.execute(
            select(Link.file_id, Link.purchase_order_line_id).where(
                Link.file_id.in_([r.id for r in records])
            )
        ):
            links[file_id].add(line_id)
    return [
        AttachmentView(
            attachment_id=row.id,
            factory_id=factory_id,
            purchase_order_line_ids=sorted(
                set(_contract_attachment_file_line_ids(row)) | links[row.id]
            ),
            generated_at=row.created_at,
            historical=str(
                (row.snapshot or {}).get("attachment_status")
                or (row.snapshot or {}).get("status")
                or ""
            ).lower()
            in {"invalid", "附页失效", "invalidated", "obsolete"},
            pdf=_file(row, versions.get(row.version_id), factory_id, "pdf"),
            word=_file(row, versions.get(row.docx_version_id), factory_id, "word"),
        )
        for row in records
    ]


def list_attachments(session, principal, factory_id, after, limit):
    from mu_contract_api.modules.collaboration.purchases import get_factory

    get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    aliases = factory_aliases(session)
    selected = []
    cursor = after
    # Fill authorized pages through bounded SQL keyset scans. Filtering only
    # limit+1 raw files would incorrectly hide later same-factory history.
    while len(selected) <= limit:
        query = select(Attachment).order_by(Attachment.id).limit(200)
        if cursor:
            query = query.where(Attachment.id > cursor)
        rows = session.scalars(query).all()
        for row in rows:
            if attachment_factory(row, aliases) == factory_id:
                selected.append(row)
                if len(selected) > limit:
                    break
        if len(rows) < 200:
            break
        cursor = rows[-1].id
    return Page[AttachmentView](
        items=_views(session, selected[:limit], factory_id),
        has_more=len(selected) > limit,
        next_cursor=selected[limit - 1].id if len(selected) > limit else None,
    )


def attachment_content(session, service, principal, factory_id, attachment_id, version_id):
    from mu_contract_api.modules.collaboration.purchases import get_factory

    get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    record = session.get(Attachment, attachment_id)
    if record is None or attachment_factory(record, factory_aliases(session)) != factory_id:
        fail(404, "not_found", "此附页不属于获授权工厂")
    view = _views(session, [record], factory_id)[0]
    file = next(
        (item for item in (view.pdf, view.word) if item and item.version_id == version_id), None
    )
    if file is None:
        fail(404, "not_found", "此附页没有指定的已生成文件版本")
    if file.byte_size > MAX_FILE_BYTES:
        fail(413, "file_too_large", "文件超过共享下载限制")
    with service.open_verified(session, file.version_id) as source:
        content = source.read(MAX_FILE_BYTES + 1)
    if (
        len(content) != file.byte_size
        or "sha256:" + sha256(content).hexdigest() != file.content_hash
    ):
        fail(503, "source_unavailable", "附页文件校验失败，未返回替代版本")
    return content, file
