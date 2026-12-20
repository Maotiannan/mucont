"""Current logistics metadata, independent from immutable generated documents.

Callers hold the invoice root lock, validate row_version, and retain their audit
transaction. This is deliberately a narrow patch, never a replacement header.
"""
from datetime import UTC, datetime

DATE_FIELDS = ("departure_date", "estimated_arrival_date", "release_date")
METADATA_FIELDS = frozenset((*DATE_FIELDS, "credit_insurance", "bill_of_lading_copy"))


def touch_invoice_metadata(batch):
    batch.updated_at = datetime.now(UTC).isoformat()
    batch.row_version += 1


def apply_invoice_metadata(batch, values, *, touch=True):
    if set(values) - METADATA_FIELDS:
        raise ValueError("Unsupported invoice metadata field")
    header = dict(batch.header_snapshot or {})
    changes = {key: value for key, value in values.items() if header.get(key) != value}
    if not changes:
        return False
    batch.header_snapshot = {**header, **changes}
    if touch:
        touch_invoice_metadata(batch)
    return True
