from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from mu_contract_api.modules.platform.ai_vision_settings import AiVisionSettingsOutput

RECOGNITION_FIELD_KEYS = {
    "factory_full_name": "full_name",
    "production_address": "production_address",
    "unified_social_credit_code": "unified_social_credit_code",
    "payment_name": "payment_name",
    "bank_account": "bank_account",
    "bank_name": "bank_name",
}

SUPPORTED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
SUPPORTED_DOCUMENT_SUFFIXES = {".pdf", ".doc", ".docx"}


class FactoryAttachmentRecognitionResult(BaseModel):
    extracted_fields: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    raw_result: dict[str, Any] = Field(default_factory=dict)


def recognize_factory_attachment(
    *,
    settings: AiVisionSettingsOutput,
    file_name: str,
    content_type: str | None,
    content: bytes,
    http_client: httpx.Client | None = None,
) -> FactoryAttachmentRecognitionResult:
    api_key = _clean_text(settings.api_key)
    if not api_key:
        raise ValueError("请先填写 AI 识图 API Key")
    if not content:
        raise ValueError("附件内容为空，无法识别")
    base_url = _normalize_base_url(settings.base_url)
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=60)
    try:
        if _is_image(file_name=file_name, content_type=content_type):
            raw = _recognize_image(
                client=client,
                base_url=base_url,
                api_key=api_key,
                settings=settings,
                file_name=file_name,
                content_type=content_type or "application/octet-stream",
                content=content,
            )
        else:
            parsed_text = _parse_document(
                client=client,
                base_url=base_url,
                api_key=api_key,
                file_name=file_name,
                content_type=content_type or "application/octet-stream",
                content=content,
            )
            raw = _recognize_document_text(
                client=client,
                base_url=base_url,
                api_key=api_key,
                settings=settings,
                file_name=file_name,
                parsed_text=parsed_text,
            )
        return _normalize_recognition_payload(raw)
    finally:
        if owns_client:
            client.close()


def parse_recognition_json(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if not cleaned:
        return {}
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("AI 返回格式异常，未返回 JSON 对象")
    return parsed


def _recognize_image(
    *,
    client: httpx.Client,
    base_url: str,
    api_key: str,
    settings: AiVisionSettingsOutput,
    file_name: str,
    content_type: str,
    content: bytes,
) -> dict[str, Any]:
    data_url = f"data:{content_type};base64,{base64.b64encode(content).decode('ascii')}"
    payload = {
        "model": settings.model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": settings.system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"请识别这个厂商附件中的资料字段：{file_name}"},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
    }
    return _chat_completion_json(client=client, base_url=base_url, api_key=api_key, payload=payload)


def _recognize_document_text(
    *,
    client: httpx.Client,
    base_url: str,
    api_key: str,
    settings: AiVisionSettingsOutput,
    file_name: str,
    parsed_text: str,
) -> dict[str, Any]:
    payload = {
        "model": settings.model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": settings.system_prompt},
            {
                "role": "user",
                "content": f"请从厂商附件 {file_name} 的解析文本中抽取厂商资料字段，只返回 JSON：\n{parsed_text}",
            },
        ],
    }
    return _chat_completion_json(client=client, base_url=base_url, api_key=api_key, payload=payload)


def _chat_completion_json(
    *,
    client: httpx.Client,
    base_url: str,
    api_key: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        f"{base_url}/chat/completions",
        headers=_auth_headers(api_key),
        json=payload,
    )
    response.raise_for_status()
    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("AI 返回格式异常，未找到识别内容") from exc
    if isinstance(content, dict):
        return content
    return parse_recognition_json(str(content))


def _parse_document(
    *,
    client: httpx.Client,
    base_url: str,
    api_key: str,
    file_name: str,
    content_type: str,
    content: bytes,
) -> str:
    suffix = Path(file_name).suffix.lower()
    if suffix not in SUPPORTED_DOCUMENT_SUFFIXES:
        raise ValueError("仅支持图片、PDF、Word 文件")
    response = client.post(
        f"{base_url}/files/parser/sync",
        headers=_auth_headers(api_key),
        data={"tool_type": "prime-sync", "file_type": suffix.lstrip(".")},
        files={"file": (file_name, content, content_type)},
    )
    response.raise_for_status()
    parsed_text = _extract_parser_text(response.json())
    if not parsed_text:
        raise ValueError("文件解析未返回可识别文本")
    return parsed_text


def _extract_parser_text(payload: dict[str, Any]) -> str:
    for key in ["content", "text", "markdown"]:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    data = payload.get("data")
    if isinstance(data, dict):
        return _extract_parser_text(data)
    if isinstance(data, str) and data.strip():
        return data.strip()
    return ""


def _normalize_recognition_payload(payload: dict[str, Any]) -> FactoryAttachmentRecognitionResult:
    fields: dict[str, str] = {}
    for source_key, target_key in RECOGNITION_FIELD_KEYS.items():
        value = _clean_text(payload.get(source_key))
        if value:
            fields[target_key] = value
    warnings_value = payload.get("warnings")
    warnings = [str(item).strip() for item in warnings_value if str(item).strip()] if isinstance(warnings_value, list) else []
    return FactoryAttachmentRecognitionResult(
        extracted_fields=fields,
        warnings=warnings,
        raw_result=payload,
    )


def _is_image(*, file_name: str, content_type: str | None) -> bool:
    normalized_content_type = (content_type or "").split(";")[0].strip().lower()
    if normalized_content_type in SUPPORTED_IMAGE_TYPES:
        return True
    return Path(file_name).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}


def _auth_headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"}


def _normalize_base_url(value: str) -> str:
    return (value or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None
