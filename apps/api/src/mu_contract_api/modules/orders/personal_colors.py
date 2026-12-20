"""Each staff member starts with a copy of the root's conversion rules."""

from datetime import UTC, datetime
from hashlib import sha256
from fastapi import HTTPException
from sqlalchemy import select
from pydantic import BaseModel, ConfigDict, Field, field_validator
from ..accounts.models import Account, InternalRole
from ..platform.models import (
    PlatformSettingDefinitionRecord as Definition,
    PlatformSettingValueRecord as Value,
)
from .color_list_text import _COLOR_PAIRS, _SKIP_DIGITS, normalize_color_unit_replacements

KEY = "attachment.personal_color_rules"


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    names: dict[str, str] = Field(max_length=200)
    units: dict[str, str] = Field(max_length=200)
    prefix: bool
    exceptions: list[str] = Field(max_length=1000)

    @field_validator("names", "units")
    @classmethod
    def pairs(cls, data):
        result = {src.strip().casefold(): dst.strip() for src, dst in data.items()}
        if len(result) != len(data) or any(
            not k or not v or len(k) > 50 or len(v) > 100 or any(c in k + v for c in "\n\r=")
            for k, v in result.items()
        ):
            raise ValueError("每行请填写不同的原文和替换词")
        return result

    @field_validator("exceptions")
    @classmethod
    def digits(cls, values):
        if any(len(v) != 3 or not v.isascii() or not v.isdigit() for v in values):
            raise ValueError("例外须为三位数字")
        return sorted(set(values))


def key(owner):
    return "clr-" + sha256(owner.encode()).hexdigest()[:32]


def baseline(db):
    from ..platform.business_settings import _read_setting, ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY

    return Rules(
        names={k: v for k, _, v in _COLOR_PAIRS},
        units=normalize_color_unit_replacements(
            _read_setting(db, ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY)
        ),
        prefix=True,
        exceptions=sorted(_SKIP_DIGITS),
    )


def read(db, owner):
    saved = db.get(Value, key(owner))
    if saved:
        return Rules.model_validate(saved.value)
    root = db.scalar(
        select(Account.id)
        .where(Account.internal_role == InternalRole.ROOT_ADMIN, Account.is_active.is_(True))
        .order_by(Account.id)
    )
    source = db.get(Value, key(root)) if root and root != owner else None
    return Rules.model_validate(source.value) if source else baseline(db)


def write(db, owner, rules):
    if db.get(Definition, KEY) is None:
        db.add(
            Definition(
                key=KEY,
                value_type="json",
                default_value={},
                group="personal",
                description="个人附页颜色清单转换",
                is_secret=False,
            )
        )
        db.flush()
    row = db.get(Value, key(owner))
    if row is None:
        row = Value(id=key(owner), key=KEY, scope_type="account", scope_id=owner)
        db.add(row)
    row.value = rules.model_dump()
    row.updated_by_account_id = owner
    row.updated_at = datetime.now(UTC).isoformat()
    db.flush()


def seed_login(db, owner):
    db.get(Account, owner, with_for_update=True)
    if db.get(Value, key(owner)) is None:
        write(db, owner, read(db, owner))


def seed_users(db, root):
    rules = read(db, root)
    for owner in db.scalars(select(Account.id).where(Account.muledger_user_id.is_not(None))):
        if db.get(Value, key(owner)) is None:
            write(db, owner, rules)


def personal_rules(db, new=None):
    if not db.info.get("staff") or not (owner := db.info.get("actor_id")):
        raise HTTPException(403, "需要员工登录")
    if new is not None:
        db.get(Account, owner, with_for_update=True)
        write(db, owner, new)
    return read(db, owner)
