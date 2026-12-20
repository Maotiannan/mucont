"""Save results for the numeric formulas authored by the invoice renderer.

Only worksheet <v> contents change. Formula text, styles, drawings and all other
package parts remain intact. Unknown formulas keep their existing representation.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from mu_contract_api.modules.shipments.invoice_amounts import document_whole_dollars

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REF = r"[A-Z]+[1-9]\d*"
_COORD = re.compile(r"([A-Z]+)([1-9]\d*)")
_PRODUCT = re.compile(rf"({_REF})\*({_REF})")
_SUM = re.compile(rf"SUM\((?P<ranges>{_REF}:{_REF}(?:,{_REF}:{_REF})*)\)(?:\+(?P<extra>{_REF}))?")
_DOCUMENT_TOTAL = re.compile(r"ROUND\(ROUND\((SUM\([A-Z0-9:,]+\)),2\),0\)")
_RANGE = re.compile(r"([A-Z]+)([1-9]\d*):([A-Z]+)([1-9]\d*)")
_CELL = re.compile(rb'(<c\b[^>]*\br="([^"]+)"[^>]*>)(.*?)(</c>)', re.DOTALL)
_VALUE = re.compile(rb"<v(?:\s[^>]*)?>.*?</v>|<v\s*/>", re.DOTALL)


class _UnsupportedFormula(ValueError):
    pass


def _worksheet_results(content: bytes) -> bytes:
    cells = {cell.attrib["r"]: cell for cell in ET.fromstring(content).iter(_NS + "c")}
    columns: dict[str, list[tuple[int, str]]] = {}
    for address in cells:
        match = _COORD.fullmatch(address)
        if match:
            columns.setdefault(match[1], []).append((int(match[2]), address))
    for entries in columns.values():
        entries.sort()
    results: dict[str, Decimal] = {}
    active: set[str] = set()

    def number(address: str) -> Decimal:
        if address in results:
            return results[address]
        if address in active:
            raise _UnsupportedFormula("cyclic reference")
        cell = cells.get(address)
        if cell is None:
            return Decimal(0)
        formula = cell.findtext(_NS + "f")
        if formula is None:
            if cell.get("t", "n") != "n":
                raise _UnsupportedFormula("non-numeric reference")
            value = Decimal(cell.findtext(_NS + "v") or "0")
        else:
            active.add(address)
            try:
                value = calculate(formula)
            finally:
                active.remove(address)
        if not value.is_finite():
            raise _UnsupportedFormula("non-finite result")
        results[address] = value
        return value

    def calculate(formula: str) -> Decimal:
        total = _DOCUMENT_TOTAL.fullmatch(formula)
        if total:
            return document_whole_dollars(calculate(total[1]))
        product = _PRODUCT.fullmatch(formula)
        if product:
            return number(product[1]) * number(product[2])
        summed = _SUM.fullmatch(formula)
        if summed:
            value = Decimal(0)
            for reference in summed["ranges"].split(","):
                span = _RANGE.fullmatch(reference)
                if span is None or span[1] != span[3] or int(span[2]) > int(span[4]):
                    raise _UnsupportedFormula("unsupported range")
                # Iterate stored cells, including formulas; blanks and text do not
                # contribute to Excel SUM. Work stays bounded by the actual sheet.
                entries = columns.get(span[1], [])
                start = bisect_left(entries, (int(span[2]), ""))
                end = bisect_right(entries, (int(span[4]), "\uffff"))
                for _, address in entries[start:end]:
                    cell = cells[address]
                    if cell.find(_NS + "f") is not None or cell.get("t", "n") == "n":
                        value += number(address)
            return value + (number(summed["extra"]) if summed["extra"] else Decimal(0))
        if re.fullmatch(_REF, formula):
            return number(formula)
        raise _UnsupportedFormula("formula outside invoice numeric vocabulary")

    cached = {}
    for address, cell in cells.items():
        if cell.find(_NS + "f") is not None:
            try:
                cached[address] = format(number(address), ".15g").encode("ascii")
            except (_UnsupportedFormula, InvalidOperation):
                continue
    if not cached:
        return content
    remaining = set(cached)

    def replace(match):
        address = match[2].decode("ascii")
        if address not in cached:
            return match[0]
        body, count = _VALUE.subn(b"<v>" + cached[address] + b"</v>", match[3], count=1)
        if count != 1:
            raise ValueError(f"Invoice formula cell {address} has no value element")
        remaining.remove(address)
        return match[1] + body + match[4]

    output = _CELL.sub(replace, content)
    if remaining:
        raise ValueError("Invoice formula result serialization did not match worksheet cells")
    return output


def with_saved_invoice_formula_results(content: bytes) -> bytes:
    with ZipFile(BytesIO(content)) as source:
        patches = {}
        for name in source.namelist():
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
                original = source.read(name)
                updated = _worksheet_results(original)
                if updated != original:
                    patches[name] = updated
        if not patches:
            return content
        target = BytesIO()
        with ZipFile(target, "w") as output:
            for entry in source.infolist():
                output.writestr(entry, patches.get(entry.filename, source.read(entry.filename)))
        return target.getvalue()
