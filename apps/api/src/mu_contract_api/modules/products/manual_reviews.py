from sqlalchemy.orm import Session

from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)


PRODUCT_IMPORT_CHECKPOINTS = ("customer-visible-wording", "template-selection")
TEMPLATE_MAINTENANCE_CHECKPOINTS = ("template-selection", "rendered-layout")


def require_product_import_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    import_run_id: str,
) -> ManualReviewEvidenceReference:
    return require_manual_review_evidence(
        session,
        evidence_id=evidence_id,
        requirement=ManualReviewEvidenceRequirement(
            gate_id="customer-visible-documents",
            object_type="product_import_run",
            object_id=import_run_id,
            required_checkpoint_ids=list(PRODUCT_IMPORT_CHECKPOINTS),
        ),
    )


def require_template_profile_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    template_profile_id: str,
) -> ManualReviewEvidenceReference:
    return require_manual_review_evidence(
        session,
        evidence_id=evidence_id,
        requirement=ManualReviewEvidenceRequirement(
            gate_id="reference-case-layout-coverage",
            object_type="template_profile",
            object_id=template_profile_id,
            required_checkpoint_ids=list(TEMPLATE_MAINTENANCE_CHECKPOINTS),
        ),
    )


def require_template_rule_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    template_rule_id: str,
) -> ManualReviewEvidenceReference:
    return require_manual_review_evidence(
        session,
        evidence_id=evidence_id,
        requirement=ManualReviewEvidenceRequirement(
            gate_id="reference-case-layout-coverage",
            object_type="template_rule",
            object_id=template_rule_id,
            required_checkpoint_ids=list(TEMPLATE_MAINTENANCE_CHECKPOINTS),
        ),
    )


def require_template_rule_batch_evidence(
    session: Session,
    *,
    evidence_id: str | None,
    batch_id: str,
) -> ManualReviewEvidenceReference:
    return require_manual_review_evidence(
        session,
        evidence_id=evidence_id,
        requirement=ManualReviewEvidenceRequirement(
            gate_id="reference-case-layout-coverage",
            object_type="template_rule_batch",
            object_id=batch_id,
            required_checkpoint_ids=list(TEMPLATE_MAINTENANCE_CHECKPOINTS),
        ),
    )
