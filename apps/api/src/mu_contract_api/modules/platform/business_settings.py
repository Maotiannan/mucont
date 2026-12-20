from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.inbound_orders.template import DEFAULT_TEMPLATE_ID, InboundOrderTemplateId
from mu_contract_api.modules.orders.color_list_text import (
    DEFAULT_COLOR_LIST_UNIT_REPLACEMENTS,
    normalize_color_unit_replacements,
)
from mu_contract_api.modules.platform.models import PlatformSettingDefinitionRecord, PlatformSettingValueRecord

DEFAULT_CUSTOMER_ADDRESS_KEY = "business.default_customer_address"
ATTACHMENT_HEADER_TEMPLATE_KEY = "business.attachment_header_template"
ATTACHMENT_HEADER_FONT_KEY = "business.attachment_header_font"
ATTACHMENT_HEADER_SIZE_PT_KEY = "business.attachment_header_size_pt"
ATTACHMENT_HEADER_BOLD_KEY = "business.attachment_header_bold"
ATTACHMENT_FOOTER_TEXT_KEY = "business.attachment_footer_text"
ATTACHMENT_FOOTER_FONT_KEY = "business.attachment_footer_font"
ATTACHMENT_FOOTER_SIZE_PT_KEY = "business.attachment_footer_size_pt"
ATTACHMENT_FOOTER_BOLD_KEY = "business.attachment_footer_bold"
ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER_KEY = "business.attachment_footer_show_page_number"
ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY = "business.attachment_color_unit_replacements"
PI_DOCUMENT_IMAGE_QUALITY_KEY = "business.pi_document_image_quality"
ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY = "business.attachment_document_image_quality"
INBOUND_ORDER_SALESPERSON_KEY = "business.inbound_order_salesperson"
INBOUND_ORDER_CONTACT_PHONE_KEY = "business.inbound_order_contact_phone"
INBOUND_ORDER_TEMPLATE_KEY = "business.inbound_order_template_id"

DEFAULT_ATTACHMENT_HEADER_TEMPLATE = "{订单号} 合同附页"
DEFAULT_ATTACHMENT_HEADER_FONT = "宋体"
DEFAULT_ATTACHMENT_HEADER_SIZE_PT = 12.0
DEFAULT_ATTACHMENT_HEADER_BOLD = True
DEFAULT_ATTACHMENT_FOOTER_TEXT = "此处填写姓名电话"
DEFAULT_ATTACHMENT_FOOTER_FONT = "宋体"
DEFAULT_ATTACHMENT_FOOTER_SIZE_PT = 12.0
DEFAULT_ATTACHMENT_FOOTER_BOLD = True
DEFAULT_ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER = True
DEFAULT_ATTACHMENT_COLOR_UNIT_REPLACEMENTS = dict(DEFAULT_COLOR_LIST_UNIT_REPLACEMENTS)
DEFAULT_PI_DOCUMENT_IMAGE_QUALITY = 20
DEFAULT_ATTACHMENT_DOCUMENT_IMAGE_QUALITY = 80

DocumentImageQualityValue = Annotated[int, Field(strict=True, ge=0, le=100)]

_BUSINESS_SETTING_DEFINITIONS: tuple[tuple[str, str, Any, str], ...] = (
    (
        ATTACHMENT_HEADER_TEMPLATE_KEY,
        "string",
        DEFAULT_ATTACHMENT_HEADER_TEMPLATE,
        "合同附页页眉文字模板，{订单号} 替换为本附页订单号集合",
    ),
    (ATTACHMENT_HEADER_FONT_KEY, "string", DEFAULT_ATTACHMENT_HEADER_FONT, "合同附页页眉字体"),
    (ATTACHMENT_HEADER_SIZE_PT_KEY, "number", DEFAULT_ATTACHMENT_HEADER_SIZE_PT, "合同附页页眉字号，单位磅"),
    (ATTACHMENT_HEADER_BOLD_KEY, "boolean", DEFAULT_ATTACHMENT_HEADER_BOLD, "合同附页页眉是否加粗"),
    (ATTACHMENT_FOOTER_TEXT_KEY, "string", DEFAULT_ATTACHMENT_FOOTER_TEXT, "合同附页页脚右侧文字"),
    (ATTACHMENT_FOOTER_FONT_KEY, "string", DEFAULT_ATTACHMENT_FOOTER_FONT, "合同附页页脚字体"),
    (ATTACHMENT_FOOTER_SIZE_PT_KEY, "number", DEFAULT_ATTACHMENT_FOOTER_SIZE_PT, "合同附页页脚字号，单位磅"),
    (ATTACHMENT_FOOTER_BOLD_KEY, "boolean", DEFAULT_ATTACHMENT_FOOTER_BOLD, "合同附页页脚是否加粗"),
    (
        ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER_KEY,
        "boolean",
        DEFAULT_ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER,
        "合同附页页脚左侧是否显示页码",
    ),
    (
        ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY,
        "json",
        DEFAULT_ATTACHMENT_COLOR_UNIT_REPLACEMENTS,
        "合同附页颜色清单里的英文单位汉化映射，例如 bags/bag 转为 袋",
    ),
    (PI_DOCUMENT_IMAGE_QUALITY_KEY, "integer", DEFAULT_PI_DOCUMENT_IMAGE_QUALITY, "PI 输出文件业务图片清晰度百分比"),
    (
        ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY,
        "integer",
        DEFAULT_ATTACHMENT_DOCUMENT_IMAGE_QUALITY,
        "合同附页输出文件业务图片清晰度百分比",
    ),
    (INBOUND_ORDER_TEMPLATE_KEY, "string", DEFAULT_TEMPLATE_ID, "后续生成进仓单使用的模板版本"),
    (INBOUND_ORDER_SALESPERSON_KEY, "string", "", "进仓单默认业务员，可留空"),
    (INBOUND_ORDER_CONTACT_PHONE_KEY, "string", "", "进仓单默认联系电话，可留空"),
)


class BusinessSettingsOutput(BaseModel):
    default_customer_address: str
    attachment_header_template: str
    attachment_header_font: str
    attachment_header_size_pt: float
    attachment_header_bold: bool
    attachment_footer_text: str
    attachment_footer_font: str
    attachment_footer_size_pt: float
    attachment_footer_bold: bool
    attachment_footer_show_page_number: bool
    attachment_color_unit_replacements: dict[str, str]
    pi_document_image_quality: int
    attachment_document_image_quality: int
    inbound_order_salesperson: str
    inbound_order_contact_phone: str
    inbound_order_template_id: InboundOrderTemplateId


class BusinessSettingsUpdateInput(BaseModel):
    default_customer_address: str | None = None
    attachment_header_template: str | None = None
    attachment_header_font: str | None = None
    attachment_header_size_pt: float | None = None
    attachment_header_bold: bool | None = None
    attachment_footer_text: str | None = None
    attachment_footer_font: str | None = None
    attachment_footer_size_pt: float | None = None
    attachment_footer_bold: bool | None = None
    attachment_footer_show_page_number: bool | None = None
    attachment_color_unit_replacements: dict[str, Any] | None = None
    pi_document_image_quality: DocumentImageQualityValue | None = None
    attachment_document_image_quality: DocumentImageQualityValue | None = None
    inbound_order_salesperson: str | None = None
    inbound_order_contact_phone: str | None = None
    inbound_order_template_id: InboundOrderTemplateId | None = None


CONTACT_KEYS = {
    "inbound_order_salesperson": INBOUND_ORDER_SALESPERSON_KEY,
    "inbound_order_contact_phone": INBOUND_ORDER_CONTACT_PHONE_KEY,
}


def _scope(session, key):
    if key in CONTACT_KEYS.values() and session.info.get("staff"):
        return "account", session.info["actor_id"]
    return "global", None


def save_contact(session_factory, payload):
    from ..accounts.models import Account

    with session_scope(session_factory) as session:
        actor = session.info["actor_id"]
        session.get(Account, actor, with_for_update=True)
        for key, value_type, default, description in _BUSINESS_SETTING_DEFINITIONS:
            if key in CONTACT_KEYS.values() and not session.get(PlatformSettingDefinitionRecord, key):
                session.add(PlatformSettingDefinitionRecord(
                    key=key, value_type=value_type, default_value=default,
                    group="business", description=description, is_secret=False,
                ))
        session.flush()
        for field, key in CONTACT_KEYS.items():
            if field in payload.model_fields_set:
                _upsert_setting_value(session, key, _clean_text(getattr(payload, field)),
                                      updated_by_account_id=actor)


def get_business_settings(
    *,
    session_factory: sessionmaker[Session],
    configured_default_customer_address: str,
) -> BusinessSettingsOutput:
    with session_factory() as session:
        return _business_settings_from_session(
            session,
            configured_default_customer_address=configured_default_customer_address,
        )


def update_business_settings(
    *,
    session_factory: sessionmaker[Session],
    payload: BusinessSettingsUpdateInput,
    configured_default_customer_address: str,
    updated_by_account_id: str | None = None,
) -> BusinessSettingsOutput:
    with session_scope(session_factory) as session:
        _ensure_business_setting_definitions(session, configured_default_customer_address)
        current_settings = _business_settings_from_session(
            session,
            configured_default_customer_address=configured_default_customer_address,
        )
        values = {
            INBOUND_ORDER_TEMPLATE_KEY: payload.inbound_order_template_id
            if payload.inbound_order_template_id is not None
            else current_settings.inbound_order_template_id,
            ATTACHMENT_HEADER_TEMPLATE_KEY: _clean_text(payload.attachment_header_template)
            if payload.attachment_header_template is not None
            else current_settings.attachment_header_template,
            ATTACHMENT_HEADER_FONT_KEY: _clean_text(payload.attachment_header_font)
            if payload.attachment_header_font is not None
            else current_settings.attachment_header_font,
            ATTACHMENT_HEADER_SIZE_PT_KEY: payload.attachment_header_size_pt
            if payload.attachment_header_size_pt is not None
            else current_settings.attachment_header_size_pt,
            ATTACHMENT_HEADER_BOLD_KEY: payload.attachment_header_bold
            if payload.attachment_header_bold is not None
            else current_settings.attachment_header_bold,
            ATTACHMENT_FOOTER_TEXT_KEY: _clean_text(payload.attachment_footer_text)
            if payload.attachment_footer_text is not None
            else current_settings.attachment_footer_text,
            ATTACHMENT_FOOTER_FONT_KEY: _clean_text(payload.attachment_footer_font)
            if payload.attachment_footer_font is not None
            else current_settings.attachment_footer_font,
            ATTACHMENT_FOOTER_SIZE_PT_KEY: payload.attachment_footer_size_pt
            if payload.attachment_footer_size_pt is not None
            else current_settings.attachment_footer_size_pt,
            ATTACHMENT_FOOTER_BOLD_KEY: payload.attachment_footer_bold
            if payload.attachment_footer_bold is not None
            else current_settings.attachment_footer_bold,
            ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER_KEY: payload.attachment_footer_show_page_number
            if payload.attachment_footer_show_page_number is not None
            else current_settings.attachment_footer_show_page_number,
            ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY: normalize_color_unit_replacements(
                payload.attachment_color_unit_replacements
            )
            if payload.attachment_color_unit_replacements is not None
            else current_settings.attachment_color_unit_replacements,
            PI_DOCUMENT_IMAGE_QUALITY_KEY: payload.pi_document_image_quality
            if payload.pi_document_image_quality is not None
            else current_settings.pi_document_image_quality,
            ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY: payload.attachment_document_image_quality
            if payload.attachment_document_image_quality is not None
            else current_settings.attachment_document_image_quality,
            INBOUND_ORDER_SALESPERSON_KEY: _clean_text(payload.inbound_order_salesperson)
            if payload.inbound_order_salesperson is not None
            else current_settings.inbound_order_salesperson,
            INBOUND_ORDER_CONTACT_PHONE_KEY: _clean_text(payload.inbound_order_contact_phone)
            if payload.inbound_order_contact_phone is not None
            else current_settings.inbound_order_contact_phone,
        }
        values[ATTACHMENT_HEADER_TEMPLATE_KEY] = values[ATTACHMENT_HEADER_TEMPLATE_KEY] or DEFAULT_ATTACHMENT_HEADER_TEMPLATE
        values[ATTACHMENT_HEADER_FONT_KEY] = values[ATTACHMENT_HEADER_FONT_KEY] or DEFAULT_ATTACHMENT_HEADER_FONT
        values[ATTACHMENT_HEADER_SIZE_PT_KEY] = _positive_float(
            values[ATTACHMENT_HEADER_SIZE_PT_KEY],
            DEFAULT_ATTACHMENT_HEADER_SIZE_PT,
        )
        values[ATTACHMENT_FOOTER_TEXT_KEY] = values[ATTACHMENT_FOOTER_TEXT_KEY] or DEFAULT_ATTACHMENT_FOOTER_TEXT
        values[ATTACHMENT_FOOTER_FONT_KEY] = values[ATTACHMENT_FOOTER_FONT_KEY] or DEFAULT_ATTACHMENT_FOOTER_FONT
        values[ATTACHMENT_FOOTER_SIZE_PT_KEY] = _positive_float(
            values[ATTACHMENT_FOOTER_SIZE_PT_KEY],
            DEFAULT_ATTACHMENT_FOOTER_SIZE_PT,
        )
        values[PI_DOCUMENT_IMAGE_QUALITY_KEY] = _bounded_integer_setting(
            values[PI_DOCUMENT_IMAGE_QUALITY_KEY],
            DEFAULT_PI_DOCUMENT_IMAGE_QUALITY,
            minimum=0,
            maximum=100,
        )
        values[ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY] = _bounded_integer_setting(
            values[ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY],
            DEFAULT_ATTACHMENT_DOCUMENT_IMAGE_QUALITY,
            minimum=0,
            maximum=100,
        )
        for key, value in values.items():
            if session.info.get("staff") and (key in CONTACT_KEYS.values() or key == ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY):
                continue
            _upsert_setting_value(
                session,
                key,
                value,
                updated_by_account_id=updated_by_account_id,
            )
    return get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=configured_default_customer_address,
    )


def _business_settings_from_session(
    session: Session,
    *,
    configured_default_customer_address: str,
) -> BusinessSettingsOutput:
    return BusinessSettingsOutput(
        inbound_order_template_id=_read_setting(session, INBOUND_ORDER_TEMPLATE_KEY) or DEFAULT_TEMPLATE_ID,
        default_customer_address="",  # Legacy response shape. Never inject a shared buyer address.
        attachment_header_template=_clean_text(_read_setting(session, ATTACHMENT_HEADER_TEMPLATE_KEY))
        or DEFAULT_ATTACHMENT_HEADER_TEMPLATE,
        attachment_header_font=_clean_text(_read_setting(session, ATTACHMENT_HEADER_FONT_KEY))
        or DEFAULT_ATTACHMENT_HEADER_FONT,
        attachment_header_size_pt=_positive_float(
            _read_setting(session, ATTACHMENT_HEADER_SIZE_PT_KEY),
            DEFAULT_ATTACHMENT_HEADER_SIZE_PT,
        ),
        attachment_header_bold=_bool_setting(
            _read_setting(session, ATTACHMENT_HEADER_BOLD_KEY),
            DEFAULT_ATTACHMENT_HEADER_BOLD,
        ),
        attachment_footer_text=_clean_text(_read_setting(session, ATTACHMENT_FOOTER_TEXT_KEY))
        or DEFAULT_ATTACHMENT_FOOTER_TEXT,
        attachment_footer_font=_clean_text(_read_setting(session, ATTACHMENT_FOOTER_FONT_KEY))
        or DEFAULT_ATTACHMENT_FOOTER_FONT,
        attachment_footer_size_pt=_positive_float(
            _read_setting(session, ATTACHMENT_FOOTER_SIZE_PT_KEY),
            DEFAULT_ATTACHMENT_FOOTER_SIZE_PT,
        ),
        attachment_footer_bold=_bool_setting(
            _read_setting(session, ATTACHMENT_FOOTER_BOLD_KEY),
            DEFAULT_ATTACHMENT_FOOTER_BOLD,
        ),
        attachment_footer_show_page_number=_bool_setting(
            _read_setting(session, ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER_KEY),
            DEFAULT_ATTACHMENT_FOOTER_SHOW_PAGE_NUMBER,
        ),
        attachment_color_unit_replacements=normalize_color_unit_replacements(
            _dict_setting(_read_setting(session, ATTACHMENT_COLOR_UNIT_REPLACEMENTS_KEY))
        ),
        pi_document_image_quality=_bounded_integer_setting(
            _read_setting(session, PI_DOCUMENT_IMAGE_QUALITY_KEY),
            DEFAULT_PI_DOCUMENT_IMAGE_QUALITY,
            minimum=0,
            maximum=100,
        ),
        attachment_document_image_quality=_bounded_integer_setting(
            _read_setting(session, ATTACHMENT_DOCUMENT_IMAGE_QUALITY_KEY),
            DEFAULT_ATTACHMENT_DOCUMENT_IMAGE_QUALITY,
            minimum=0,
            maximum=100,
        ),
        inbound_order_salesperson=_clean_text(
            _read_setting(session, INBOUND_ORDER_SALESPERSON_KEY)
        )
        or "",
        inbound_order_contact_phone=_clean_text(
            _read_setting(session, INBOUND_ORDER_CONTACT_PHONE_KEY)
        )
        or "",
    )


def business_settings_from_session(
    session: Session,
    *,
    configured_default_customer_address: str,
) -> BusinessSettingsOutput:
    return _business_settings_from_session(
        session,
        configured_default_customer_address=configured_default_customer_address,
    )


def inbound_order_setting_values_from_session(session: Session) -> tuple[str, str, str]:
    keys = (*CONTACT_KEYS.values(), INBOUND_ORDER_TEMPLATE_KEY)
    values = {key: _read_setting(session, key) for key in keys}
    return (
        _clean_text(values.get(INBOUND_ORDER_SALESPERSON_KEY)) or "",
        _clean_text(values.get(INBOUND_ORDER_CONTACT_PHONE_KEY)) or "",
        _clean_text(values.get(INBOUND_ORDER_TEMPLATE_KEY)) or DEFAULT_TEMPLATE_ID,
    )


def _ensure_business_setting_definitions(session: Session, configured_default_customer_address: str) -> None:
    definitions = _BUSINESS_SETTING_DEFINITIONS
    for key, value_type, default_value, description in definitions:
        existing = session.get(PlatformSettingDefinitionRecord, key)
        if existing is not None:
            existing.default_value = default_value
            existing.group = "business"
            existing.description = description
            existing.is_secret = False
            existing.value_type = value_type
            continue
        session.add(
            PlatformSettingDefinitionRecord(
                key=key,
                value_type=value_type,
                default_value=default_value,
                group="business",
                description=description,
                is_secret=False,
            )
        )


def _upsert_setting_value(
    session: Session,
    key: str,
    value: Any,
    *,
    updated_by_account_id: str | None,
) -> None:
    current = session.scalar(
        select(PlatformSettingValueRecord).where(
            PlatformSettingValueRecord.key == key,
            PlatformSettingValueRecord.scope_type == _scope(session, key)[0],
            PlatformSettingValueRecord.scope_id == _scope(session, key)[1],
        )
    )
    updated_at = datetime.now().isoformat()
    if current is None:
        session.add(
            PlatformSettingValueRecord(
                id=new_compact_id("setting"),
                key=key,
                scope_type=_scope(session, key)[0],
                scope_id=_scope(session, key)[1],
                value=value,
                updated_by_account_id=updated_by_account_id,
                updated_at=updated_at,
            )
        )
        return
    current.value = value
    current.updated_by_account_id = updated_by_account_id
    current.updated_at = updated_at


def _read_setting(session: Session, key: str) -> Any:
    record = session.scalar(
        select(PlatformSettingValueRecord).where(
            PlatformSettingValueRecord.key == key,
            PlatformSettingValueRecord.scope_type == _scope(session, key)[0],
            PlatformSettingValueRecord.scope_id == _scope(session, key)[1],
        )
    )
    if record is None:
        return None
    return record.value


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _positive_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return number


def _bool_setting(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return default


def _bounded_integer_setting(
    value: Any,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
        number = int(value.strip())
    else:
        return default
    if number < minimum or number > maximum:
        return default
    return number


def _dict_setting(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return value
