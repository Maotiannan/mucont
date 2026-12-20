from decimal import Decimal, ROUND_HALF_UP

from mu_contract_api.modules.sales.schemas import (
    ConfirmedQuote,
    ContractStatus,
    CustomerContract,
    InquiryDraft,
    InquiryStatus,
    QuoteItemInput,
    QuoteStatus,
    QuoteVersion,
    SignatureEvidence,
    utc_now_iso,
)


class SalesWorkflowError(ValueError):
    pass


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _quote_snapshot(quote: QuoteVersion) -> dict[str, object]:
    return {
        "quote_version_id": quote.id,
        "inquiry_id": quote.inquiry_id,
        "customer_id": quote.customer_id,
        "version_number": quote.version_number,
        "items": [
            {
                "product_id": item.product_id,
                "item_no": item.item_no,
                "quantity": str(item.quantity),
                "unit": item.unit,
                "unit_price": _money(item.unit_price),
                "currency": item.currency,
                "amount": _money(item.amount),
                "packing": item.packing,
                "delivery_note": item.delivery_note,
                "visible_remark": item.visible_remark,
            }
            for item in quote.items
        ],
    }


def submit_inquiry(inquiry: InquiryDraft, submitted_at: str | None = None) -> InquiryDraft:
    if not inquiry.items:
        raise SalesWorkflowError("Inquiry requires at least one product item")
    if any(item.quantity <= 0 for item in inquiry.items):
        raise SalesWorkflowError("Inquiry item quantity must be greater than zero")
    return inquiry.model_copy(
        update={
            "status": InquiryStatus.SUBMITTED,
            "submitted_at": submitted_at or utc_now_iso(),
        }
    )


def create_quote_version(
    inquiry: InquiryDraft,
    items: list[QuoteItemInput],
    existing_versions: list[QuoteVersion],
) -> QuoteVersion:
    if inquiry.status not in {InquiryStatus.SUBMITTED, InquiryStatus.REVISION_REQUESTED}:
        raise SalesWorkflowError("Only submitted or revision-requested inquiries can be quoted")
    if not items:
        raise SalesWorkflowError("Quote requires at least one item")
    if any(item.quantity <= 0 or item.unit_price < 0 for item in items):
        raise SalesWorkflowError("Quote item quantity and price must be valid")
    if any(version.status == QuoteStatus.SENT for version in existing_versions):
        raise SalesWorkflowError("Create a new quote only after the sent version is revised or confirmed")
    next_version = max((version.version_number for version in existing_versions), default=0) + 1
    return QuoteVersion(
        id=f"{inquiry.id}-quote-v{next_version}",
        inquiry_id=inquiry.id,
        customer_id=inquiry.customer_id,
        version_number=next_version,
        status=QuoteStatus.DRAFT,
        items=items,
    )


def send_quote_version(quote: QuoteVersion, sent_at: str | None = None) -> QuoteVersion:
    if quote.status != QuoteStatus.DRAFT:
        raise SalesWorkflowError("Only draft quote versions can be sent")
    sent = quote.model_copy(
        update={
            "status": QuoteStatus.SENT,
            "sent_at": sent_at or utc_now_iso(),
        }
    )
    return sent.model_copy(update={"snapshot": _quote_snapshot(sent)})


def request_quote_revision(quote: QuoteVersion, customer_comment: str) -> QuoteVersion:
    if quote.status != QuoteStatus.SENT:
        raise SalesWorkflowError("Only sent quote versions can receive customer revision requests")
    return quote.model_copy(
        update={
            "status": QuoteStatus.REVISION_REQUESTED,
            "customer_comment": customer_comment,
        }
    )


def confirm_quote_version(quote: QuoteVersion, confirmed_by_account_id: str) -> ConfirmedQuote:
    if quote.status != QuoteStatus.SENT:
        raise SalesWorkflowError("Only sent quote versions can be confirmed")
    return ConfirmedQuote(
        quote_version_id=quote.id,
        inquiry_id=quote.inquiry_id,
        customer_id=quote.customer_id,
        status=QuoteStatus.CONFIRMED,
        confirmed_by_account_id=confirmed_by_account_id,
        confirmed_at=utc_now_iso(),
        snapshot=quote.snapshot or _quote_snapshot(quote),
    )


def create_contract_from_confirmed_quote(
    quote: ConfirmedQuote,
    contract_id: str,
    delivery_date: str,
    payment_terms: str,
    trade_terms: str,
    port: str,
    remarks: str | None = None,
) -> CustomerContract:
    if quote.status != QuoteStatus.CONFIRMED:
        raise SalesWorkflowError("Contract can only be created from a confirmed quote version")
    return CustomerContract(
        id=contract_id,
        customer_id=quote.customer_id,
        quote_version_id=quote.quote_version_id,
        status=ContractStatus.ADMIN_REVIEW,
        delivery_date=delivery_date,
        payment_terms=payment_terms,
        trade_terms=trade_terms,
        port=port,
        remarks=remarks,
        snapshot={
            "quote_version_id": quote.quote_version_id,
            "confirmed_at": quote.confirmed_at,
            "delivery_date": delivery_date,
            "payment_terms": payment_terms,
            "trade_terms": trade_terms,
            "port": port,
            "remarks": remarks,
            "quote_snapshot": quote.snapshot,
        },
    )


def send_contract_to_customer(contract: CustomerContract, contract_file_hash: str) -> CustomerContract:
    if contract.status != ContractStatus.ADMIN_REVIEW:
        raise SalesWorkflowError("Only admin-reviewed contracts can be sent to customers")
    return contract.model_copy(
        update={
            "status": ContractStatus.SENT_TO_CUSTOMER,
            "contract_file_hash": contract_file_hash,
        }
    )


def record_contract_signature(
    contract: CustomerContract,
    evidence: SignatureEvidence,
) -> CustomerContract:
    if contract.status != ContractStatus.SENT_TO_CUSTOMER:
        raise SalesWorkflowError("Only contracts sent to customers can be signed")
    if evidence.original_contract_hash != contract.contract_file_hash:
        raise SalesWorkflowError("Signature must reference the exact sent contract file hash")
    return contract.model_copy(
        update={
            "status": ContractStatus.CUSTOMER_SIGNED,
            "signature_evidence": evidence,
        }
    )


def can_generate_supplier_attachments(contract: CustomerContract) -> bool:
    return contract.status in {
        ContractStatus.CUSTOMER_SIGNED,
        ContractStatus.ADMIN_ACCEPTED,
        ContractStatus.COMPLETED,
    }
