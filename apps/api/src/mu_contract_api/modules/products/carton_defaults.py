"""Session-level carton defaults; callers own the transaction and lock order."""
from hashlib import sha256
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.cartons import CartonParameters
from mu_contract_api.modules.products.models import Product, ProductOverride


def product_carton_defaults(session: Session, product_id: str | None, *, lock: bool = False):
    if not product_id:
        return None, None, None
    statement = select(Product).where(Product.id == product_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    product = session.scalar(statement)
    if product is None or not product.is_active:
        return None, None, None
    statement = select(ProductOverride).where(ProductOverride.product_id == product_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    override = session.scalar(statement)
    values = {key: getattr(override, key) if override is not None and getattr(override, key) is not None
              else getattr(product, key) for key in CartonParameters.model_fields}
    parameters = CartonParameters.model_validate(values)
    canonical = {key: str(value.normalize()) for key, value in parameters.model_dump().items()}
    digest = sha256(json.dumps([product_id, canonical], sort_keys=True).encode()).hexdigest()
    return parameters, digest, override


def write_product_carton_defaults(session: Session, product_id: str, parameters: CartonParameters,
                                 override: ProductOverride | None) -> None:
    if override is None:
        override = ProductOverride(id=new_compact_id("product-override"), product_id=product_id)
        session.add(override)
    for key, value in parameters.model_dump().items():
        setattr(override, key, value)
