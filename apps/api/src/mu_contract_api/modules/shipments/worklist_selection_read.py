"""Database reads scoped to the groups requested by the selection dialog."""
from sqlalchemy import JSON, cast, func, literal, or_, select, type_coerce
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.orm import with_expression

from .models import ShipmentWorklistRowRecord as Row
from .worklist_product_facts import CHINESE_NAME_KEYS


# Python str.strip() includes tabs, line separators and non-breaking spaces.
_STRIP_CHARS = "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680" + "".join(
    chr(i) for i in range(0x2000, 0x200b)
) + "\u2028\u2029\u202f\u205f\u3000"
_CARTON_KEYS = ("outer_capacity", "outer_gross_weight", "outer_net_weight", "outer_volume")
_CONTRACT_KEYS = ("purchase_contract_no", "purchaseContractNo")


def selection_rows(session, group_ids, *, search):
    dialect = session.get_bind().dialect.name
    trim = func.btrim if dialect == "postgresql" else func.trim
    order = trim(func.coalesce(Row.order_no, ""), _STRIP_CHARS)
    purchase = trim(func.coalesce(Row.purchase_order_id, ""), _STRIP_CHARS)
    orders, purchases, fallback_rows = set(), set(), set()
    for value in group_ids:
        if value.startswith("order:"):
            orders.add(value[6:])
        elif value.startswith("po:"):
            purchases.add(value[3:])
        else:
            # A legacy group ID is a purchase ID, even if it starts with "row:".
            purchases.add(value)
            if value.startswith("row:"):
                fallback_rows.add(value[4:])
    predicates = []
    if orders:
        predicates.append(order.in_(orders))
    if purchases:
        predicates.append(purchase.in_(purchases))
    if fallback_rows:
        predicates.append((order == "") & (purchase == "") & Row.id.in_(fallback_rows))
    statement = select(Row).options(
        selection_snapshot(dialect, Row.snapshot, row=True, search=search)
    ).where(or_(*predicates)).order_by(Row.created_at.desc(), Row.id.desc())
    return session.scalars(statement).all()


def selection_snapshot(dialect, column, *, row, search):
    """Project only the carton inputs and, for search, the text the operator sees."""
    pg = dialect == "postgresql"
    obj = func.json_build_object if pg else func.json_object
    array = func.json_build_array if pg else func.json_array

    def fields(source, keys):
        return [value for key in keys for value in (key, source.op("->")(key))]

    if not row:
        keys = (*_CARTON_KEYS, *_CONTRACT_KEYS, *CHINESE_NAME_KEYS) if search else _CARTON_KEYS
        document = obj(*fields(column, keys))
    else:
        pairs = ["calculation_factors", obj(*fields(column.op("->")("calculation_factors"), _CARTON_KEYS))]
        if search:
            # Historical rows can have non-object entries before the first line object.
            if pg:
                first = func.jsonb_path_query_first(
                    cast(column, JSONB), cast('strict $.lines[*] ? (@.type() == "object")', JSONPATH),
                    cast(literal("{}"), JSONB), True,
                )
            else:
                lines = func.json_each(column, "$.lines").table_valued("key", "value", "type")
                first = select(lines.c.value).where(
                    func.json_type(column, "$.lines") == "array", lines.c.type == "object"
                ).order_by(lines.c.key).limit(1).correlate(Row).scalar_subquery()
            pairs.extend(fields(column, ("item_no", *_CONTRACT_KEYS, *CHINESE_NAME_KEYS)))
            pairs.extend((
                "purchase_order_line_snapshot", obj(*fields(column.op("->")("purchase_order_line_snapshot"), CHINESE_NAME_KEYS)),
                "lines", array(obj(*fields(first, CHINESE_NAME_KEYS))),
            ))
        document = obj(*pairs)
    return with_expression(column, type_coerce(document, JSON))
