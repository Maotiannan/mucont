from uuid import uuid4


def new_compact_id(prefix: str, *, max_length: int = 36, suffix_length: int = 16) -> str:
    suffix = uuid4().hex[:suffix_length]
    normalized_prefix = prefix.strip("-") or "id"
    prefix_length = max_length - len(suffix) - 1
    if prefix_length <= 0:
        return suffix[:max_length]
    return f"{normalized_prefix[:prefix_length].rstrip('-')}-{suffix}"
