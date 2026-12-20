from pydantic import BaseModel, EmailStr

from mu_contract_api.modules.accounts.models import AccountKind, CustomerRole, InternalRole


class AccountRead(BaseModel):
    id: str
    email: EmailStr
    name: str | None
    account_kind: AccountKind
    internal_role: InternalRole | None = None
    customer_role: CustomerRole | None = None
    hierarchy_level: int | None = None
    parent_id: str | None = None
    muledger_user_id: str | None = None
    is_active: bool
