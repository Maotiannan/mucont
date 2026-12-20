"""把 PI 颜色清单文本本地化后再填入合同附页：

1. 英文颜色/单位替换成中文或中英混排（black→Black(黑色)、ctns→箱 等）；
2. 给符合规则的三位数字色号添加 B 前缀（=123箱 / 123=各 / 逗号分隔的三位色号），
   跳过 868、870 以及已带 B 的；
3. 可选增强：对 #123 这种「#+三位数」加 B（默认关闭）。

从前端文本宏移植，仅保留转换逻辑。
"""

from __future__ import annotations

import re
from collections.abc import Mapping

_BLANK = r"[ \t　]"
_SEP = r"[,，;；\r\n]"
_SKIP_DIGITS = {"868", "870"}

# (英文词, 已存在的中文括注, 最终替换文本)
_COLOR_PAIRS = (
    ("black", "黑色", "Black(黑色)"),
    ("white", "白色", "White(白色)"),
    ("gold", "金色", "Gold(金色)"),
    ("silver", "银色", "Silver(银色)"),
)

# 注意：保留原宏顺序，复数形式在前，避免 ctns 被先替换成「箱s」。
DEFAULT_COLOR_LIST_UNIT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("ctns", "箱"),
    ("ctn", "箱"),
    ("each", "各"),
    ("cards", "卡"),
    ("card", "卡"),
    ("rolls", "卷"),
    ("roll", "卷"),
    ("bales", "包"),
    ("bale", "包"),
    ("bags", "袋"),
    ("bag", "袋"),
    ("pcs", "扎"),
)


def normalize_color_unit_replacements(
    unit_replacements: Mapping[str, object] | None = None,
) -> dict[str, str]:
    normalized = dict(DEFAULT_COLOR_LIST_UNIT_REPLACEMENTS)
    for raw_src, raw_dst in (unit_replacements or {}).items():
        src = str(raw_src).strip()
        dst = str(raw_dst).strip()
        if src and dst:
            normalized[src] = dst
    return normalized


def _ordered_unit_replacements(
    unit_replacements: Mapping[str, object] | None = None,
) -> list[tuple[str, str]]:
    normalized = normalize_color_unit_replacements(unit_replacements)
    return sorted(normalized.items(), key=lambda pair: len(pair[0]), reverse=True)


def _apply_word_replacements(text: str, *, unit_replacements: Mapping[str, object] | None = None) -> str:
    for english, chinese, final in _COLOR_PAIRS:
        # 已是「White(白色)」的不再重复括注。
        pattern = re.compile(
            rf"\b{re.escape(english)}\b(?!\({re.escape(chinese)}\))",
            re.IGNORECASE,
        )
        text = pattern.sub(final, text)
    for src, dst in _ordered_unit_replacements(unit_replacements):
        text = re.compile(re.escape(src), re.IGNORECASE).sub(dst, text)
    return text


def _add_b(match: re.Match, exceptions=_SKIP_DIGITS) -> str:
    head, blanks_before, existing_b, digits, blanks_after = match.groups()
    if existing_b and existing_b.upper() == "B":
        return match.group(0)
    if digits in exceptions:
        return match.group(0)
    return f"{head}{blanks_before}B{digits}{blanks_after}"


def _add_b_prefix_rules(text: str, exceptions=_SKIP_DIGITS) -> str:
    rule1 = re.compile(rf"(=)({_BLANK}*)(B?)(\d{{3}})({_BLANK}*)(?=箱)", re.IGNORECASE)
    rule2 = re.compile(rf"(^|{_SEP})({_BLANK}*)(B?)(\d{{3}})({_BLANK}*)(?==)", re.IGNORECASE)
    rule3 = re.compile(rf"(^|{_SEP})({_BLANK}*)(B?)(\d{{3}})({_BLANK}*)(?={_SEP}|$)", re.IGNORECASE)
    for rule in (rule1, rule2, rule3):
        text = rule.sub(lambda match: _add_b(match, exceptions), text)
    return text


def _add_b_for_hash(text: str) -> str:
    rule = re.compile(
        rf"(^|{_SEP})({_BLANK}*#)(B?)(\d{{3}})({_BLANK}*)(?=[,，;；=\r\n]|$)",
        re.IGNORECASE,
    )

    def _repl(match: re.Match) -> str:
        head, hash_part, existing_b, digits, blanks_after = match.groups()
        if existing_b and existing_b.upper() == "B":
            return match.group(0)
        if digits in _SKIP_DIGITS:
            return match.group(0)
        return f"{head}{hash_part}B{digits}{blanks_after}"

    return rule.sub(_repl, text)


def transform_color_list(
    text: str | None,
    *,
    handle_hash: bool = False,
    unit_replacements: Mapping[str, object] | None = None,
) -> str:
    result = str(text or "")
    if not result.strip():
        return result
    from .personal_colors import Rules
    if isinstance(unit_replacements, Rules):
        rules = unit_replacements
        for mapping, words in ((rules.names, True), (rules.units, False)):
            if not mapping:
                continue
            keys = "|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True))
            pattern = rf"\b(?:{keys})\b(?![（(])" if words else keys
            result = re.sub(pattern, lambda m: mapping.get(m[0].casefold(), m[0]), result, flags=re.I)
        return _add_b_prefix_rules(result, set(rules.exceptions)) if rules.prefix else result
    result = _apply_word_replacements(result, unit_replacements=unit_replacements)
    result = _add_b_prefix_rules(result)
    if handle_hash:
        result = _add_b_for_hash(result)
    return result
