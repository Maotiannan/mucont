from dataclasses import dataclass, field
from enum import StrEnum


class ProductVisibilityMode(StrEnum):
    ALL = "all"
    CUSTOMER_GROUP = "customer_group"
    CATEGORY_TAG = "category_tag"
    PRODUCT_ALLOWLIST = "product_allowlist"
    PRODUCT_BLOCKLIST = "product_blocklist"


@dataclass(frozen=True)
class ProductVisibilityRule:
    mode: ProductVisibilityMode
    customer_ids: set[str] = field(default_factory=set)
    customer_group_ids: set[str] = field(default_factory=set)
    category_tags: set[str] = field(default_factory=set)
    product_ids: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class ProductVisibilityContext:
    customer_id: str
    customer_group_ids: set[str]
    product_id: str
    product_category_tags: set[str]


def _rule_matches(context: ProductVisibilityContext, rule: ProductVisibilityRule) -> bool:
    if rule.mode == ProductVisibilityMode.ALL:
        return True
    if rule.mode == ProductVisibilityMode.CUSTOMER_GROUP:
        return bool(context.customer_group_ids & rule.customer_group_ids)
    if rule.mode == ProductVisibilityMode.CATEGORY_TAG:
        return bool(context.product_category_tags & rule.category_tags)
    if rule.mode in {ProductVisibilityMode.PRODUCT_ALLOWLIST, ProductVisibilityMode.PRODUCT_BLOCKLIST}:
        return context.product_id in rule.product_ids
    return False


def is_product_visible_for_customer(
    context: ProductVisibilityContext,
    rules: list[ProductVisibilityRule],
) -> bool:
    block_rules = [rule for rule in rules if rule.mode == ProductVisibilityMode.PRODUCT_BLOCKLIST]
    if any(_rule_matches(context, rule) for rule in block_rules):
        return False

    allow_rules = [rule for rule in rules if rule.mode != ProductVisibilityMode.PRODUCT_BLOCKLIST]
    return any(_rule_matches(context, rule) for rule in allow_rules)
