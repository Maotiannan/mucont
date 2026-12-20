import re
from typing import Any

from mu_contract_api.modules.platform.schemas import (
    NotificationEvent,
    NotificationRenderRequest,
    NotificationTemplate,
)

_VARIABLE_PATTERN = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")


def render_notification_event(request: NotificationRenderRequest) -> NotificationEvent:
    if request.channel_switches.get(request.channel) is False:
        return NotificationEvent(
            template_key=request.template_key,
            channel=request.channel,
            language=request.preferred_language,
            body="",
            recipient_account_id=request.recipient_account_id,
            object_type=request.object_type,
            object_id=request.object_id,
            status="skipped",
            skip_reason="channel_disabled",
        )

    template = _select_template(
        request.templates,
        key=request.template_key,
        channel=request.channel,
        preferred_language=request.preferred_language,
        fallback_language=request.fallback_language,
    )
    _validate_variables(template, request.variables)

    return NotificationEvent(
        template_key=request.template_key,
        channel=request.channel,
        language=template.language,
        subject=_render_template(template.subject_template, request.variables)
        if template.subject_template
        else None,
        body=_render_template(template.body_template, request.variables) or "",
        recipient_account_id=request.recipient_account_id,
        object_type=request.object_type,
        object_id=request.object_id,
        status="queued",
    )


def _select_template(
    templates: list[NotificationTemplate],
    *,
    key: str,
    channel: str,
    preferred_language: str,
    fallback_language: str,
) -> NotificationTemplate:
    language_priority = [preferred_language]
    if fallback_language != preferred_language:
        language_priority.append(fallback_language)

    for language in language_priority:
        for template in templates:
            if (
                template.enabled
                and template.key == key
                and template.channel == channel
                and template.language == language
            ):
                return template

    raise ValueError(f"No enabled notification template for {key}/{channel}")


def _validate_variables(template: NotificationTemplate, variables: dict[str, Any]) -> None:
    placeholders = set(_VARIABLE_PATTERN.findall(template.body_template))
    if template.subject_template:
        placeholders.update(_VARIABLE_PATTERN.findall(template.subject_template))
    required = set(template.required_variables) | placeholders
    missing = sorted(name for name in required if name not in variables)
    if missing:
        raise ValueError(f"Missing notification variables: {', '.join(missing)}")


def _render_template(template: str | None, variables: dict[str, Any]) -> str | None:
    if template is None:
        return None

    def replace(match: re.Match[str]) -> str:
        return str(variables[match.group(1)])

    return _VARIABLE_PATTERN.sub(replace, template)
