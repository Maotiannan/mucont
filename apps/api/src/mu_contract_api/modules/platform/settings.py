from decimal import Decimal
from typing import Any

from mu_contract_api.modules.platform.schemas import (
    ResolvedSetting,
    SettingDefinition,
    SettingOverride,
    SettingValueType,
)


def resolve_settings(
    definitions: list[SettingDefinition],
    overrides: list[SettingOverride],
) -> dict[str, ResolvedSetting]:
    overrides_by_key = {override.key: override for override in overrides}
    resolved: dict[str, ResolvedSetting] = {}

    for definition in definitions:
        override = overrides_by_key.get(definition.key)
        raw_value = override.value if override else definition.default_value
        source = "override" if override else "default"
        resolved[definition.key] = ResolvedSetting(
            key=definition.key,
            value_type=definition.value_type,
            value=_coerce_setting_value(definition.value_type, raw_value),
            source=source,
            group=definition.group,
            is_secret=definition.is_secret,
        )

    return resolved


def resolve_document_language(
    *,
    system_default_language: str,
    customer_default_language: str | None,
    document_language_override: str | None,
) -> str:
    return (
        _clean_language(document_language_override)
        or _clean_language(customer_default_language)
        or _clean_language(system_default_language)
        or "en"
    )


def _coerce_setting_value(value_type: SettingValueType, value: Any) -> Any:
    if value is None:
        return None
    if value_type in {"string", "language"}:
        return str(value)
    if value_type == "integer":
        return int(value)
    if value_type == "decimal":
        return Decimal(str(value))
    if value_type == "boolean":
        return _coerce_boolean(value)
    if value_type == "string_list":
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return [str(item) for item in value]
    if value_type == "json":
        return value
    raise ValueError(f"Unsupported setting value type: {value_type}")


def _coerce_boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    raise ValueError(f"Cannot coerce {value!r} to boolean")


def _clean_language(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None
