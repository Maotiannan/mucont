"""Validate editable invoice dates and normalize unambiguous legacy separators."""
from datetime import datetime


def normalize_invoice_date(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().replace('/', '-').replace('.', '-')
    try:
        return datetime.strptime(normalized, '%Y-%m-%d').date().isoformat()
    except ValueError as exc:
        raise ValueError('发票日期无效，请填写有效的年-月-日（YYYY-MM-DD）') from exc
