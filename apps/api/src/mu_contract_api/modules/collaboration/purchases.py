"""Explicit factory identities first, SQL pagination second, safe projection last."""

from datetime import UTC, date, datetime
from hashlib import sha256
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from mu_contract_api.modules.collaboration.auth import Principal, fail
from mu_contract_api.modules.collaboration.schemas import FactoryView, Page, PurchaseLineView
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.orders.models import (
    PurchaseOrderLineRecord as Line,
    PurchaseOrderRecord as Order,
)
from mu_contract_api.modules.orders.purchase_contract_facts import (
    purchase_contract_no_for_purchase_line,
)
from mu_contract_api.modules.orders.service import (
    _attachment_defaults_by_line_id,
    _line_or_order_mark_text,
    _line_product_name,
    _line_chinese_product_name,
    _line_product_requirement_text,
    _purchase_order_business_order_no,
    _snapshot_decimal,
    _money,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.collaboration.procurement_files import latest_attachment_times


def utc_time(value: str) -> str:
    # Legacy factory maintenance used datetime.now().isoformat(). Preserve the
    # missing offset rather than inventing a timezone or hiding the whole list.
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.isoformat()
    return parsed.astimezone(UTC).isoformat()


def factory_view(record: FactoryProfileRecord) -> FactoryView:
    return FactoryView(
        factory_id=record.id,
        short_name=record.short_name,
        full_name=record.full_name,
        status=record.status,
        source_updated_at=utc_time(record.updated_at),
    )


def get_factory(
    session: Session, principal: Principal, factory_id: str, *, scope: str, active: bool = False
) -> FactoryProfileRecord:
    principal.require(scope, factory_id)
    record = session.get(FactoryProfileRecord, factory_id)
    if record is None or record.status == "deleted":
        fail(404, "not_found", "工厂不存在")
    if active and record.status != "active":
        fail(403, "forbidden", "工厂已停用")
    return record


def list_factories(
    session: Session, principal: Principal, after: str | None, limit: int
) -> Page[FactoryView]:
    principal.require("factories:read")
    statement = select(FactoryProfileRecord).where(FactoryProfileRecord.status != "deleted")
    if 'factories:all' not in principal.scopes:
        statement = statement.where(FactoryProfileRecord.id.in_(principal.factory_ids))
    if after:
        statement = statement.where(FactoryProfileRecord.id > after)
    records = session.scalars(statement.order_by(FactoryProfileRecord.id).limit(limit + 1)).all()
    return Page(
        items=[factory_view(row) for row in records[:limit]],
        has_more=len(records) > limit,
        next_cursor=records[limit - 1].id if len(records) > limit else None,
    )


def _query(factory_id: str):
    return (
        select(Line, Order, BusinessPiRecord, ProductOverride, Product)
        .join(Order, Order.id == Line.purchase_order_id)
        .outerjoin(BusinessPiRecord, BusinessPiRecord.id == Order.source_pi_id)
        .outerjoin(ProductOverride, ProductOverride.product_id == Line.product_id)
        .outerjoin(Product, Product.id == Line.product_id)
        .options(
            load_only(ProductOverride.product_id, ProductOverride.category,
                      ProductOverride.chinese_name, ProductOverride.display_name, raiseload=True),
            load_only(Product.chinese_name, raiseload=True),
        )
        .where(Line.factory_profile_id == factory_id)
    )


def _view(
    line: Line,
    order: Order,
    pi: BusinessPiRecord | None,
    product_override: ProductOverride | None,
    product: Product | None,
    attachment_default=None,
    *,
    factory_name="",
    generated_at=None,
) -> PurchaseLineView:
    price = (
        _snapshot_decimal(
            line.snapshot or {},
            "purchaseUnitPrice",
            "purchase_unit_price",
            "default_purchase_unit_price",
            "purchasePrice",
            "purchase_price",
        )
        or line.unit_price
    )
    delivery_date = None
    if order.delivery_date:
        try:
            delivery_date = date.fromisoformat(order.delivery_date).isoformat()
        except ValueError:
            pass  # Unknown is null, never manufacture a valid date from a legacy label.
    view = PurchaseLineView(
        purchase_order_line_id=line.id,
        purchase_order_id=order.id,
        factory_id=line.factory_profile_id,
        factory_short_name=factory_name,
        product_category=(product_override.category or "").strip() or None if product_override else None,
        latest_attachment_generated_at=generated_at,
        product_id=line.product_id,
        order_no=_purchase_order_business_order_no(order),
        purchase_contract_no=purchase_contract_no_for_purchase_line(line, order, pi) or None,
        item_no=line.item_no,
        product_name=_line_product_name(line) or line.product_name,
        chinese_product_name=_line_chinese_product_name(line, product_override, product).strip() or None,
        mark=(_line_or_order_mark_text(line, order) or "").upper() or None,
        quantity=format(line.quantity.normalize(), "f"),
        unit=line.unit,
        purchase_unit_price=format(price.normalize(), "f"),
        purchase_amount=str(_money(line.quantity * price)),
        currency=line.currency,
        delivery_date=delivery_date,
        product_requirement=_line_product_requirement_text(line, attachment_default) or None,
        source_version="",
        row_version=line.row_version,
    )
    # Contract numbers/requirements can be resolved from independently versioned
    # sources. A row_version alone does not identify the complete projection.
    view.source_version = sha256(
        json.dumps(
            view.model_dump(exclude={"source_version"}),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return view


def list_purchase_lines(
    session: Session, principal: Principal, factory_id: str, after: str | None, limit: int
) -> Page[PurchaseLineView]:
    profile = get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    statement = _query(factory_id)
    if after:
        statement = statement.where(Line.id > after)
    records = session.execute(statement.order_by(Line.id).limit(limit + 1)).all()
    selected = records[:limit]
    defaults = _attachment_defaults_by_line_id(
        session,
        lines=[row[0] for row in selected],
        orders_by_id={row[1].id: row[1] for row in selected},
    )
    times = latest_attachment_times(session, [row[0].id for row in selected], factory_id)
    return Page(
        items=[
            _view(
                *row,
                defaults.get(row[0].id),
                factory_name=profile.short_name,
                generated_at=times.get(row[0].id),
            )
            for row in selected
        ],
        has_more=len(records) > limit,
        next_cursor=records[limit - 1][0].id if len(records) > limit else None,
    )


def get_purchase_line(
    session: Session, principal: Principal, factory_id: str, line_id: str
) -> PurchaseLineView:
    profile = get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    row = session.execute(_query(factory_id).where(Line.id == line_id)).first()
    if row is None:
        fail(404, "not_found", "采购明细不存在")
    defaults = _attachment_defaults_by_line_id(
        session, lines=[row[0]], orders_by_id={row[1].id: row[1]}
    )
    times = latest_attachment_times(session, [row[0].id], factory_id)
    return _view(
        *row,
        defaults.get(row[0].id),
        factory_name=profile.short_name,
        generated_at=times.get(row[0].id),
    )
