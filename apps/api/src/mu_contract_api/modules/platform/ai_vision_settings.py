from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.models import PlatformSettingDefinitionRecord, PlatformSettingValueRecord

AI_VISION_PROVIDER_KEY = "ai_vision.provider"
AI_VISION_BASE_URL_KEY = "ai_vision.base_url"
AI_VISION_MODEL_KEY = "ai_vision.model"
AI_VISION_API_KEY_KEY = "ai_vision.api_key"
AI_VISION_SYSTEM_PROMPT_KEY = "ai_vision.system_prompt"

DEFAULT_AI_VISION_PROVIDER = "智谱 GLM"
DEFAULT_AI_VISION_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_AI_VISION_MODEL = "glm-4.6v"
DEFAULT_AI_VISION_SYSTEM_PROMPT = """你是厂商资料识别助手。
只从用户上传的图片或文档内容中抽取厂商资料，返回 JSON。
识别不到或不确定的字段必须返回空字符串，不要猜测。
字段包括 factory_full_name、production_address、unified_social_credit_code、payment_name、bank_account、bank_name。
如果同一字段存在多个候选且无法判断主值，将字段留空，并把候选说明写入 warnings。"""

_AI_VISION_SETTING_DEFINITIONS: tuple[tuple[str, str, Any, str, bool], ...] = (
    (AI_VISION_PROVIDER_KEY, "string", DEFAULT_AI_VISION_PROVIDER, "AI 识图服务商", False),
    (AI_VISION_BASE_URL_KEY, "string", DEFAULT_AI_VISION_BASE_URL, "AI 识图接口地址", False),
    (AI_VISION_MODEL_KEY, "string", DEFAULT_AI_VISION_MODEL, "AI 识图模型", False),
    (AI_VISION_API_KEY_KEY, "string", None, "AI 识图 API Key", True),
    (AI_VISION_SYSTEM_PROMPT_KEY, "string", DEFAULT_AI_VISION_SYSTEM_PROMPT, "AI 识图系统提示词", False),
)


class AiVisionSettingsOutput(BaseModel):
    provider: str
    base_url: str
    model: str
    api_key: str | None = None
    api_key_masked: str
    system_prompt: str


class AiVisionSettingsUpdateInput(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    system_prompt: str | None = None


class AiVisionSettingsTestOutput(BaseModel):
    ok: bool
    message: str


def get_ai_vision_settings(
    *,
    session_factory: sessionmaker[Session],
    reveal_api_key: bool = False,
) -> AiVisionSettingsOutput:
    with session_factory() as session:
        settings = _ai_vision_settings_from_session(session, reveal_api_key=reveal_api_key)
    return settings


def update_ai_vision_settings(
    *,
    session_factory: sessionmaker[Session],
    payload: AiVisionSettingsUpdateInput,
    updated_by_account_id: str | None = None,
) -> AiVisionSettingsOutput:
    with session_scope(session_factory) as session:
        _ensure_ai_vision_setting_definitions(session)
        current = _ai_vision_settings_from_session(session, reveal_api_key=True)
        values = {
            AI_VISION_PROVIDER_KEY: _clean_text(payload.provider) or current.provider,
            AI_VISION_BASE_URL_KEY: _clean_text(payload.base_url) or current.base_url,
            AI_VISION_MODEL_KEY: _clean_text(payload.model) or current.model,
            AI_VISION_SYSTEM_PROMPT_KEY: _clean_text(payload.system_prompt) or current.system_prompt,
        }
        for key, value in values.items():
            _upsert_global_setting_value(session, key, value, updated_by_account_id=updated_by_account_id)
        if payload.api_key is not None:
            _upsert_global_setting_value(
                session,
                AI_VISION_API_KEY_KEY,
                _clean_text(payload.api_key),
                updated_by_account_id=updated_by_account_id,
            )
        return _ai_vision_settings_from_session(session, reveal_api_key=False)


def test_ai_vision_settings_config(
    *,
    session_factory: sessionmaker[Session],
) -> AiVisionSettingsTestOutput:
    settings = get_ai_vision_settings(session_factory=session_factory, reveal_api_key=True)
    if not _clean_text(settings.api_key):
        raise ValueError("请先填写 AI 识图 API Key")
    if not _clean_text(settings.base_url):
        raise ValueError("请先填写 AI 识图接口地址")
    if not _clean_text(settings.model):
        raise ValueError("请先填写 AI 识图模型")
    return AiVisionSettingsTestOutput(ok=True, message="AI 识图设置已填写")


def _ai_vision_settings_from_session(
    session: Session,
    *,
    reveal_api_key: bool,
) -> AiVisionSettingsOutput:
    api_key = _clean_text(_read_global_setting(session, AI_VISION_API_KEY_KEY))
    return AiVisionSettingsOutput(
        provider=_clean_text(_read_global_setting(session, AI_VISION_PROVIDER_KEY)) or DEFAULT_AI_VISION_PROVIDER,
        base_url=_clean_text(_read_global_setting(session, AI_VISION_BASE_URL_KEY)) or DEFAULT_AI_VISION_BASE_URL,
        model=_clean_text(_read_global_setting(session, AI_VISION_MODEL_KEY)) or DEFAULT_AI_VISION_MODEL,
        api_key=api_key if reveal_api_key else None,
        api_key_masked=_mask_secret(api_key),
        system_prompt=_clean_text(_read_global_setting(session, AI_VISION_SYSTEM_PROMPT_KEY))
        or DEFAULT_AI_VISION_SYSTEM_PROMPT,
    )


def _ensure_ai_vision_setting_definitions(session: Session) -> None:
    for key, value_type, default_value, description, is_secret in _AI_VISION_SETTING_DEFINITIONS:
        existing = session.get(PlatformSettingDefinitionRecord, key)
        if existing is not None:
            existing.value_type = value_type
            existing.default_value = default_value
            existing.group = "ai_vision"
            existing.description = description
            existing.is_secret = is_secret
            continue
        session.add(
            PlatformSettingDefinitionRecord(
                key=key,
                value_type=value_type,
                default_value=default_value,
                group="ai_vision",
                description=description,
                is_secret=is_secret,
            )
        )


def _upsert_global_setting_value(
    session: Session,
    key: str,
    value: Any,
    *,
    updated_by_account_id: str | None,
) -> None:
    current = session.scalar(
        select(PlatformSettingValueRecord).where(
            PlatformSettingValueRecord.key == key,
            PlatformSettingValueRecord.scope_type == "global",
            PlatformSettingValueRecord.scope_id.is_(None),
        )
    )
    updated_at = datetime.now().isoformat()
    if current is None:
        session.add(
            PlatformSettingValueRecord(
                id=new_compact_id("setting"),
                key=key,
                scope_type="global",
                scope_id=None,
                value=value,
                updated_by_account_id=updated_by_account_id,
                updated_at=updated_at,
            )
        )
        return
    current.value = value
    current.updated_by_account_id = updated_by_account_id
    current.updated_at = updated_at


def _read_global_setting(session: Session, key: str) -> Any:
    record = session.scalar(
        select(PlatformSettingValueRecord).where(
            PlatformSettingValueRecord.key == key,
            PlatformSettingValueRecord.scope_type == "global",
            PlatformSettingValueRecord.scope_id.is_(None),
        )
    )
    if record is None:
        return None
    return record.value


def _mask_secret(value: str | None) -> str:
    cleaned = _clean_text(value)
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None
