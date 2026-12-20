from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from mu_contract_api.core.config import get_settings
from mu_contract_api.core.database import Base
from mu_contract_api.modules.accounts import models as account_models  # noqa: F401
from mu_contract_api.modules.collaboration import models as collaboration_models  # noqa: F401
from mu_contract_api.modules.customers import models as customer_models  # noqa: F401
from mu_contract_api.modules.documents import models as document_models  # noqa: F401
from mu_contract_api.modules.file_storage import models as file_storage_models  # noqa: F401
from mu_contract_api.modules.inbound_orders import models as inbound_order_models  # noqa: F401
from mu_contract_api.modules.invoice_sync import models as invoice_sync_models  # noqa: F401
from mu_contract_api.modules.muledger_order_feed import models as muledger_order_feed_models  # noqa: F401
from mu_contract_api.modules.platform import models as platform_models  # noqa: F401
from mu_contract_api.modules.products import models as product_models  # noqa: F401
from mu_contract_api.modules.real_flow import models as real_flow_models  # noqa: F401
from mu_contract_api.modules.sales import models as sales_models  # noqa: F401
from mu_contract_api.modules.shipments import models as shipment_models  # noqa: F401

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
