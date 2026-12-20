from sqlalchemy import select

from mu_contract_api.modules.shipments.models import InvoiceBatchRecord


def metadata_query(session, batch_ids):
    ids = list(dict.fromkeys(batch_ids))
    batches = {b.id: b for b in session.scalars(select(InvoiceBatchRecord).where(InvoiceBatchRecord.id.in_(ids)))}
    return {"schemaVersion": 1, "items": [metadata_view(batches[bid]) if bid in batches else
            {"invoiceBatchId": bid, "availability": "not_found"} for bid in ids]}


def metadata_view(batch):
    header = batch.header_snapshot or {}
    selection = header.get("credit_insurance")
    credit = None
    if isinstance(selection, dict) and isinstance(selection.get("companyName"), str):
        credit = {"creditRecordId": selection.get("creditRecordId"), "companyName": selection["companyName"],
                  "sourceVersion": str(selection["sourceVersion"]) if selection.get("sourceVersion") is not None else None}
    pointer = header.get("bill_of_lading_copy")
    file = None
    if isinstance(pointer, dict) and pointer.get("versionId"):
        file = {"versionId": pointer["versionId"], "fileName": pointer["fileName"],
                "contentType": pointer["contentType"], "byteSize": pointer["byteSize"],
                "sha256": pointer["contentHash"].removeprefix("sha256:")}
    return {"invoiceBatchId": batch.id, "availability": "available", "metadataVersion": batch.row_version,
            "sourceUpdatedAt": batch.updated_at, "departureDate": header.get("departure_date"),
            "estimatedArrivalDate": header.get("estimated_arrival_date"), "releaseDate": header.get("release_date"),
            "creditInsurance": credit, "billOfLading": file}
