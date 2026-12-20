from __future__ import annotations

from dataclasses import dataclass

from mu_contract_api.modules.products.contract_graphics import strip_slash_asset_references


AttachmentRequirementSignature = tuple[str, float | None, bool, str]


@dataclass(frozen=True)
class AttachmentGroupSignature:
    packing_text: str = ""
    quality_text: str = ""
    other_requirements: tuple[AttachmentRequirementSignature, ...] = ()


def normalize_attachment_text(value: object) -> str:
    return strip_slash_asset_references(str(value).strip() if value is not None else "").strip()


def attachment_group_signatures_are_compatible(
    left: AttachmentGroupSignature,
    right: AttachmentGroupSignature,
) -> bool:
    return all(
        not (_value_present(left_value) and _value_present(right_value))
        or left_value == right_value
        for left_value, right_value in zip(_values(left), _values(right), strict=True)
    )


def merge_attachment_group_signatures(
    left: AttachmentGroupSignature,
    right: AttachmentGroupSignature,
) -> AttachmentGroupSignature:
    merged = [
        left_value if _value_present(left_value) else right_value
        for left_value, right_value in zip(_values(left), _values(right), strict=True)
    ]
    return AttachmentGroupSignature(
        packing_text=merged[0],
        quality_text=merged[1],
        other_requirements=merged[2],
    )


def _values(signature: AttachmentGroupSignature) -> tuple[object, object, object]:
    return (
        normalize_attachment_text(signature.packing_text),
        normalize_attachment_text(signature.quality_text),
        tuple(
            (
                normalize_attachment_text(requirement[0]),
                requirement[1],
                requirement[2],
                requirement[3],
            )
            for requirement in signature.other_requirements
        ),
    )


def _value_present(value: object) -> bool:
    if isinstance(value, tuple):
        return bool(value)
    return bool(str(value).strip()) if value is not None else False
