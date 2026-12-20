from mu_contract_api.modules.i18n.catalog import TRANSLATIONS

DEFAULT_LOCALE = "zh-CN"


def translate(key: str, locale: str, variables: dict[str, object] | None = None) -> str:
    by_locale = TRANSLATIONS[key]
    template = by_locale.get(locale) or by_locale[DEFAULT_LOCALE]
    return template.format(**(variables or {}))
