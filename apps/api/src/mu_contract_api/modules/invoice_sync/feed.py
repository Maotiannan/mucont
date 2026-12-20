"""Stable historical pages; a page session is fixed at its initial publication watermark."""
import base64
import hashlib
import hmac
import json

from fastapi import HTTPException
from sqlalchemy import func, select

from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord


def latest_generated(session, batch_id):
    batch = session.get(InvoiceBatchRecord, batch_id)
    if batch is None or (batch.header_snapshot or {}).get("whole_invoice_deletion"):
        raise HTTPException(404, detail={"code": "source_unavailable", "message": "Source invoice no longer exists"})
    value = session.scalar(select(Publication).where(Publication.invoice_batch_id == batch_id,
        Publication.cursor_position.is_not(None)).order_by(Publication.publication_sequence.desc()).limit(1))
    if value is None:
        raise HTTPException(404, detail={"code": "no_successful_generation", "message": "No verifiable successful generation"})
    return value.payload


def _encode(watermark, position, secret):
    data = base64.urlsafe_b64encode(json.dumps([1, watermark, position], separators=(",", ":")).encode()).decode().rstrip("=")
    return data + "." + hmac.new(secret.encode(), data.encode(), hashlib.sha256).hexdigest()


def _decode(value, secret):
    try:
        data, signature = value.split(".")
        if not hmac.compare_digest(signature, hmac.new(secret.encode(), data.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        schema, watermark, position = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        if schema != 1 or type(watermark) is not int or type(position) is not int or not 0 <= position <= watermark:
            raise ValueError()
        return watermark, position
    except (ValueError, TypeError):
        raise HTTPException(422, detail={"code": "invalid_cursor", "message": "Invalid invoice snapshot cursor"}) from None


def snapshot_page(session, *, after, limit, secret):
    watermark, position = _decode(after, secret) if after else (
        session.scalar(select(func.max(Publication.cursor_position))) or 0, 0)
    latest = select(func.max(Publication.cursor_position)).where(
        Publication.cursor_position <= watermark).group_by(Publication.invoice_batch_id)
    rows = session.scalars(select(Publication).join(InvoiceBatchRecord,
        InvoiceBatchRecord.id == Publication.invoice_batch_id).where(
        Publication.cursor_position.in_(latest), Publication.cursor_position > position,
        InvoiceBatchRecord.header_snapshot["whole_invoice_deletion"]["request"]["requestId"].as_string().is_(None))
        .order_by(Publication.cursor_position).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"schemaVersion": 1, "items": [row.payload for row in rows], "hasMore": more,
            "nextCursor": _encode(watermark, rows[-1].cursor_position, secret) if more else None}
