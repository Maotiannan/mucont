from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from mu_contract_api.modules.collaboration.schemas import ContractModel

Scope = Literal[
    "factories:read", "purchases:read", "inbound:generate", "invoices:read", "invoices:write", "factories:all"
]
StableId = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")]


class CredentialPolicy(ContractModel):
    scopes: list[Scope] = Field(min_length=1, max_length=6)
    factory_ids: list[StableId] = Field(max_length=1000)
    enabled: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def separate_factory_and_invoice(self):
        self.scopes = sorted(set(self.scopes))
        self.factory_ids = sorted(set(self.factory_ids))
        factory_scopes = set(self.scopes) & {"factories:read", "purchases:read", "inbound:generate", "factories:all"}
        invoice_scopes = set(self.scopes) & {"invoices:read", "invoices:write"}
        all_factories = 'factories:all' in factory_scopes
        if all_factories and not {'factories:read', 'purchases:read'}.issubset(factory_scopes):
            raise ValueError('全工厂范围必须同时具备工厂和采购读取权限')
        if factory_scopes and (invoice_scopes or (not self.factory_ids and not all_factories)):
            raise ValueError("工厂服务必须有明确工厂范围，且不得混合单证权限")
        if invoice_scopes and self.factory_ids:
            raise ValueError("单证服务不得拥有工厂范围")
        if "invoices:write" in invoice_scopes and "invoices:read" not in invoice_scopes:
            raise ValueError("单证写权限必须同时具有读权限")
        if "inbound:generate" in factory_scopes and "purchases:read" not in factory_scopes:
            raise ValueError("进仓单生成权限必须同时具有采购读取权限")
        return self


class CredentialCreate(CredentialPolicy):
    credential_id: StableId
    service_id: str = Field(min_length=1, max_length=128)

    @field_validator("service_id")
    @classmethod
    def nonempty_service(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("服务名称不能为空")
        return value


class CredentialVersion(ContractModel):
    expected_version: int = Field(strict=True, ge=1)


class CredentialUpdate(CredentialPolicy, CredentialVersion):
    pass


class CredentialView(ContractModel):
    credential_id: str
    service_id: str
    enabled: bool
    scopes: list[str]
    factory_ids: list[str]
    row_version: int
    created_at: str


class CredentialPreview(ContractModel):
    before: CredentialView | None
    after: CredentialView


class CredentialIssued(ContractModel):
    credential: CredentialView
    token: str = Field(
        repr=False, json_schema_extra={"description": "仅本次响应提供，数据库不保存明文"}
    )
