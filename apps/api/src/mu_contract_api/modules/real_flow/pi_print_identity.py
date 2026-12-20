"""Sales Confirmation print identity. Queue/recovery continue using the full source hash."""
import hashlib
import json
from decimal import Decimal, DecimalException

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import object_session

from .models import BusinessPiGenerationVersion
from .pi_calculations import compute_pi_lines
from .schemas import BusinessPiDraftInput


def _decimal_key(value: Decimal) -> str:
    # Decimal.normalize() can round significant digits to the current context precision.
    if value.is_zero():
        return "0"
    parts = value.as_tuple()
    digits = "".join(map(str, parts.digits))
    significant = digits.rstrip("0")
    return f"{parts.sign}{significant}e{parts.exponent + len(digits) - len(significant)}"


def fingerprint(raw: dict) -> str | None:
    """Use enabled lines and the same effective quantity/amount calculations as the workbook."""
    try:
        pi = BusinessPiDraftInput.model_validate(raw)
        lines = compute_pi_lines(pi)
    except (ValidationError, DecimalException):
        return None
    buyer = pi.customer
    document = [
        pi.order_no.strip(), pi.pi_date, pi.currency, pi.payment_terms, pi.trade_terms,
        pi.port_of_departure, pi.port_of_destination, pi.shipment, pi.discount_amount,
        buyer.name, buyer.address, buyer.phone, buyer.consignee, buyer.mark,
        # Unrecognized historical header fields must not silently disappear.
        {k: v for k, v in raw.items() if k not in BusinessPiDraftInput.model_fields and k != "customer_id"},
        [[line.product_name, line.specification_packing, line.color_detail, line.order_quantity,
          line.unit.lower(), line.unit_price, line.amount, line.packages, line.volume,
          line.moq_remark.strip(), line.image_paths, line.large_image] for line in lines],
    ]
    data = json.dumps(document, default=_decimal_key, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _bindings(files):
    return sorted((f.get("storage_object_id") or "", f.get("version_id") or "",
                   f.get("source_content_hash") or "", f.get("file_hash") or "") for f in files)


def printed_baseline(record, files):
    """Only pair legacy snapshots with the exact published file set, never the most recent task."""
    from .service import _current_pi_file

    if len(files) != 2 or not all(isinstance(f, dict) for f in files):
        return None
    for kind in ("pdf", "xlsx"):
        metadata = _current_pi_file(files, kind)
        if not metadata or any(
            not metadata.get(key) or metadata[key] != getattr(record, f"current_{kind}_{key}")
            for key in ("storage_object_id", "version_id")
        ):
            return None
    session = object_session(record)
    bindings = _bindings(files)
    if not session or not bindings or not all(all(key) for key in bindings):
        return None
    Version = BusinessPiGenerationVersion
    for published_files, pi_payload in session.execute(select(Version.generated_files, Version.pi_payload).where(
        Version.pi_id == record.id, Version.source_content_hash == bindings[0][2]
    )):
        if _bindings(published_files) == bindings:
            return fingerprint(pi_payload)
    return None
