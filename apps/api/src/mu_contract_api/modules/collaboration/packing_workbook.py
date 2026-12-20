"""Bundle producer worksheets without rendering/reformatting or dropping images.

Single selections are returned byte-for-byte. For multiple files, source parts
are namespaced, shared strings inlined, and style indexes relocated. Originals
are archived separately. Unsupported cross-sheet formulas fail closed.
"""

from copy import deepcopy
from io import BytesIO
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError

from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.packing_source import validate_xlsx

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
C = "http://schemas.openxmlformats.org/package/2006/content-types"


def xml(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        fail(422, "validation_failed", "码单XML包含不支持的声明")
    return ET.fromstring(data)


def serialize(node):
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def merge_styles(target, source):
    offsets = {}
    formats = {}
    target_num = target.find(f"{{{S}}}numFmts")
    if target_num is None:
        target_num = ET.Element(f"{{{S}}}numFmts", {"count": "0"})
        target.insert(0, target_num)
    next_num = max([163] + [int(row.attrib["numFmtId"]) for row in target_num]) + 1
    for row in source.findall(f"{{{S}}}numFmts/{{{S}}}numFmt"):
        formats[int(row.attrib["numFmtId"])] = next_num
        copy = deepcopy(row)
        copy.set("numFmtId", str(next_num))
        target_num.append(copy)
        next_num += 1
    target_num.set("count", str(len(target_num)))
    for kind in ["fonts", "fills", "borders", "cellStyleXfs", "cellXfs", "dxfs"]:
        dest = target.find(f"{{{S}}}{kind}")
        src = source.find(f"{{{S}}}{kind}")
        if dest is None:
            dest = ET.SubElement(target, f"{{{S}}}{kind}", {"count": "0"})
        offsets[kind] = len(dest)
        for row in [] if src is None else src:
            copy = deepcopy(row)
            if kind in {"cellStyleXfs", "cellXfs"}:
                for key, group in [
                    ("fontId", "fonts"),
                    ("fillId", "fills"),
                    ("borderId", "borders"),
                    ("xfId", "cellStyleXfs"),
                ]:
                    if key in copy.attrib:
                        copy.set(key, str(int(copy.attrib[key]) + offsets[group]))
                old = int(copy.attrib.get("numFmtId", "0"))
                if old in formats:
                    copy.set("numFmtId", str(formats[old]))
            dest.append(copy)
        dest.set("count", str(len(dest)))
    return offsets


def combine_workbooks(contents):
    try:
        return _combine_workbooks(contents)
    except (ET.ParseError, KeyError, ValueError, IndexError, TokenizerError):
        fail(422, "unsupported_packing_workbook", "码单工作簿结构无法无损汇总，未替换PD")


def rename_print_reference(value, worksheet_names):
    """Only simple built-in print ranges are supported, never drop user names."""
    result = []
    for token in Tokenizer("=" + value).items:
        if (
            token.type == "SEP"
            and token.value == ","
            or token.type == "OPERATOR-INFIX"
            and token.value == ","
        ):
            result.append(",")
            continue
        match = re.fullmatch(r"(?:'((?:[^']|'')+)'|([^'!]+))!([A-Z0-9$:]+)", token.value)
        if token.type != "OPERAND" or token.subtype != "RANGE" or not match:
            fail(422, "unsupported_packing_workbook", "码单含复杂打印区域引用，无法无损汇总")
        old = match[1].replace("''", "'") if match[1] else match[2]
        if old not in worksheet_names:
            fail(422, "unsupported_packing_workbook", "码单打印区域无法对应工作表")
        result.append("'" + worksheet_names[old].replace("'", "''") + "'!" + match[3])
    return "".join(result)


def _combine_workbooks(contents):
    for content in contents:
        validate_xlsx(content)
    if len(contents) == 1:
        return contents[0]
    with ZipFile(BytesIO(contents[0])) as first:
        output = {name: first.read(name) for name in first.namelist()}
    workbook = xml(output["xl/workbook.xml"])
    relationships = xml(output["xl/_rels/workbook.xml.rels"])
    types = xml(output["[Content_Types].xml"])
    styles = xml(output["xl/styles.xml"])
    sheets = workbook.find(f"{{{S}}}sheets")
    if sheets is None:
        fail(422, "validation_failed", "码单缺少工作表")
    for index, content in enumerate(contents[1:], 2):
        prefix = f"pd{index}/"
        with ZipFile(BytesIO(content)) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        source_workbook = xml(parts["xl/workbook.xml"])
        if any(
            path.startswith(("xl/tables/", "xl/charts/", "xl/pivot", "xl/queryTables/"))
            for path in parts
        ):
            fail(
                422,
                "unsupported_packing_workbook",
                "追加码单含表格/图表/数据透视引用，无法保证无损汇总",
            )
        if parts.get("xl/theme/theme1.xml") != output.get("xl/theme/theme1.xml"):
            fail(422, "unsupported_packing_workbook", "码单主题不同，无法保证字体和颜色完全一致")
        for defined in source_workbook.findall(f"{{{S}}}definedNames/{{{S}}}definedName"):
            if (
                defined.get("name") not in {"_xlnm.Print_Area", "_xlnm.Print_Titles"}
                or "localSheetId" not in defined.attrib
            ):
                fail(
                    422,
                    "unsupported_packing_workbook",
                    "追加码单含自定义名称，无法无损汇总；请保留原文件",
                )
        source_relationships = xml(parts["xl/_rels/workbook.xml.rels"])
        links = {row.attrib["Id"]: row.attrib["Target"] for row in source_relationships}
        offsets = merge_styles(styles, xml(parts["xl/styles.xml"]))
        strings = xml(parts["xl/sharedStrings.xml"]) if "xl/sharedStrings.xml" in parts else []
        worksheet_names = {}
        for sheet in source_workbook.findall(f"{{{S}}}sheets/{{{S}}}sheet"):
            target = links[sheet.attrib[f"{{{OFFICE_REL}}}id"]]
            path = (
                target.lstrip("/")
                if target.startswith("/")
                else posixpath.normpath(posixpath.join("xl", target))
            )
            worksheet = xml(parts[path])
            for formula in worksheet.iter():
                if formula.tag not in {
                    f"{{{S}}}{tag}" for tag in ("f", "formula", "formula1", "formula2")
                }:
                    continue
                formula_text = formula.text or ""
                references = [
                    token.value
                    for token in Tokenizer("=" + formula_text).items
                    if token.type == "OPERAND" and token.subtype == "RANGE"
                ]
                if any(
                    not re.fullmatch(
                        r"\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+",
                        ref,
                    )
                    for ref in references
                ):
                    fail(
                        422,
                        "unsupported_packing_workbook",
                        "多份码单中含跨表公式，不能保证无损合并；请保留原文件",
                    )
            for cell in worksheet.iter(f"{{{S}}}c"):
                cell.set("s", str(int(cell.attrib.get("s", "0")) + offsets["cellXfs"]))
                if cell.attrib.get("t") == "s":
                    value = cell.find(f"{{{S}}}v")
                    item = deepcopy(strings[int(value.text)])
                    item.tag = f"{{{S}}}is"
                    cell.remove(value)
                    cell.append(item)
                    cell.set("t", "inlineStr")
            for condition in worksheet.iter(f"{{{S}}}cfRule"):
                if "dxfId" in condition.attrib:
                    condition.set("dxfId", str(int(condition.attrib["dxfId"]) + offsets["dxfs"]))
            parts[path] = serialize(worksheet)
            base_name = f"PD{index} {sheet.attrib['name']}"
            name = base_name[:31]
            existing = {row.attrib["name"].casefold() for row in sheets}
            suffix = 1
            while name.casefold() in existing:
                ending = f"_{suffix}"
                name = base_name[: 31 - len(ending)] + ending
                suffix += 1
            worksheet_names[sheet.attrib["name"]] = name
            relationship_id = f"packing{index}_{len(sheets) + 1}"
            ET.SubElement(
                relationships,
                f"{{{R}}}Relationship",
                {
                    "Id": relationship_id,
                    "Type": OFFICE_REL + "/worksheet",
                    "Target": "/" + prefix + path,
                },
            )
            appended = deepcopy(sheet)
            appended.set("name", name)
            appended.set("sheetId", str(len(sheets) + 1))
            appended.set(f"{{{OFFICE_REL}}}id", relationship_id)
            sheets.append(appended)
        # Keep every image/drawing/print part. Relative relationships remain
        # relative under the namespace; absolute targets need the same prefix.
        for path, data in parts.items():
            if path == "[Content_Types].xml":
                continue
            if path.endswith(".rels"):
                rels = xml(data)
                for rel in rels:
                    if rel.attrib.get("TargetMode") == "External":
                        fail(
                            422,
                            "unsupported_packing_workbook",
                            "码单含外部引用，不能作为无损汇总文件",
                        )
                    target = rel.attrib.get("Target", "")
                    if target.startswith("/"):
                        rel.set("Target", "/" + prefix + target.lstrip("/"))
                data = serialize(rels)
            output[prefix + path] = data
        existing_defaults = {
            row.attrib.get("Extension") for row in types if row.tag == f"{{{C}}}Default"
        }
        for row in xml(parts["[Content_Types].xml"]):
            copy = deepcopy(row)
            if copy.tag == f"{{{C}}}Override":
                copy.set("PartName", "/" + prefix + copy.attrib["PartName"].lstrip("/"))
                types.append(copy)
            elif copy.attrib.get("Extension") not in existing_defaults:
                types.append(copy)
                existing_defaults.add(copy.attrib.get("Extension"))
        for defined in source_workbook.findall(f"{{{S}}}definedNames/{{{S}}}definedName"):
            if "localSheetId" not in defined.attrib:
                continue
            names = workbook.find(f"{{{S}}}definedNames")
            if names is None:
                names = ET.SubElement(workbook, f"{{{S}}}definedNames")
            copy = deepcopy(defined)
            copy.set(
                "localSheetId",
                str(len(sheets) - len(worksheet_names) + int(defined.attrib["localSheetId"])),
            )
            copy.text = rename_print_reference(copy.text or "", worksheet_names)
            names.append(copy)
    output.update(
        {
            "xl/workbook.xml": serialize(workbook),
            "xl/_rels/workbook.xml.rels": serialize(relationships),
            "[Content_Types].xml": serialize(types),
            "xl/styles.xml": serialize(styles),
        }
    )
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        # Retrying the same selection must publish exactly the same bytes,
        # regardless of wall-clock time or a restarted process.
        for name, data in output.items():
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()
