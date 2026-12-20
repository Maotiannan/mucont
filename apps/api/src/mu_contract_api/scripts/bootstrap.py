"""Create a single empty installation. Never import sample companies or business records."""

from mu_contract_api.core.config import get_settings
from mu_contract_api.core.database import create_session_factory, session_scope
from mu_contract_api.modules.accounts.models import Account, AccountKind, InternalRole
from mu_contract_api.modules.products.template_profiles import seed_default_template_catalog


def main():
    settings = get_settings()
    if settings.staff_enabled:
        raise RuntimeError("本地初始化不适用于外部身份服务")
    if len(settings.auth_token_secret) < 32 or len(settings.auth_operator_password) < 16:
        raise RuntimeError("请配置独立登录密码和会话密钥")
    factory = create_session_factory(settings.database_url)
    with session_scope(factory) as session:
        if session.get(Account, settings.auth_operator_account_id) is None:
            session.add(
                Account(
                    id=settings.auth_operator_account_id,
                    name=settings.auth_operator_account,
                    email="operator@localhost.invalid",
                    account_kind=AccountKind.INTERNAL,
                    internal_role=InternalRole.ROOT_ADMIN,
                    hierarchy_level=1,
                    is_active=True,
                )
            )
    if settings.seed_template_catalog:
        seed_default_template_catalog(session_factory=factory)


if __name__ == "__main__":
    main()
