from sqlalchemy.orm import Session

from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)


CUSTOMER_VISIBLE_SHIPMENT_CHECKPOINTS = ("customer-visible-wording",)


def require_customer_visible_shipment_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    object_type: str,
    object_id: str,
) -> ManualReviewEvidenceReference:
    return require_manual_review_evidence(
        session,
        evidence_id=evidence_id,
        requirement=ManualReviewEvidenceRequirement(
            gate_id="customer-visible-documents",
            object_type=object_type,
            object_id=object_id,
            required_checkpoint_ids=list(CUSTOMER_VISIBLE_SHIPMENT_CHECKPOINTS),
        ),
    )
