"""Recover an unstored historical render date from verified original bytes only."""
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import re

from openpyxl import load_workbook
from pypdf import PdfReader

from mu_contract_api.modules.documents.models import GeneratedFileRecord


def _date(value):
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    for pattern in ("%Y-%m-%d", "%d/%b/%y"):
        try:
            return datetime.strptime(str(value).strip(),pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError("历史文件日期不能准确识别，不以今天日期替代")


def extract_render_date(content: bytes, kind: str) -> str:
    if kind.endswith("xlsx"):
        workbook = load_workbook(BytesIO(content), data_only=True)
        values = [workbook[name][cell].value for name,cell in (("INV","H3"),("PL","H4")) if name in workbook.sheetnames]
        workbook.close()
    else:
        values = []
        for page in PdfReader(BytesIO(content)).pages:
            values.extend(re.findall(r"DATE:\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/[A-Za-z]{3}/\d{2})", page.extract_text() or ""))
    dates = {_date(value) for value in values}
    if len(dates) != 1:
        raise ValueError("历史文件日期缺失或各页不一致，不猜测日期")
    return dates.pop()


def verified_render_date(session, slot, file_reader) -> str:
    generated = session.get(GeneratedFileRecord, slot.generated_file_id)
    if generated is None or file_reader is None:
        raise ValueError("历史输入缺少冻结日期，需要核验原文件后修复")
    content = file_reader(session, generated)
    if len(content) != generated.file_size or sha256(content).hexdigest() != generated.file_hash:
        raise ValueError("历史原文件SHA或大小不一致，停止日期修复")
    return extract_render_date(content, slot.output_kind)
