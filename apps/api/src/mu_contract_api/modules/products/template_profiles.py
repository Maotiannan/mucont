from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.platform.manual_reviews import ManualReviewEvidenceReference
from mu_contract_api.modules.products.manual_reviews import (
    require_template_profile_evidence,
    require_template_rule_batch_evidence,
    require_template_rule_evidence,
)
from mu_contract_api.modules.products.models import Product, ProductOverride, ProductTemplateRule, TemplateProfile
from mu_contract_api.modules.reference_cases.format_audit import inspect_reference_case_paths
from mu_contract_api.modules.reference_cases.schemas import ReferenceCasePathSignature

TemplateMatchScope = Literal[
    "product",
    "customer_product",
    "customer_product_type",
    "product_type",
    "customer",
    "document_default",
]


class TemplateReferenceCaseIssue(BaseModel):
    relative_path: str
    code: str
    severity: Literal["warning", "error"]
    message: str


class TemplateReferenceCaseReview(BaseModel):
    status: Literal["ready", "needs_review"]
    issue_count: int = 0
    missing_reference_count: int = 0
    unconfigured_reference_count: int = 0
    failed_signature_count: int = 0
    limited_signature_count: int = 0
    inspected_reference_count: int = 0
    issues: list[TemplateReferenceCaseIssue] = Field(default_factory=list)


def _empty_reference_case_review() -> TemplateReferenceCaseReview:
    return TemplateReferenceCaseReview(status="ready")


class TemplateProfileOutput(BaseModel):
    id: str
    document_kind: str
    display_name: str
    description: str | None = None
    source_family: str
    reference_paths: list[str] = Field(default_factory=list)
    reference_case_signatures: list[ReferenceCasePathSignature] = Field(default_factory=list)
    reference_case_review: TemplateReferenceCaseReview = Field(default_factory=_empty_reference_case_review)
    manual_gate_id: str | None = None
    active: bool = True


class TemplateProfileRecommendation(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    document_kind: str
    customer_id: str | None = None
    template_profile: TemplateProfileOutput
    rule_id: str
    match_scope: TemplateMatchScope
    priority: int


class TemplateProfileUpsertInput(BaseModel):
    id: str
    document_kind: str
    display_name: str
    description: str | None = None
    source_family: str
    reference_paths: list[str] = Field(default_factory=list)
    manual_gate_id: str | None = None
    active: bool = True


class TemplateProfileExecuteInput(TemplateProfileUpsertInput):
    manual_review_evidence_id: str | None = None


class TemplateRuleUpsertInput(BaseModel):
    id: str
    document_kind: str
    product_type: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    template_profile_id: str
    priority: int = 100
    active: bool = True
    notes: str | None = None
    updated_at: str


class TemplateRuleExecuteInput(TemplateRuleUpsertInput):
    manual_review_evidence_id: str | None = None


class TemplateRuleBatchUpsertInput(BaseModel):
    rows: list[TemplateRuleUpsertInput]


class TemplateRuleBatchExecuteInput(TemplateRuleBatchUpsertInput):
    batch_id: str
    manual_review_evidence_id: str | None = None


class TemplateRuleOutput(BaseModel):
    id: str
    document_kind: str
    product_type: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    template_profile_id: str
    priority: int
    active: bool
    notes: str | None = None
    updated_at: str
    match_scope: TemplateMatchScope
    template_profile_reference_case_review: TemplateReferenceCaseReview = Field(
        default_factory=_empty_reference_case_review
    )


class TemplateProfileExecuteOutput(TemplateProfileOutput):
    manual_review_evidence: ManualReviewEvidenceReference


class TemplateRuleExecuteOutput(TemplateRuleOutput):
    manual_review_evidence: ManualReviewEvidenceReference


class TemplateRuleBatchRowError(BaseModel):
    row: int
    rule_id: str | None = None
    message: str


class TemplateRuleBatchPreviewOutput(BaseModel):
    total_rows: int
    valid_rows: int
    failed_rows: int
    errors: list[TemplateRuleBatchRowError] = Field(default_factory=list)
    rules: list[TemplateRuleOutput] = Field(default_factory=list)


class TemplateRuleBatchExecuteOutput(TemplateRuleBatchPreviewOutput):
    batch_id: str
    manual_review_evidence: ManualReviewEvidenceReference


class TemplateCatalogSeedResult(BaseModel):
    inserted_profiles: list[str] = Field(default_factory=list)
    existing_profiles: list[str] = Field(default_factory=list)
    inserted_rules: list[str] = Field(default_factory=list)
    existing_rules: list[str] = Field(default_factory=list)


class TemplateProfileRecommendationError(LookupError):
    pass


DEFAULT_TEMPLATE_PROFILES: tuple[TemplateProfileUpsertInput, ...] = (
    TemplateProfileUpsertInput(
        id="pi-finished-goods",
        document_kind="pi",
        display_name="Finished goods PI",
        description="Default PI layout based on reviewed PI samples.",
        source_family="PI",
        reference_paths=[],
        manual_gate_id="customer-visible-documents",
        active=True,
    ),
    TemplateProfileUpsertInput(
        id="invoice-finished-goods",
        document_kind="invoice",
        display_name="Finished goods invoice",
        description="Default commercial invoice layout based on reviewed INV samples.",
        source_family="INV",
        reference_paths=[],
        manual_gate_id="customer-visible-documents",
        active=True,
    ),
    TemplateProfileUpsertInput(
        id="contract-attachment-finished-goods",
        document_kind="contract_attachment",
        display_name="Finished goods contract attachment",
        description="Default supplier contract attachment layout for finished goods.",
        source_family="Contract attach",
        reference_paths=[],
        manual_gate_id="customer-visible-documents",
        active=True,
    ),
    TemplateProfileUpsertInput(
        id="mark-finished-goods",
        document_kind="mark",
        display_name="Finished goods mark",
        description="Default shipping mark layout based on the shared mark sample.",
        source_family="mark",
        reference_paths=[],
        manual_gate_id="customer-visible-documents",
        active=True,
    ),
    TemplateProfileUpsertInput(
        id="packing-details-formal-upload",
        document_kind="packing_details",
        display_name="Formal Packing Details upload",
        description="Human-maintained formal Packing Details file profile.",
        source_family="manual-upload",
        reference_paths=[],
        manual_gate_id="packing-details-final-layout",
        active=True,
    ),
)


DEFAULT_TEMPLATE_RULES: tuple[TemplateRuleUpsertInput, ...] = tuple(
    [
        TemplateRuleUpsertInput(
            id=f"rule-{profile.id}",
            document_kind=profile.document_kind,
            product_type="成品",
            customer_id=None,
            product_id=None,
            template_profile_id=profile.id,
            priority=100,
            active=True,
            notes="Built-in finished-goods default. Operators can override with customer or product-specific rules.",
            updated_at="2026-05-20T00:00:00+08:00",
        )
        for profile in DEFAULT_TEMPLATE_PROFILES
    ]
    + [
        TemplateRuleUpsertInput(
            id=f"rule-{profile.id}-document-default",
            document_kind=profile.document_kind,
            product_type=None,
            customer_id=None,
            product_id=None,
            template_profile_id=profile.id,
            priority=900,
            active=True,
            notes="Built-in document default used when no product-type rule matches.",
            updated_at="2026-05-20T00:00:00+08:00",
        )
        for profile in DEFAULT_TEMPLATE_PROFILES
    ]
)


def list_template_profiles(
    *,
    session_factory: sessionmaker[Session],
    document_kind: str | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> list[TemplateProfileOutput]:
    with session_factory() as session:
        statement = select(TemplateProfile).where(TemplateProfile.active.is_(True))
        if document_kind:
            statement = statement.where(TemplateProfile.document_kind == document_kind)
        records = session.scalars(statement.order_by(TemplateProfile.document_kind, TemplateProfile.id)).all()
        return [
            _profile_output(
                record,
                project_root=project_root,
                reference_case_roots=reference_case_roots,
            )
            for record in records
        ]


def list_template_rules(
    *,
    session_factory: sessionmaker[Session],
    document_kind: str | None = None,
    include_inactive: bool = False,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> list[TemplateRuleOutput]:
    with session_factory() as session:
        statement = select(ProductTemplateRule)
        if document_kind:
            statement = statement.where(ProductTemplateRule.document_kind == document_kind)
        if not include_inactive:
            statement = statement.where(ProductTemplateRule.active.is_(True))
        records = session.scalars(
            statement.order_by(
                ProductTemplateRule.document_kind,
                ProductTemplateRule.priority,
                ProductTemplateRule.id,
            )
        ).all()
        return [
            _rule_output(
                record,
                session=session,
                project_root=project_root,
                reference_case_roots=reference_case_roots,
            )
            for record in records
        ]


def seed_default_template_catalog(
    *,
    session_factory: sessionmaker[Session],
) -> TemplateCatalogSeedResult:
    inserted_profiles: list[str] = []
    existing_profiles: list[str] = []
    inserted_rules: list[str] = []
    existing_rules: list[str] = []

    with session_factory() as session:
        for payload in DEFAULT_TEMPLATE_PROFILES:
            output = preview_template_profile_upsert(payload)
            if session.get(TemplateProfile, output.id) is not None:
                existing_profiles.append(output.id)
                continue
            session.add(
                TemplateProfile(
                    **output.model_dump(
                        mode="json",
                        exclude={"reference_case_signatures", "reference_case_review"},
                    )
                )
            )
            inserted_profiles.append(output.id)

        session.flush()

        for payload in DEFAULT_TEMPLATE_RULES:
            output = _normalized_rule_output(payload)
            _validate_rule_references(output, session)
            if session.get(ProductTemplateRule, output.id) is not None:
                existing_rules.append(output.id)
                continue
            session.add(
                ProductTemplateRule(
                    **output.model_dump(
                        mode="json",
                        exclude={"match_scope", "template_profile_reference_case_review"},
                    )
                )
            )
            inserted_rules.append(output.id)

        session.commit()

    return TemplateCatalogSeedResult(
        inserted_profiles=inserted_profiles,
        existing_profiles=existing_profiles,
        inserted_rules=inserted_rules,
        existing_rules=existing_rules,
    )


def preview_template_profile_upsert(
    payload: TemplateProfileUpsertInput,
    *,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateProfileOutput:
    reference_paths = _clean_reference_paths(payload.reference_paths)
    reference_case_signatures = _reference_case_signatures(
        reference_paths,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    return TemplateProfileOutput(
        id=_required_text(payload.id, "template profile id"),
        document_kind=_required_text(payload.document_kind, "document kind"),
        display_name=_required_text(payload.display_name, "display name"),
        description=_optional_text(payload.description),
        source_family=_required_text(payload.source_family, "source family"),
        reference_paths=reference_paths,
        reference_case_signatures=reference_case_signatures,
        reference_case_review=_reference_case_review(reference_case_signatures),
        manual_gate_id=_optional_text(payload.manual_gate_id),
        active=payload.active,
    )


def execute_template_profile_upsert(
    payload: TemplateProfileExecuteInput,
    *,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateProfileExecuteOutput:
    output = preview_template_profile_upsert(
        payload,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    with session_factory() as session:
        manual_review_evidence = require_template_profile_evidence(
            session,
            evidence_id=payload.manual_review_evidence_id,
            template_profile_id=output.id,
        )
        record = session.get(TemplateProfile, output.id)
        values = output.model_dump(mode="json", exclude={"reference_case_signatures", "reference_case_review"})
        if record is None:
            record = TemplateProfile(**values)
            session.add(record)
        else:
            for key, value in values.items():
                setattr(record, key, value)
        session.commit()
        session.refresh(record)
        persisted = _profile_output(
            record,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
        return TemplateProfileExecuteOutput(
            **persisted.model_dump(mode="json"),
            manual_review_evidence=manual_review_evidence,
        )


def preview_template_rule_upsert(
    payload: TemplateRuleUpsertInput,
    *,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateRuleOutput:
    output = _normalized_rule_output(payload)
    with session_factory() as session:
        profile = _validate_rule_references(output, session)
        return output.model_copy(
            update={
                "template_profile_reference_case_review": _profile_reference_case_review(
                    profile,
                    project_root=project_root,
                    reference_case_roots=reference_case_roots,
                )
            }
        )


def execute_template_rule_upsert(
    payload: TemplateRuleExecuteInput,
    *,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateRuleExecuteOutput:
    output = _normalized_rule_output(payload)
    with session_factory() as session:
        _validate_rule_references(output, session)
        manual_review_evidence = require_template_rule_evidence(
            session,
            evidence_id=payload.manual_review_evidence_id,
            template_rule_id=output.id,
        )
        record = session.get(ProductTemplateRule, output.id)
        values = output.model_dump(mode="json", exclude={"match_scope", "template_profile_reference_case_review"})
        if record is None:
            record = ProductTemplateRule(**values)
            session.add(record)
        else:
            for key, value in values.items():
                setattr(record, key, value)
        session.commit()
        session.refresh(record)
        persisted = _rule_output(
            record,
            session=session,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
        return TemplateRuleExecuteOutput(
            **persisted.model_dump(mode="json"),
            manual_review_evidence=manual_review_evidence,
        )


def preview_template_rule_batch_upsert(
    payload: TemplateRuleBatchUpsertInput,
    *,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateRuleBatchPreviewOutput:
    rules: list[TemplateRuleOutput] = []
    errors: list[TemplateRuleBatchRowError] = []
    with session_factory() as session:
        for index, row in enumerate(payload.rows, start=1):
            rule_id = _optional_text(row.id)
            try:
                output = _normalized_rule_output(row)
                profile = _validate_rule_references(output, session)
                rules.append(
                    output.model_copy(
                        update={
                            "template_profile_reference_case_review": _profile_reference_case_review(
                                profile,
                                project_root=project_root,
                                reference_case_roots=reference_case_roots,
                            )
                        }
                    )
                )
            except ValueError as exc:
                errors.append(TemplateRuleBatchRowError(row=index, rule_id=rule_id, message=str(exc)))
    return TemplateRuleBatchPreviewOutput(
        total_rows=len(payload.rows),
        valid_rows=len(rules),
        failed_rows=len(errors),
        errors=errors,
        rules=rules,
    )


def execute_template_rule_batch_upsert(
    payload: TemplateRuleBatchExecuteInput,
    *,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateRuleBatchExecuteOutput:
    batch_id = _required_text(payload.batch_id, "template rule batch id")
    preview = preview_template_rule_batch_upsert(
        payload,
        session_factory=session_factory,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    if preview.failed_rows:
        raise ValueError(f"batch has {preview.failed_rows} invalid template rule rows; run preview and fix errors before execute")

    with session_factory() as session:
        manual_review_evidence = require_template_rule_batch_evidence(
            session,
            evidence_id=payload.manual_review_evidence_id,
            batch_id=batch_id,
        )
        persisted_rules: list[TemplateRuleOutput] = []
        for rule in preview.rules:
            record = session.get(ProductTemplateRule, rule.id)
            values = rule.model_dump(mode="json", exclude={"match_scope", "template_profile_reference_case_review"})
            if record is None:
                record = ProductTemplateRule(**values)
                session.add(record)
            else:
                for key, value in values.items():
                    setattr(record, key, value)
            session.flush()
            persisted_rules.append(
                _rule_output(
                    record,
                    session=session,
                    project_root=project_root,
                    reference_case_roots=reference_case_roots,
                )
            )
        session.commit()
        return TemplateRuleBatchExecuteOutput(
            batch_id=batch_id,
            total_rows=preview.total_rows,
            valid_rows=preview.valid_rows,
            failed_rows=0,
            errors=[],
            rules=persisted_rules,
            manual_review_evidence=manual_review_evidence,
        )


def recommend_template_profile(
    *,
    product_id: str,
    document_kind: str,
    customer_id: str | None,
    session_factory: sessionmaker[Session],
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateProfileRecommendation:
    with session_factory() as session:
        product = session.get(Product, product_id)
        if product is None:
            raise TemplateProfileRecommendationError(f"Product {product_id} was not found")

        override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product.id))
        product_type = _product_type(override)
        rules = session.scalars(
            select(ProductTemplateRule)
            .where(ProductTemplateRule.document_kind == document_kind)
            .where(ProductTemplateRule.active.is_(True))
            .order_by(ProductTemplateRule.priority.asc(), ProductTemplateRule.id.asc())
        ).all()
        matches: list[tuple[int, ProductTemplateRule, TemplateProfile, TemplateMatchScope]] = []
        for rule in rules:
            if rule.product_id is not None and rule.product_id != product.id:
                continue
            if rule.customer_id is not None and rule.customer_id != customer_id:
                continue
            if rule.product_type is not None and rule.product_type != product_type:
                continue

            profile = session.get(TemplateProfile, rule.template_profile_id)
            if profile is None or not profile.active:
                continue
            score, scope = _match_score(rule)
            matches.append((score, rule, profile, scope))

        if not matches:
            raise TemplateProfileRecommendationError(
                "No template profile rule matched "
                f"product_id={product_id}, product_type={product_type}, document_kind={document_kind}"
            )

        _, rule, profile, scope = sorted(
            matches,
            key=lambda item: (-item[0], item[1].priority, item[1].id),
        )[0]
        return TemplateProfileRecommendation(
            product_id=product.id,
            item_no=product.item_no,
            product_type=product_type,
            document_kind=document_kind,
            customer_id=customer_id,
            template_profile=_profile_output(
                profile,
                project_root=project_root,
                reference_case_roots=reference_case_roots,
            ),
            rule_id=rule.id,
            match_scope=scope,
            priority=rule.priority,
        )


def _product_type(override: ProductOverride | None) -> str:
    normalized = override.category.strip() if override and override.category else ""
    return normalized or "unclassified"


def _match_score(rule: ProductTemplateRule) -> tuple[int, TemplateMatchScope]:
    if rule.product_id and rule.customer_id:
        return 400, "customer_product"
    if rule.product_id:
        return 300, "product"
    if rule.customer_id and rule.product_type:
        return 200, "customer_product_type"
    if rule.product_type:
        return 100, "product_type"
    if rule.customer_id:
        return 50, "customer"
    return 0, "document_default"


def _profile_output(
    record: TemplateProfile,
    *,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateProfileOutput:
    reference_case_signatures = _reference_case_signatures(
        record.reference_paths,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    return TemplateProfileOutput(
        id=record.id,
        document_kind=record.document_kind,
        display_name=record.display_name,
        description=record.description,
        source_family=record.source_family,
        reference_paths=record.reference_paths,
        reference_case_signatures=reference_case_signatures,
        reference_case_review=_reference_case_review(reference_case_signatures),
        manual_gate_id=record.manual_gate_id,
        active=record.active,
    )


def _rule_output(
    record: ProductTemplateRule,
    *,
    session: Session | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> TemplateRuleOutput:
    _, scope = _match_score(record)
    profile = session.get(TemplateProfile, record.template_profile_id) if session is not None else None
    return TemplateRuleOutput(
        id=record.id,
        document_kind=record.document_kind,
        product_type=record.product_type,
        customer_id=record.customer_id,
        product_id=record.product_id,
        template_profile_id=record.template_profile_id,
        priority=record.priority,
        active=record.active,
        notes=record.notes,
        updated_at=record.updated_at,
        match_scope=scope,
        template_profile_reference_case_review=_profile_reference_case_review(
            profile,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        ),
    )


def _normalized_rule_output(payload: TemplateRuleUpsertInput) -> TemplateRuleOutput:
    normalized = TemplateRuleOutput(
        id=_required_text(payload.id, "template rule id"),
        document_kind=_required_text(payload.document_kind, "document kind"),
        product_type=_optional_text(payload.product_type),
        customer_id=_optional_text(payload.customer_id),
        product_id=_optional_text(payload.product_id),
        template_profile_id=_required_text(payload.template_profile_id, "template profile id"),
        priority=payload.priority,
        active=payload.active,
        notes=_optional_text(payload.notes),
        updated_at=_required_text(payload.updated_at, "updated at"),
        match_scope="document_default",
    )
    score_probe = ProductTemplateRule(
        id=normalized.id,
        document_kind=normalized.document_kind,
        product_type=normalized.product_type,
        customer_id=normalized.customer_id,
        product_id=normalized.product_id,
        template_profile_id=normalized.template_profile_id,
        priority=normalized.priority,
        active=normalized.active,
        notes=normalized.notes,
        updated_at=normalized.updated_at,
    )
    _, scope = _match_score(score_probe)
    return normalized.model_copy(update={"match_scope": scope})


def _validate_rule_references(rule: TemplateRuleOutput, session: Session) -> TemplateProfile:
    profile = session.get(TemplateProfile, rule.template_profile_id)
    if profile is None:
        raise ValueError(f"Template profile {rule.template_profile_id} was not found")
    if rule.product_id and session.get(Product, rule.product_id) is None:
        raise ValueError(f"Product {rule.product_id} was not found")
    if rule.customer_id and session.get(Customer, rule.customer_id) is None:
        raise ValueError(f"Customer {rule.customer_id} was not found")
    return profile


def _required_text(value: str | None, field_name: str) -> str:
    normalized = _optional_text(value)
    if normalized is None:
        raise ValueError(f"{field_name} is required")
    return normalized


def _optional_text(value: str | None) -> str | None:
    normalized = value.strip() if value is not None else ""
    return normalized or None


def _clean_reference_paths(paths: list[str]) -> list[str]:
    return [normalized for path in paths if (normalized := path.strip())]


def _reference_case_signatures(
    reference_paths: list[str],
    *,
    project_root: Path | None,
    reference_case_roots: str | list[str] | None,
) -> list[ReferenceCasePathSignature]:
    if project_root is None or reference_case_roots is None or not reference_paths:
        return []
    return inspect_reference_case_paths(
        project_root=project_root,
        configured_roots=reference_case_roots,
        relative_paths=reference_paths,
    )


def build_template_reference_case_review_snapshot(
    *,
    session: Session,
    workflow_id: str,
    object_id: str,
    template_profile_id: str | None = None,
    project_root: Path | None = None,
    reference_case_roots: str | list[str] | None = None,
) -> dict[str, Any] | None:
    profile_id = _optional_text(template_profile_id)
    normalized_workflow_id = _required_text(workflow_id, "manual review workflow id")
    normalized_object_id = _required_text(object_id, "manual review object id")
    if profile_id is None and normalized_workflow_id in {
        "template_profile_upsert",
        "product_template_document_execute",
    }:
        profile_id = normalized_object_id
    if profile_id is None and normalized_workflow_id == "template_rule_upsert":
        rule = session.get(ProductTemplateRule, normalized_object_id)
        profile_id = rule.template_profile_id if rule is not None else None
    if profile_id is None:
        return None

    profile = session.get(TemplateProfile, profile_id)
    if profile is None:
        return None

    output = _profile_output(
        profile,
        project_root=project_root,
        reference_case_roots=reference_case_roots,
    )
    return {
        "template_profile_id": output.id,
        "document_kind": output.document_kind,
        "source_family": output.source_family,
        "reference_paths": output.reference_paths,
        "reference_case_signatures": [
            signature.model_dump(mode="json") for signature in output.reference_case_signatures
        ],
        "reference_case_review": output.reference_case_review.model_dump(mode="json"),
    }


def _profile_reference_case_review(
    profile: TemplateProfile | None,
    *,
    project_root: Path | None,
    reference_case_roots: str | list[str] | None,
) -> TemplateReferenceCaseReview:
    if profile is None:
        return _empty_reference_case_review()
    return _reference_case_review(
        _reference_case_signatures(
            profile.reference_paths,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
    )


def _reference_case_review(signatures: list[ReferenceCasePathSignature]) -> TemplateReferenceCaseReview:
    issues: list[TemplateReferenceCaseIssue] = []
    missing_reference_count = 0
    unconfigured_reference_count = 0
    failed_signature_count = 0
    limited_signature_count = 0
    inspected_reference_count = 0

    for signature in signatures:
        if signature.inspection_status in {"inspected", "limited"}:
            inspected_reference_count += 1
        if not signature.exists:
            missing_reference_count += 1
            issues.append(
                TemplateReferenceCaseIssue(
                    relative_path=signature.relative_path,
                    code="missing_reference",
                    severity="error",
                    message=signature.error or "reference path was not found",
                )
            )
            continue
        if not signature.configured:
            unconfigured_reference_count += 1
            issues.append(
                TemplateReferenceCaseIssue(
                    relative_path=signature.relative_path,
                    code="unconfigured_reference",
                    severity="error",
                    message=signature.error or "reference path root is not configured",
                )
            )
            continue
        if signature.inspection_status == "failed":
            failed_signature_count += 1
            issues.append(
                TemplateReferenceCaseIssue(
                    relative_path=signature.relative_path,
                    code="failed_signature",
                    severity="error",
                    message=signature.error or "reference case format inspection failed",
                )
            )
            continue
        if signature.inspection_status == "limited":
            limited_signature_count += 1
            issues.append(
                TemplateReferenceCaseIssue(
                    relative_path=signature.relative_path,
                    code="limited_signature",
                    severity="warning",
                    message="reference case has limited automatic layout inspection; rendered/manual review is required",
                )
            )

    return TemplateReferenceCaseReview(
        status="needs_review" if issues else "ready",
        issue_count=len(issues),
        missing_reference_count=missing_reference_count,
        unconfigured_reference_count=unconfigured_reference_count,
        failed_signature_count=failed_signature_count,
        limited_signature_count=limited_signature_count,
        inspected_reference_count=inspected_reference_count,
        issues=issues,
    )
