"""Read a bounded personal ERP export without extracting client paths."""

import base64
import csv
import hashlib
import io
import re
import stat
from collections import Counter
from pathlib import PurePosixPath
from typing import NamedTuple
from zipfile import ZipFile

from PIL import Image, UnidentifiedImageError

from .field_dictionary import PRODUCT_FIELD_DEFINITIONS
from .models import Product
from .normalizer import normalize_source_row

MIB = 1024 * 1024
MAX_UPLOAD = 96 * MIB
COLUMNS = tuple(f.source_column for f in PRODUCT_FIELD_DEFINITIONS)
PHOTOS = "MU-KaiYue_Photos/"
MAP = PHOTOS + "photo_map.csv"


class Photo(NamedTuple):
    filename: str
    digest: str
    thumbnail: str


def _rows(z, info, columns):
    if info.file_size > 6 * MIB:
        raise ValueError("CSV 超过 6 MiB，请分包")
    with z.open(info) as stream:
        reader = csv.reader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""), strict=True)
        header = next(reader, [])
        if Counter(header) != Counter(columns):
            raise ValueError(
                f"{info.filename.split('/')[-1]} 缺少标准表头或列名不符，请重新导出含表头的文件"
            )
        line = reader.line_num + 1
        for index, cells in enumerate(reader, 1):
            if index > 3000:
                raise ValueError("每份 CSV 最多 3000 行，请分包")
            if cells:
                yield line, dict(zip(header, cells)) if len(cells) == len(header) else None
            line = reader.line_num + 1


def _entries(z):
    entries = {}
    size = 0
    if len(z.filelist) > 4000:
        raise ValueError("压缩包文件过多，请分包")
    for entry in z.infolist():
        name = entry.filename
        size += entry.file_size
        if size > 384 * MIB or entry.file_size > 12 * MIB:
            raise ValueError("解压总量不得超过 384 MiB，单张图片不超过 12 MiB")
        if (
            entry.flag_bits & 1
            or stat.S_ISLNK(entry.external_attr >> 16)
            or entry.orig_filename != name
            or re.search(r"[\\:\x00-\x1f]", name)
            or any(p in ("", ".", "..") for p in name.removesuffix("/").split("/"))
        ):
            raise ValueError("压缩包包含不安全路径、链接或加密文件")
        if (
            entry.is_dir()
            or name.startswith("__MACOSX/")
            or PurePosixPath(name).name == ".DS_Store"
        ):
            continue
        if name in entries:
            raise ValueError("压缩包存在重复路径")
        entries[name] = entry
    mains = [n for n in entries if re.fullmatch(r"(?:[^/]+/)?客户产品_[^/]+\.csv", n)]
    if len(mains) != 1:
        raise ValueError("每个 ZIP 只能有一份 客户产品_姓名.csv，可含一层外部目录")
    prefix = mains[0].rpartition("/")[0]
    prefix = prefix + "/" if prefix else ""
    main = entries.pop(mains[0])
    if any(not n.startswith(prefix) for n in entries):
        raise ValueError("资料须在同一目录下，请勿混合多个导出包")
    return main, {n[len(prefix) :]: i for n, i in entries.items()}


def _validate(row):
    if not row or any("\0" in value for value in row.values()):
        raise ValueError("列数不符")
    try:
        draft = normalize_source_row(row)
    except ValueError:
        raise ValueError("请检查 RecordID、货号、英文品名和箱规数字") from None
    draft.customer_item_no = draft.customer_no = draft.customer_short_name = None
    draft.carton_unit = None
    draft.product_type = "unclassified"
    for col in Product.__table__.columns:
        value = getattr(draft, col.name, None)
        if value is None:
            continue
        if getattr(col.type, "length", None) and len(value) > col.type.length:
            raise ValueError(f"{col.name} 超过长度限制")
        if getattr(col.type, "precision", None) and (
            not value.is_finite()
            or value < 0
            or value >= 10 ** (col.type.precision - col.type.scale)
            or value != round(value, col.type.scale)
        ):
            raise ValueError(f"{col.name} 超出精度或范围")
    draft.packing = row["Packing"].strip() if draft.packing else None
    draft.raw_snapshot = {
        key: row[key]
        for key in (
            "RecordID",
            "ItemNo",
            "CHNItemName",
            "ENGItemName",
            "CHNSpecification",
            "ENGSpecification",
            "Material",
            "Unit",
            "Packing",
            "OuterCapacity",
            "OuterLength",
            "OuterWidth",
            "OuterHeight",
            "OuterVolume",
            "OuterGrossWeight",
            "OuterNetWeight",
        )
    }
    return draft


def parse(z: ZipFile):
    main, files = _entries(z)
    products = []
    warnings = []
    keys = set()
    for line, row in _rows(z, main, COLUMNS):
        try:
            draft = _validate(row)
            keys.add((draft.source_record_id, draft.item_no))
            products.append((line, draft, None))
        except ValueError as exc:
            products.append((line, None, str(exc)))
    if not products:
        raise ValueError("主表没有产品行")
    photos = {}
    mapping = files.pop(MAP, None)
    if not mapping:
        warnings.append("未提供 photo_map.csv，本包仅导入产品资料")
    records = list(_rows(z, mapping, ("RecordID", "ItemNo", "FileName"))) if mapping else []
    counts = Counter(r["FileName"] for _, r in records if r)
    for line, row in records:
        label = f"图片映射第 {line} 行"
        if not row or (key := (row["RecordID"].strip(), row["ItemNo"].strip())) not in keys:
            warnings.append(f"{label}：列数或 RecordID、货号不匹配")
            continue
        name = row["FileName"]
        if not name or "/" in name or len(name) > 255 or counts[name] != 1:
            warnings.append(f"{label}：文件名无效或重复")
            continue
        info = files.pop(PHOTOS + name, None)
        if not info:
            warnings.append(f"{label}：缺少 {name}")
            continue
        try:
            data = z.read(info)
            with Image.open(io.BytesIO(data)) as im:
                if (
                    im.format not in {"JPEG", "PNG", "WEBP"}
                    or im.width * im.height > 16000000
                    or getattr(im, "is_animated", False)
                    or Image.registered_extensions().get(PurePosixPath(name).suffix.lower())
                    != im.format
                ):
                    raise ValueError()
                im.thumbnail((88, 88))
                thumb = io.BytesIO()
                im.convert("RGB").save(thumb, "JPEG", quality=68)
                thumbnail = base64.b64encode(thumb.getvalue()).decode()
                photos.setdefault(key, []).append(
                    (
                        Photo(info.filename, hashlib.sha256(data).hexdigest(), thumbnail),
                        Image.MIME[im.format],
                    )
                )
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            ValueError,
            OSError,
            SyntaxError,
        ):
            warnings.append(f"{label}：图片损坏、尺寸过大或格式不符，已跳过")
    warnings.extend(f"未映射文件：{n[:160]}" for n in files)
    return products, photos, warnings
