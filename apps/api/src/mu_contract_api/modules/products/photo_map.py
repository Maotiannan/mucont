from dataclasses import dataclass

from mu_contract_api.modules.products.normalizer import clean_text


@dataclass(frozen=True)
class ProductPhotoMapResult:
    photos_by_record_id: dict[str, list[str]]
    matched_count: int
    unmatched_photo_rows: list[dict[str, str]]
    product_record_ids_without_photo: set[str]


def build_photo_map(
    product_keys: set[tuple[str, str]],
    photo_rows: list[dict[str, str]],
) -> ProductPhotoMapResult:
    product_keys_by_record_id = {record_id: item_no for record_id, item_no in product_keys}
    photos_by_record_id: dict[str, list[str]] = {}
    unmatched: list[dict[str, str]] = []

    for row in photo_rows:
        record_id = clean_text(row.get("RecordID"))
        item_no = clean_text(row.get("ItemNo"))
        file_name = clean_text(row.get("FileName"))
        if (
            record_id is None
            or item_no is None
            or file_name is None
            or product_keys_by_record_id.get(record_id) != item_no
        ):
            unmatched.append(dict(row))
            continue
        photos_by_record_id.setdefault(record_id, []).append(file_name)

    product_record_ids_without_photo = set(product_keys_by_record_id) - set(photos_by_record_id)
    return ProductPhotoMapResult(
        photos_by_record_id=photos_by_record_id,
        matched_count=sum(len(files) for files in photos_by_record_id.values()),
        unmatched_photo_rows=unmatched,
        product_record_ids_without_photo=product_record_ids_without_photo,
    )
