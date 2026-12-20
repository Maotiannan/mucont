"""Narrow permissions for existing, recoverable document deletions."""

from fastapi import HTTPException
from sqlalchemy import delete, select

from .customer_workflow import may_handle
from .models import BusinessOwnership
from .ownership import KINDS


def require_management(session, kind, key):
    staff = session.info.get("staff")
    if not staff:
        return
    owner = session.get(BusinessOwnership, (kind, key), with_for_update=True)
    if (
        not may_handle(session, owner)
        or not staff.allows(KINDS[kind], "write")
    ):
        raise HTTPException(403, "无权删除该单据或关联资料")


def checked_children(session, model, predicate):
    rows = list(
        session.scalars(select(model).where(predicate).order_by(model.id).with_for_update())
    )
    if session.info.get("staff"):
        # Check completeness without loading any hidden rows or exposing their identifiers.
        if session.connection().scalar(
            select(
                select(model.__table__.c.id)
                .where(predicate, model.__table__.c.id.not_in([r.id for r in rows]))
                .exists()
            )
        ):
            raise HTTPException(403, "该单据包含无权管理的关联资料")
        for row in rows:
            require_management(session, model.__tablename__, row.id)
    return rows


def delete_children(session, model, predicate):
    if not session.info.get("staff"):
        return (
            session.execute(
                delete(model).where(predicate).execution_options(synchronize_session=False)
            ).rowcount
            or 0
        )
    rows = checked_children(session, model, predicate)
    if model.__tablename__ == "shipment_worklist_rows" and rows:
        from ..shipments.models import ShipmentAllocationRecord

        allocations = ShipmentAllocationRecord.__table__
        if session.scalar(
            select(
                allocations.select()
                .where(allocations.c.worklist_row_id.in_([r.id for r in rows]))
                .exists()
            )
        ):
            raise HTTPException(409, "配货行已有出货占用，请先处理对应出货")
    for row in rows:
        session.delete(row)
    session.flush()
    return len(rows)


def allow_link_removal(session, owner_type, owner_id, roles=None):
    if session.info.get("staff"):
        session.info.setdefault("removable_links", {})[(owner_type, owner_id)] = roles
