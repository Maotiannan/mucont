from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.products.catalog import list_product_catalog
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.products.template_profiles import (
    TemplateProfileRecommendation,
    TemplateProfileRecommendationError,
    recommend_template_profile,
)

ProductReadinessStatus = Literal["ready", "needs_review", "blocked"]


class ProductReadinessRequest(BaseModel):
    product_id: str
    customer_id: str | None = None


class ProductReadinessDocument(BaseModel):
    document_kind: str
    label: str
    downstream_step: str
    status: ProductReadinessStatus
    template_profile_id: str | None = None
    template_profile_name: str | None = None
    rule_id: str | None = None
    match_scope: str | None = None
    reference_case_status: str | None = None
    manual_gate_id: str | None = None
    blockers: list[str] = Field(default_factory=list)
    manual_actions: list[str] = Field(default_factory=list)


class ProductReadinessPreview(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    customer_id: str | None = None
    status: ProductReadinessStatus
    required_document_count: int
    ready_document_count: int
    needs_review_document_count: int
    blocked_document_count: int
    can_start_quote: bool
    can_continue_full_flow: bool
    manual_actions: list[str]
    documents: list[ProductReadinessDocument]


class ProductReadinessBatchRequest(BaseModel):
    customer_id: str | None = None
    query: str | None = None
    include_inactive: bool = False
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class ProductReadinessStatusCounts(BaseModel):
    ready: int = 0
    needs_review: int = 0
    blocked: int = 0


class ProductReadinessProductSummary(BaseModel):
    product_id: str
    item_no: str
    product_type: str
    status: ProductReadinessStatus
    blocked_document_count: int
    needs_review_document_count: int
    can_start_quote: bool
    can_continue_full_flow: bool


class ProductReadinessTypeCount(BaseModel):
    product_type: str
    total: int = 0
    ready: int = 0
    needs_review: int = 0
    blocked: int = 0


class ProductReadinessBatchPreview(BaseModel):
    customer_id: str | None = None
    query: str | None = None
    include_inactive: bool
    limit: int
    offset: int
    total_products: int
    scanned_product_count: int
    status_counts: ProductReadinessStatusCounts
    can_start_quote_count: int
    can_continue_full_flow_count: int
    product_type_counts: list[ProductReadinessTypeCount]
    manual_actions: list[str]
    products: list[ProductReadinessProductSummary]


DOCUMENT_KIND_SPECS: tuple[tuple[str, str, str], ...] = (
    ("pi", "报价与 PI", "产品进入报价与 PI"),
    ("contract_attachment", "合同附页", "采购订单转供应商合同附页"),
    ("mark", "Mark", "出货 Mark"),
    ("invoice", "商业发票", "实际出货生成商业发票"),
    ("packing_details", "Packing Details", "实际出货生成装箱明细"),
)


def preview_product_readiness(
    payload: ProductReadinessRequest,
    *,
    session_factory: sessionmaker[Session],
    project_root,
    reference_case_roots,
) -> ProductReadinessPreview:
    product_id = _required_text(payload.product_id, "product id")
    customer_id = _optional_text(payload.customer_id)
    with session_factory() as session:
        product = session.get(Product, product_id)
        if product is None:
            raise TemplateProfileRecommendationError(f"Product {product_id} was not found")
        item_no = product.item_no
        override = session.scalar(select(ProductOverride).where(ProductOverride.product_id == product.id))
        product_type = _product_type(override)

    documents = [
        _readiness_document(
            product_id=product_id,
            customer_id=customer_id,
            document_kind=document_kind,
            label=label,
            downstream_step=downstream_step,
            session_factory=session_factory,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
        for document_kind, label, downstream_step in DOCUMENT_KIND_SPECS
    ]
    blocked_count = sum(1 for document in documents if document.status == "blocked")
    needs_review_count = sum(1 for document in documents if document.status == "needs_review")
    ready_count = sum(1 for document in documents if document.status == "ready")
    status: ProductReadinessStatus
    if blocked_count:
        status = "blocked"
    elif needs_review_count:
        status = "needs_review"
    else:
        status = "ready"

    pi_document = next(document for document in documents if document.document_kind == "pi")
    return ProductReadinessPreview(
        product_id=product_id,
        item_no=item_no,
        product_type=product_type,
        customer_id=customer_id,
        status=status,
        required_document_count=len(documents),
        ready_document_count=ready_count,
        needs_review_document_count=needs_review_count,
        blocked_document_count=blocked_count,
        can_start_quote=pi_document.status != "blocked",
        can_continue_full_flow=blocked_count == 0,
        manual_actions=_summary_manual_actions(documents),
        documents=documents,
    )


def preview_product_readiness_batch(
    payload: ProductReadinessBatchRequest,
    *,
    session_factory: sessionmaker[Session],
    project_root,
    reference_case_roots,
) -> ProductReadinessBatchPreview:
    customer_id = _optional_text(payload.customer_id)
    query = _optional_text(payload.query)
    catalog_page = list_product_catalog(
        session_factory=session_factory,
        query=query,
        include_inactive=payload.include_inactive,
        limit=payload.limit,
        offset=payload.offset,
    )

    products: list[ProductReadinessProductSummary] = []
    for entry in catalog_page.products:
        preview = preview_product_readiness(
            ProductReadinessRequest(product_id=entry.product_id, customer_id=customer_id),
            session_factory=session_factory,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
        products.append(
            ProductReadinessProductSummary(
                product_id=preview.product_id,
                item_no=preview.item_no,
                product_type=preview.product_type,
                status=preview.status,
                blocked_document_count=preview.blocked_document_count,
                needs_review_document_count=preview.needs_review_document_count,
                can_start_quote=preview.can_start_quote,
                can_continue_full_flow=preview.can_continue_full_flow,
            )
        )

    status_counts = _batch_status_counts(products)
    return ProductReadinessBatchPreview(
        customer_id=customer_id,
        query=query,
        include_inactive=catalog_page.include_inactive,
        limit=catalog_page.limit,
        offset=catalog_page.offset,
        total_products=catalog_page.total,
        scanned_product_count=len(products),
        status_counts=status_counts,
        can_start_quote_count=sum(1 for product in products if product.can_start_quote),
        can_continue_full_flow_count=sum(1 for product in products if product.can_continue_full_flow),
        product_type_counts=_batch_product_type_counts(products),
        manual_actions=_batch_manual_actions(products),
        products=products,
    )


def _readiness_document(
    *,
    product_id: str,
    customer_id: str | None,
    document_kind: str,
    label: str,
    downstream_step: str,
    session_factory: sessionmaker[Session],
    project_root,
    reference_case_roots,
) -> ProductReadinessDocument:
    try:
        recommendation = recommend_template_profile(
            product_id=product_id,
            document_kind=document_kind,
            customer_id=customer_id,
            session_factory=session_factory,
            project_root=project_root,
            reference_case_roots=reference_case_roots,
        )
    except TemplateProfileRecommendationError as exc:
        return ProductReadinessDocument(
            document_kind=document_kind,
            label=label,
            downstream_step=downstream_step,
            status="blocked",
            blockers=[str(exc)],
            manual_actions=[f"先在模板规则里补齐 {label} 的产品类型或产品专用模板。"],
        )

    status = _document_status(recommendation)
    return ProductReadinessDocument(
        document_kind=document_kind,
        label=label,
        downstream_step=downstream_step,
        status=status,
        template_profile_id=recommendation.template_profile.id,
        template_profile_name=recommendation.template_profile.display_name,
        rule_id=recommendation.rule_id,
        match_scope=recommendation.match_scope,
        reference_case_status=recommendation.template_profile.reference_case_review.status,
        manual_gate_id=recommendation.template_profile.manual_gate_id,
        blockers=[],
        manual_actions=_document_manual_actions(recommendation),
    )


def _document_status(recommendation: TemplateProfileRecommendation) -> ProductReadinessStatus:
    if recommendation.template_profile.reference_case_review.status == "needs_review":
        return "needs_review"
    if recommendation.match_scope == "document_default":
        return "needs_review"
    if recommendation.template_profile.manual_gate_id == "packing-details-final-layout":
        return "needs_review"
    return "ready"


def _document_manual_actions(recommendation: TemplateProfileRecommendation) -> list[str]:
    actions = ["客户可见文件生成前仍需人工确认。"]
    if recommendation.match_scope == "document_default":
        actions.append("当前命中通用模板，建议补产品类型、客户或产品专用规则。")
    if recommendation.template_profile.reference_case_review.status == "needs_review":
        actions.append("参考案例缺失、未配置或只能有限读取，需要人工复核版式。")
    if recommendation.template_profile.manual_gate_id == "packing-details-final-layout":
        actions.append("Packing Details 最终文件需要人工打开并确认图片、件毛体和版式。")
    return actions


def _summary_manual_actions(documents: list[ProductReadinessDocument]) -> list[str]:
    actions = ["客户可见文件最终生成前仍需人工确认。"]
    if any(document.status == "blocked" for document in documents):
        actions.append("存在缺模板的下游文件，先补模板规则再继续业务流。")
    if any(document.status == "needs_review" for document in documents):
        actions.append("存在需要复核的模板或参考案例，继续前要留下人工确认记录。")
    return actions


def _batch_status_counts(products: list[ProductReadinessProductSummary]) -> ProductReadinessStatusCounts:
    return ProductReadinessStatusCounts(
        ready=sum(1 for product in products if product.status == "ready"),
        needs_review=sum(1 for product in products if product.status == "needs_review"),
        blocked=sum(1 for product in products if product.status == "blocked"),
    )


def _batch_product_type_counts(products: list[ProductReadinessProductSummary]) -> list[ProductReadinessTypeCount]:
    counts: dict[str, ProductReadinessTypeCount] = {}
    for product in products:
        row = counts.setdefault(product.product_type, ProductReadinessTypeCount(product_type=product.product_type))
        row.total += 1
        if product.status == "ready":
            row.ready += 1
        elif product.status == "needs_review":
            row.needs_review += 1
        else:
            row.blocked += 1
    return sorted(counts.values(), key=lambda row: row.product_type)


def _batch_manual_actions(products: list[ProductReadinessProductSummary]) -> list[str]:
    if not products:
        return ["当前筛选没有可检查的产品。"]
    actions = ["客户可见文件最终生成前仍需人工确认。"]
    if any(product.status == "blocked" for product in products):
        actions.append("存在缺模板产品，先补模板规则或产品专用模板后再进入业务流。")
    if any(product.status == "needs_review" for product in products):
        actions.append("存在需要人工复核的产品，继续前要留下模板选择、版式和客户可见文案确认记录。")
    return actions


def _product_type(override: ProductOverride | None) -> str:
    normalized = override.category.strip() if override and override.category else ""
    return normalized or "unclassified"


def _required_text(value: str | None, field_name: str) -> str:
    normalized = _optional_text(value)
    if normalized is None:
        raise ValueError(f"{field_name} is required")
    return normalized


def _optional_text(value: str | None) -> str | None:
    normalized = value.strip() if value is not None else ""
    return normalized or None
