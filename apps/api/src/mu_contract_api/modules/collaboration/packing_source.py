"""Read exact immutable packing versions; never follow asset URLs or latest."""

from hashlib import sha256
from typing import Literal
from io import BytesIO
import json
from urllib.parse import quote, urlsplit
from zipfile import ZipFile, BadZipFile

import httpx
from fastapi import Depends
from pydantic import Field

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.schemas import ContractModel

PATH = "/integrations/collaboration/v1/packing-lists"
CONTRACT = "packing-lists/1.0.0"
MAX_FILE_BYTES = 40 * 1024 * 1024
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PackingReference(ContractModel):
    packing_list_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    version: int = Field(strict=True, ge=1)
    content_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    factory_id: str | None = Field(default=None, min_length=1, max_length=36)
    # None is the historical physical-box protocol. Exclude absent values from
    # request hashes so existing receipts remain replayable after this upgrade.
    source_kind: Literal["category-workbook"] | None = None


class PackingSelection(ContractModel):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    expected_version: int = Field(strict=True, ge=1)
    customer_id: str = Field(min_length=1, max_length=36)
    factory_id: str = Field(min_length=1, max_length=36)
    references: list[PackingReference] = Field(min_length=1, max_length=20)
    replace_existing: bool = False


class PackingSource:
    path = PATH
    contract = CONTRACT
    hash_header = "X-Packing-Content-Hash"

    def __init__(self, base_url, token, *, transport=None):
        self.base_url, self.token, self.transport = base_url, token, transport

    def get(self, path, params, *, binary=False):
        url = urlsplit(self.base_url)
        if (
            not self.token
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or (
                url.scheme != "https"
                and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"})
            )
        ):
            fail(503, "source_unavailable", "协作码单来源未配置，原人工PD仍可使用")
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=15,
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                with client.stream("GET", path, params=params) as response:
                    if response.status_code == 404:
                        fail(404, "source_not_found", "指定码单版本不存在或不在此发票采购范围")
                    if response.status_code == 409:
                        fail(409, "source_not_ready", "指定版本文件尚未生成完成，未使用其他版本")
                    if response.status_code == 429:
                        fail(429, "rate_limited", "码单来源暂时限流")
                    if (
                        response.status_code != 200
                        or (
                            not binary
                            and response.headers.get("X-Collaboration-Contract") != self.contract
                        )
                        or (
                            binary
                            and response.headers.get("Content-Type", "").split(";", 1)[0]
                            != XLSX_MIME
                        )
                    ):
                        fail(503, "source_unavailable", "码单来源暂不可用，未保存选择")
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > (MAX_FILE_BYTES if binary else 4 * 1024 * 1024):
                            fail(502, "source_invalid", "码单来源响应超出限制")
                    if binary:
                        return bytes(data), response.headers.get(self.hash_header)
                    return json.loads(data)
        except (httpx.HTTPError, ValueError):
            fail(503, "source_unavailable", "码单来源不可读取，未保存选择")

    @staticmethod
    def params(factory_id, purchase_ids):
        return {"factoryId": factory_id, "purchaseOrderLineIds": ",".join(sorted(purchase_ids))}

    def page(self, factory_id, purchase_ids, after=None):
        page = self.get(
            self.path,
            {
                **self.params(factory_id, purchase_ids),
                "limit": 50,
                **({"after": after} if after else {}),
            },
        )
        if (
            not isinstance(page, dict)
            or not isinstance(page.get("items"), list)
            or type(page.get("hasMore")) is not bool
            or (page["hasMore"] and (not page.get("nextCursor") or page["nextCursor"] == after))
            or (not page["hasMore"] and page.get("nextCursor") is not None)
        ):
            fail(502, "source_invalid", "码单来源分页不符合契约")
        return page

    def version(self, reference, factory_id, purchase_ids):
        if reference.source_kind == "category-workbook":
            return self.category_source().version(reference, factory_id, purchase_ids)
        path = f"{PATH}/{quote(reference.packing_list_id, safe='')}/versions/{reference.version}"
        data = self.get(path, self.params(factory_id, purchase_ids))
        if (
            not isinstance(data, dict)
            or data.get("packingListId") != reference.packing_list_id
            or type(data.get("version")) is not int
            or data["version"] != reference.version
            or data.get("factoryId") != factory_id
            or not isinstance(data.get("packing"), dict)
        ):
            fail(502, "source_invalid", "码单版本身份不一致")
        # Producer hashes its persisted JSON in property order. Do not sort it.
        digest = (
            "sha256:"
            + sha256(
                json.dumps(
                    data["packing"], ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ).encode()
            ).hexdigest()
        )
        if digest != reference.content_hash or data.get("contentHash") != digest:
            fail(409, "source_version_conflict", "码单结构hash不符，请重新读取指定版本")
        return data

    def content(self, reference, factory_id, purchase_ids):
        if reference.source_kind == "category-workbook":
            return self.category_source().content(reference, factory_id, purchase_ids)
        data, digest = self.get(
            f"{PATH}/{quote(reference.packing_list_id, safe='')}/versions/{reference.version}/content",
            self.params(factory_id, purchase_ids),
            binary=True,
        )
        if digest != reference.content_hash:
            fail(409, "source_version_conflict", "码单文件与预览版本不一致")
        validate_xlsx(data)
        return data

    def category_source(self):
        from mu_contract_api.modules.collaboration.category_workbooks import CategoryWorkbookSource

        return CategoryWorkbookSource(self.base_url, self.token, transport=self.transport)


def validate_xlsx(data):
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            if (
                len(infos) > 10000
                or sum(info.file_size for info in infos) > 100 * 1024 * 1024
                or any(info.flag_bits & 1 or ".." in info.filename.split("/") for info in infos)
                or not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(archive.namelist())
                or any(
                    "vbaProject" in info.filename or "externalLinks/" in info.filename
                    for info in infos
                )
            ):
                raise ValueError("unsupported workbook")
    except (BadZipFile, ValueError):
        fail(422, "validation_failed", "码单文件不是受支持的XLSX，未归档或替换")


def get_packing_source(settings: Settings = Depends(get_settings)):
    return PackingSource(
        settings.collaboration_packing_base_url, settings.collaboration_packing_token
    )
