"""Exact-version free XLSX documents, deliberately without physical-box inference."""

from hashlib import sha256
import re
from urllib.parse import quote

from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.packing_source import (
    PackingSource,
    XLSX_MIME,
    validate_xlsx,
)

KIND = "category-workbook"


class CategoryWorkbookSource(PackingSource):
    path = "/integrations/collaboration/v1/category-workbooks"
    contract = "category-workbooks/1.0.0"
    hash_header = "X-Content-Hash"

    @staticmethod
    def metadata(data, factory_id, purchase_ids):
        if (
            not isinstance(data, dict)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(data.get("workbookId") or ""))
            or type(data.get("version")) is not int
            or data["version"] < 1
            or data.get("factoryId") != factory_id
            or not isinstance(data.get("purchaseOrderLineIds"), list)
            or not data["purchaseOrderLineIds"]
            or any(not isinstance(key, str) for key in data["purchaseOrderLineIds"])
            or not set(data["purchaseOrderLineIds"]).issubset(purchase_ids)
            or len(set(data["purchaseOrderLineIds"])) != len(data["purchaseOrderLineIds"])
            or any(
                not isinstance(data.get(key), str) or not data[key].strip()
                for key in ("orderNo", "category", "name", "fileName", "createdAt")
            )
            or data.get("contentType") != XLSX_MIME
            or (
                data.get("exportState") == "ready"
                and (
                    not re.fullmatch(r"sha256:[0-9a-f]{64}", str(data.get("contentHash") or ""))
                    or type(data.get("byteSize")) is not int
                    or data["byteSize"] <= 0
                )
            )
        ):
            fail(502, "source_invalid", "品类码单元数据或采购归属不符合契约")
        return {**data, "packingListId": data["workbookId"], "sourceKind": KIND}

    def page(self, factory_id, purchase_ids, after=None):
        page = super().page(factory_id, purchase_ids, after)
        return {
            **page,
            "items": [self.metadata(row, factory_id, purchase_ids) for row in page["items"]],
        }

    def version(self, reference, factory_id, purchase_ids):
        data = self.metadata(
            self.get(
                f"{self.path}/{quote(reference.packing_list_id, safe='')}/versions/{reference.version}",
                self.params(factory_id, purchase_ids),
            ),
            factory_id,
            purchase_ids,
        )
        if data["workbookId"] != reference.packing_list_id or data["version"] != reference.version:
            fail(502, "source_invalid", "品类码单版本身份不一致")
        if data.get("exportState") != "ready":
            fail(409, "source_not_ready", "指定品类码单版本尚未就绪，不使用其他版本")
        if data.get("contentHash") != reference.content_hash:
            fail(409, "source_version_conflict", "品类码单文件hash与所选版本不一致")
        return data

    def content(self, reference, factory_id, purchase_ids):
        data, digest = self.get(
            f"{self.path}/{quote(reference.packing_list_id, safe='')}/versions/{reference.version}/content",
            self.params(factory_id, purchase_ids),
            binary=True,
        )
        if (
            digest != reference.content_hash
            or "sha256:" + sha256(data).hexdigest() != reference.content_hash
        ):
            fail(409, "source_version_conflict", "品类码单原文件校验失败，未选入替代文件")
        validate_xlsx(data)
        return data


def validate_category(data, provenance, customer_id, factory_id):
    data = CategoryWorkbookSource.metadata(data, factory_id, provenance)
    for key in data["purchaseOrderLineIds"]:
        row = provenance[key]
        if row["customerIds"] != {customer_id} or row["orderNo"] != data["orderNo"]:
            fail(422, "outside_invoice", "品类码单跨客户或ORDER NO，不自动拆分自由表格")
    return {
        "sourceKind": KIND,
        "name": data["name"],
        "totals": {
            "boxes": None,
            "grossWeight": None,
            "netWeight": None,
            "volumeM3": None,
            "quantities": {},
        },
        "rows": [],
        "differences": [],
        "blockers": [],
    }
