"""Global item-number check. A collision discloses only the responsible person's name."""

from sqlalchemy import and_, func, select

from ..accounts.models import Account, BusinessOwnership
from .models import Product


def check_number(session, number, product_id=None):
    if not session.info.get("staff"):
        return
    product = Product.__table__
    owner = BusinessOwnership.__table__
    account = Account.__table__
    connection = session.connection()
    if connection.dialect.name == "postgresql":
        connection.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(number, 0))))
    match = connection.execute(
        select(account.c.name)
        .select_from(
            product.outerjoin(
                owner, and_(owner.c.kind == "products", owner.c.object_id == product.c.id)
            ).outerjoin(account, account.c.id == owner.c.owner_id)
        )
        .where(product.c.item_no == number, product.c.id != product_id)
    ).first()
    if match:
        raise ValueError(f"货号已存在，归属{match.name or '待核实负责人'}，请换个货号")
