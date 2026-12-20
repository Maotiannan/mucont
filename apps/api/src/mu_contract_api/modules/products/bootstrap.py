from contextlib import AbstractContextManager, nullcontext
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, func
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.products.models import Product
from mu_contract_api.modules.products.sync import (
    ProductSyncExecuteRequest,
    ProductSyncExecuteResult,
    execute_product_sync,
)


def bootstrap_product_catalog_if_empty(
    *,
    enabled: bool,
    session_factory: sessionmaker[Session],
    product_xlsx_path: Path,
    photo_map_path: Path,
    now: datetime,
    write_guard: Callable[[], AbstractContextManager[None]] | None = None,
) -> ProductSyncExecuteResult | None:
    if not enabled:
        return None
    if not product_xlsx_path.exists():
        return None
    with session_factory() as session:
        product_count = session.scalar(select(func.count()).select_from(Product)) or 0
    if product_count > 0:
        return None
    guard = write_guard() if write_guard is not None else nullcontext()
    with guard:
        return execute_product_sync(
            ProductSyncExecuteRequest(
                source_name="startup-local-product-bootstrap",
                now=now.isoformat(),
                use_database_source=False,
                import_run_id=f"product-bootstrap-{now.strftime('%Y%m%d%H%M%S')}",
            ),
            session_factory=session_factory,
            product_xlsx_path=product_xlsx_path,
            photo_map_path=photo_map_path,
        )
