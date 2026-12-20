from mu_contract_api.core.config import get_settings
from mu_contract_api.core.database import create_session_factory
from mu_contract_api.modules.products.template_profiles import (
    TemplateCatalogSeedResult,
    seed_default_template_catalog,
)


def main() -> None:
    settings = get_settings()
    if not settings.seed_template_catalog:
        print(TemplateCatalogSeedResult().model_dump_json())
        return

    result = seed_default_template_catalog(
        session_factory=create_session_factory(settings.database_url),
    )
    print(result.model_dump_json())


if __name__ == "__main__":
    main()
