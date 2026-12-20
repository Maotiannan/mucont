"""Narrow, reviewed historical backfill; no generation or automatic identity guessing."""
from sqlalchemy import select

from mu_contract_api.modules.invoice_sync.history import apply_candidate, preview_batch
from mu_contract_api.modules.invoice_sync.legacy_identity import binding_records
from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.invoice_sync.snapshot import digest
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch


def _bindings(item):
    groups = item['groups']
    bindings = {g['billingGroupId']: g['ledgerCustomerId'] for g in groups}
    if not bindings or len(bindings) != len(groups):
        raise ValueError('Explicit unique customer bindings are required')
    return bindings


def preview_selection(session, selection):
    items = selection['items']
    ids = [item['invoiceBatchId'] for item in items]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('Select nonempty unique invoice batches')
    records = []
    for selected in items:
        bindings = _bindings(selected)
        batch = session.get(InvoiceBatchRecord, selected['invoiceBatchId'])
        result = (preview_batch(session, batch, legacy_bindings=bindings) if batch else
                  {'invoiceBatchId': selected['invoiceBatchId'], 'status': 'blocked', 'reason': 'source_unavailable'})
        if result['status'] == 'ready':
            payload = result['payload']
            expected_groups = {g['billingGroupId']: g for g in selected['groups']}
            same = (payload['generationId'] == selected['generationId']
                    and payload['documentVersion'] == selected['documentVersion']
                    and payload['invoiceNo'] == selected['invoiceNo']
                    and batch.invoice_number == selected['invoiceNo'])
            for customer in payload['customers']:
                expected = expected_groups[customer['billingGroupId']]
                same = same and (customer['totalAmount'] == expected['amount']
                    and customer['muledgerCustomerId'] == expected['ledgerCustomerId']
                    and customer['orderRefs'] == [{'sourceOrderNo': o['source'], 'displayOrderNo': o['display']}
                                                  for o in expected['orderRefs']])
            if not same:
                result = {**result, 'status': 'blocked', 'reason': 'selected_frozen_facts_changed'}
        records.append({**result, 'legacyBindings': bindings})
    report = {'schemaVersion': 1, 'operation': 'explicit_legacy_identity_backfill', 'items': records}
    return {**report, 'planSha256': digest(report)}


def apply_plan(session, report, *, expected_plan_sha256, actor_account_id, reason):
    """Caller owns one transaction; validate all items before inserting any."""
    body = {k: v for k, v in report.items() if k != 'planSha256'}
    if (report.get('operation') != 'explicit_legacy_identity_backfill' or report.get('schemaVersion') != 1
            or digest(body) != expected_plan_sha256 or report.get('planSha256') != expected_plan_sha256):
        raise ValueError('Reviewed plan fingerprint mismatch')
    items = report['items']
    if not items or any(i['status'] != 'ready' for i in items):
        raise ValueError('Every selected invoice must be ready')
    expected_by_id = {i['invoiceBatchId']: i for i in items}
    if len(expected_by_id) != len(items):
        raise ValueError('Duplicate selected batch')
    # All roots precede customer locks and the final global cursor lock, including multi-item plans.
    batches = list(session.scalars(select(InvoiceBatchRecord).where(
        InvoiceBatchRecord.id.in_(expected_by_id)).order_by(InvoiceBatchRecord.shipment_id, InvoiceBatchRecord.id)))
    if len(batches) != len(items):
        raise ValueError('Selected source unavailable')
    for batch in batches:
        lock_invoice_batch(session, batch.id)
    all_bindings = {}
    for item in items:
        for key, value in item['legacyBindings'].items():
            if key in all_bindings and all_bindings[key] != value:
                raise ValueError('Conflicting reviewed customer bindings')
            all_bindings[key] = value
    binding_records(session, all_bindings, lock=True)
    for batch in batches:
        expected = expected_by_id[batch.id]
        current = preview_batch(session, batch, legacy_bindings=expected['legacyBindings'])
        if current['status'] == 'already_published':
            existing = session.get(Publication, current['generationId'])
            if (current['generationId'] != expected['generationId'] or existing is None
                    or existing.payload_sha256 != digest(expected['payload'])
                    or existing.payload != expected['payload'] or existing.input_sha256 != expected['inputSha256']):
                raise ValueError('A different publication already exists')
        elif current['status'] != 'ready' or current.get('proofSha256') != expected.get('proofSha256'):
            raise ValueError('Selected preview changed; no publication written')
    results = []
    for batch in batches:
        expected = expected_by_id[batch.id]
        result = apply_candidate(session, expected, legacy_bindings=expected['legacyBindings'],
                                 actor_account_id=actor_account_id, reason=reason,
                                 plan_sha256=expected_plan_sha256)
        if result not in {'published', 'already_published'}:
            raise ValueError('Selected preview changed; roll back the entire transaction')
        results.append({'invoiceBatchId': batch.id, 'result': result})
    return results
