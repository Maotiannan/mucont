"""Ledger staff.v1 authority. No local password, role inference or outage fallback."""

from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .service import map_muledger_role
from .staff_transport import staff_post

Scope = Literal["ADMIN_ONLY", "OWNER_UP", "TREE", "BRANCH", "ALL"]
PUBLIC_DEFAULT = {
    "productCategory",
    "factory",
    "piTemplate",
    "contractTemplate",
    "packingTemplate",
    "letterhead",
    "seal",
}


class Visibility(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    global_scope: Scope = Field(alias="global")
    branch: Scope | None = None
    branches: dict[str, Scope] = Field(default_factory=dict)


class Staff(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)
    version: Literal["staff.v1"]
    userId: str = Field(min_length=1, max_length=64)
    displayName: str = Field(min_length=1, max_length=255)
    role: Literal["ADMIN", "SALES", "USER"]
    level: int
    parentId: str | None
    branchId: str | None
    sessionVersion: int
    ledgerAccess: bool
    contAccess: Literal[True]
    ownerVisibleIds: list[str]
    ancestorIds: list[str]
    features: list[str]
    visibility: dict[str, Visibility]
    directoryRevision: str = Field(min_length=1)
    branchIdsByOwner: dict[str, str]

    @model_validator(mode="after")
    def check_tree(self):
        map_muledger_role(self.role, self.level)
        if (
            self.userId not in self.ownerVisibleIds
            or self.userId in self.ancestorIds
            or set(self.ownerVisibleIds).intersection(self.ancestorIds)
            or (self.level == 1) != (self.parentId is None)
            or (self.parentId and self.parentId not in self.ancestorIds)
            or (self.level == 4 and set(self.ownerVisibleIds) != {self.userId})
        ):
            raise ValueError("invalid hierarchy")
        return self

    @property
    def root_admin(self):
        return self.role == "ADMIN" and self.level == 1

    @property
    def factory_settings(self):
        return self.root_admin and self.visible("factory", None) and self.allows("factory", "write")

    def allows(self, resource, action="read"):
        return (
            resource != "finance" or self.ledgerAccess
        ) and f"{resource}.{action}" in self.features

    def manages(self, owner):
        return bool(owner) and (self.level == 1 or owner in self.ownerVisibleIds)

    def visible(self, resource, owner, *, creator=None, shared=False):
        if not self.allows(resource):
            return False
        owner = owner or creator
        if not owner and resource not in PUBLIC_DEFAULT:
            return False
        if self.level == 1 or (shared and resource in {"product", "worklist"}):
            return True
        rule = self.visibility.get(resource)
        if rule is None:
            return resource in PUBLIC_DEFAULT or self.manages(owner)
        branch = self.branchIdsByOwner.get(owner)
        same = bool(branch and branch == self.branchId)
        matches = {
            "ADMIN_ONLY": self.level == 2 and same,
            "OWNER_UP": self.manages(owner),
            "TREE": self.manages(owner) or owner in self.ancestorIds,
            "BRANCH": same,
            "ALL": True,
        }
        if (rule.branch or rule.branches) and not branch:
            return False
        limit = rule.branches.get(branch, rule.branch)
        return matches[rule.global_scope] and (limit is None or matches[limit])


def staff_url(settings, path):
    base = settings.staff_base_url.rstrip("/")
    parsed = urlsplit(base)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path
        or (
            parsed.scheme != "https"
            and not (
                settings.env == "test"
                and parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "localhost"}
            )
        )
    ):
        raise HTTPException(503, "统一身份服务配置不可用")
    return base + path


def staff_call(settings, operation, payload, handle=None, *, transport=None):
    token = settings.staff_service_token
    if len(token) < 32 or token == settings.handover_service_token:
        raise HTTPException(503, "统一身份服务配置不可用")
    headers = {"Authorization": "Bearer " + token}
    if operation not in {"login", "handoverAuthority"}:
        if not handle:
            raise HTTPException(401, "请重新登录")
        headers["X-Staff-Session"] = handle
    url = staff_url(settings, "/api/integrations/mucont/v1/staff/" + operation)
    try:
        response = staff_post(settings, operation, url, headers, payload, transport)
        if operation in {"login", "password"} and response.status_code in (400, 401, 403, 429):
            raise HTTPException(
                response.status_code,
                {
                    400: "请核对邮箱或密码"
                    if operation == "login"
                    else "原密码错误或新密码不符合要求",
                    401: "邮箱或密码不正确" if operation == "login" else "登录已失效，请重新登录",
                    403: "没有访问权限",
                    429: "操作过于频繁，请稍后重试",
                }[response.status_code],
            )
        if response.status_code in (401, 403):
            raise HTTPException(response.status_code, "登录已失效或没有访问权限")
        if response.status_code == 200 and isinstance(result := response.json(), dict):
            return result
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(503, "暂时无法核实账号权限，请稍后重试")


def parse_staff(data):
    try:
        if data.get("contAccess") is not True:
            raise HTTPException(403, "没有 MuCont 访问权限")
        return Staff.model_validate(data)
    except (ValidationError, AttributeError):
        raise HTTPException(503, "账号授权信息不完整") from None
