from dataclasses import dataclass

from mu_contract_api.modules.accounts.models import AccountKind, InternalRole


@dataclass(frozen=True)
class AccountNode:
    id: str
    account_kind: AccountKind
    parent_id: str | None
    level: int | None
    internal_role: InternalRole | None


def map_muledger_role(base_role: str, level: int) -> InternalRole:
    normalized = base_role.strip().upper()
    if normalized == "ADMIN" and level == 1:
        return InternalRole.ROOT_ADMIN
    if normalized == "ADMIN" and level == 2:
        return InternalRole.BRANCH_ADMIN
    if normalized == "SALES" and level == 3:
        return InternalRole.SALES
    if normalized == "USER" and level == 4:
        return InternalRole.INTERNAL_USER
    raise ValueError(f"Unsupported MULEDGER role/level combination: {base_role}/{level}")


def _node_map(nodes: list[AccountNode]) -> dict[str, AccountNode]:
    return {node.id: node for node in nodes}


def _children_map(nodes: list[AccountNode]) -> dict[str, list[str]]:
    children: dict[str, list[str]] = {}
    for node in nodes:
        if node.parent_id is None:
            continue
        children.setdefault(node.parent_id, []).append(node.id)
    return children


def ancestor_ids(account_id: str, nodes: list[AccountNode]) -> set[str]:
    by_id = _node_map(nodes)
    result: set[str] = set()
    cursor = by_id.get(account_id)
    while cursor and cursor.parent_id:
        parent = by_id.get(cursor.parent_id)
        if parent is None or parent.id in result:
            break
        result.add(parent.id)
        cursor = parent
    return result


def descendant_ids(account_id: str, nodes: list[AccountNode]) -> set[str]:
    children = _children_map(nodes)
    result: set[str] = set()
    stack = list(children.get(account_id, []))
    while stack:
        child_id = stack.pop()
        if child_id in result:
            continue
        result.add(child_id)
        stack.extend(children.get(child_id, []))
    return result


def visible_account_ids(account_id: str, nodes: list[AccountNode]) -> set[str]:
    return {account_id, *ancestor_ids(account_id, nodes), *descendant_ids(account_id, nodes)}


def can_manage_account(actor_id: str, target_id: str, nodes: list[AccountNode]) -> bool:
    if actor_id == target_id:
        return False
    return target_id in descendant_ids(actor_id, nodes)
