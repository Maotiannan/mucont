import re


_UNIT_TRANSLATION: dict[str, str] = {
    "个": "pc",
    "只": "pc",
    "件": "pc",
    "支": "pc",
    "条": "pc",
    "片": "pc",
    "pc": "pc",
    "pcs": "pc",
    "piece": "pc",
    "pieces": "pc",
    "包": "bag",
    "袋": "bag",
    "bag": "bag",
    "bags": "bag",
    "箱": "ctn",
    "ctn": "ctn",
    "ctns": "ctn",
    "carton": "ctn",
    "cartons": "ctn",
    "盒": "box",
    "box": "box",
    "boxes": "box",
    "卷": "roll",
    "roll": "roll",
    "rolls": "roll",
    "套": "set",
    "set": "set",
    "sets": "set",
    "米": "m",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "码": "yd",
    "yd": "yd",
    "yds": "yd",
    "yard": "yd",
    "yards": "yd",
    "打": "doz",
    "dozen": "doz",
    "doz": "doz",
    "对": "pair",
    "双": "pair",
    "pair": "pair",
    "pairs": "pair",
    "公斤": "kg",
    "千克": "kg",
    "kg": "kg",
    "kgs": "kg",
    "克": "g",
    "g": "g",
    "吨": "ton",
    "ton": "ton",
    "tons": "ton",
}


def translate_unit_to_english_seed(value: str | None) -> str | None:
    """Seed PI-facing English unit from a product's factory-facing unit."""
    cleaned = _clean_unit(value)
    if not cleaned:
        return None
    normalized = _normalize_unit(cleaned)
    translated = _UNIT_TRANSLATION.get(normalized)
    if translated:
        return translated
    if cleaned.isascii():
        return normalized
    return cleaned


def _clean_unit(value: str | None) -> str:
    return str(value or "").strip()


def _normalize_unit(value: str) -> str:
    normalized = value.strip().casefold()
    normalized = normalized.replace("（", "(").replace("）", ")")
    normalized = re.sub(r"\s+", "", normalized)
    normalized = normalized.strip("().,，。/\\")
    return normalized
