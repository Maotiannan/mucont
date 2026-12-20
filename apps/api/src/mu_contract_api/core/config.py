from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mu_contract_api.core.version import read_version


LEDGER_RELAY = "https://ledger-link:8443"
LEDGER_DELIVERY = LEDGER_RELAY + "/api/integrations/mucont/v1/invoice-generations"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MU_CONTRACT_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    env: str = "development"
    staff_enabled: bool = False
    staff_base_url: str = ""
    staff_public_url: str = ""
    ledger_ca_file: str = ""
    staff_service_token: str = Field(default="", repr=False, validation_alias="MUCONT_STAFF_SERVICE_TOKEN")
    handover_service_token: str = Field(default="", repr=False, validation_alias="MUCONT_HANDOVER_SERVICE_TOKEN")
    collaboration_enabled: bool = False
    collaboration_credit_base_url: str = ""
    collaboration_credit_token: str = Field(default="", repr=False)
    collaboration_credit_write_token: str = Field(default="", repr=False)
    collaboration_credit_api_version: Literal["v1", "v2"] = "v1"
    collaboration_credit_required: bool = False
    collaboration_packing_base_url: str = ""
    collaboration_packing_token: str = Field(default="", repr=False)
    version: str = read_version()
    public_base_url: str = "http://localhost:3000"
    cors_allowed_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000,http://localhost:3019,http://127.0.0.1:3019",
        validation_alias=AliasChoices("MU_CONTRACT_CORS_ALLOWED_ORIGINS", "CORS_ALLOWED_ORIGINS"),
    )
    database_url: str = Field(
        default="sqlite+pysqlite:///./mucont.db",
        validation_alias=AliasChoices("MU_CONTRACT_DATABASE_URL", "DATABASE_URL"),
    )
    storage_root: Path = Field(
        default=Path("storage"),
        validation_alias=AliasChoices("MU_CONTRACT_STORAGE_ROOT", "STORAGE_ROOT"),
    )
    storage_guard_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_GUARD_ENABLED",
            "STORAGE_GUARD_ENABLED",
        ),
    )
    storage_marker_path: Path = Field(
        default=Path("storage/.mucontract-storage-root.json"),
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_MARKER_PATH",
            "STORAGE_MARKER_PATH",
        ),
    )
    storage_operations_root: Path = Field(
        default=Path("storage-operations"),
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_OPERATIONS_ROOT",
            "STORAGE_OPERATIONS_ROOT",
        ),
    )
    storage_expected_project: str = Field(
        default="mu-contract",
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_EXPECTED_PROJECT",
            "STORAGE_EXPECTED_PROJECT",
        ),
    )
    storage_expected_installation_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_EXPECTED_INSTALLATION_ID",
            "STORAGE_EXPECTED_INSTALLATION_ID",
        ),
    )
    storage_probe_interval_seconds: float = Field(
        default=15.0,
        gt=0,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_PROBE_INTERVAL_SECONDS",
            "STORAGE_PROBE_INTERVAL_SECONDS",
        ),
    )
    storage_probe_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_PROBE_TIMEOUT_SECONDS",
            "STORAGE_PROBE_TIMEOUT_SECONDS",
        ),
    )
    storage_recovery_successes: int = Field(
        default=2,
        ge=2,
        le=10,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_RECOVERY_SUCCESSES",
            "STORAGE_RECOVERY_SUCCESSES",
        ),
    )
    storage_scheduled_failure_threshold: int = Field(
        default=2,
        ge=2,
        le=10,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_SCHEDULED_FAILURE_THRESHOLD",
            "STORAGE_SCHEDULED_FAILURE_THRESHOLD",
        ),
    )
    storage_min_free_bytes: int = Field(
        default=5 * 1024 * 1024 * 1024,
        ge=0,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_MIN_FREE_BYTES",
            "STORAGE_MIN_FREE_BYTES",
        ),
    )
    storage_backup_stale_hours: int = Field(
        default=36,
        ge=1,
        validation_alias=AliasChoices(
            "MU_CONTRACT_STORAGE_BACKUP_STALE_HOURS",
            "STORAGE_BACKUP_STALE_HOURS",
        ),
    )
    file_storage_mode: Literal["legacy_nas", "shadow", "dual"] = "legacy_nas"
    file_replica_migration_complete: bool = False
    file_replica_migration_manifest_sha256: str = ""
    r2_endpoint_url: str = ""
    r2_bucket: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_key_prefix: str = "objects"
    r2_presign_seconds: int = Field(default=600, ge=60, le=3600)
    r2_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    r2_read_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    upload_session_seconds: int = Field(default=86400, ge=300, le=604800)
    multipart_threshold_bytes: int = Field(default=16777216, ge=5242880)
    multipart_part_bytes: int = Field(default=8388608, ge=5242880, le=5368709120)
    file_status_cache_seconds: float = Field(default=30, gt=0, le=300)
    file_status_retry_seconds: float = Field(default=1, gt=0, le=30)
    file_status_lock_timeout_seconds: float = Field(default=0.25, gt=0, le=1)
    file_status_pool_timeout_seconds: float = Field(default=0.25, gt=0, le=1)
    file_status_connect_timeout_seconds: int = Field(default=1, ge=1, le=2)
    file_status_sql_timeout_ms: int = Field(default=750, ge=100, le=1000)
    file_worker_observation_seconds: int = Field(default=60, ge=30, le=300)
    file_worker_concurrency: int = Field(default=3, ge=1, le=32)
    file_job_lease_seconds: int = Field(default=60, ge=30, le=3600)
    file_job_renew_seconds: int = Field(default=15, ge=5, le=300)
    file_recovery_days: int = Field(default=30, ge=1, le=365)
    project_root: Path = Field(
        default=Path("."),
        validation_alias=AliasChoices("MU_CONTRACT_PROJECT_ROOT", "PROJECT_ROOT"),
    )
    reference_case_roots: str = Field(
        default="PI,INV,Contract attach,PRODUCTS,mark",
        validation_alias=AliasChoices("MU_CONTRACT_REFERENCE_CASE_ROOTS", "REFERENCE_CASE_ROOTS"),
    )
    seed_template_catalog: bool = Field(
        default=True,
        validation_alias=AliasChoices("MU_CONTRACT_SEED_TEMPLATE_CATALOG", "SEED_TEMPLATE_CATALOG"),
    )
    seed_demo_accounts: bool = Field(
        default=False,
        validation_alias=AliasChoices("MU_CONTRACT_SEED_DEMO_ACCOUNTS", "SEED_DEMO_ACCOUNTS"),
    )
    seed_demo_customers: bool = Field(
        default=False,
        validation_alias=AliasChoices("MU_CONTRACT_SEED_DEMO_CUSTOMERS", "SEED_DEMO_CUSTOMERS"),
    )
    seed_demo_products: bool = Field(
        default=False,
        validation_alias=AliasChoices("MU_CONTRACT_SEED_DEMO_PRODUCTS", "SEED_DEMO_PRODUCTS"),
    )
    product_sync_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_ENABLED", "PRODUCT_SYNC_ENABLED"),
    )
    product_sync_bootstrap_on_empty: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "MU_CONTRACT_PRODUCT_SYNC_BOOTSTRAP_ON_EMPTY",
            "PRODUCT_SYNC_BOOTSTRAP_ON_EMPTY",
        ),
    )
    product_sync_daily_time: str = Field(
        default="02:30",
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_DAILY_TIME", "PRODUCT_SYNC_DAILY_TIME"),
    )
    product_sync_timezone: str = Field(
        default="Asia/Shanghai",
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_TIMEZONE", "PRODUCT_SYNC_TIMEZONE"),
    )
    product_sync_poll_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_POLL_SECONDS", "PRODUCT_SYNC_POLL_SECONDS"),
    )
    product_sync_source_database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "MU_CONTRACT_PRODUCT_SYNC_SOURCE_DATABASE_URL",
            "PRODUCT_SYNC_SOURCE_DATABASE_URL",
        ),
    )
    product_sync_user_id: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_USER_ID", "PRODUCT_SYNC_USER_ID"),
    )
    product_sync_product_xlsx_path: Path = Field(
        default=Path("PRODUCTS/客户产品.xlsx"),
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_PRODUCT_XLSX_PATH", "PRODUCT_SYNC_PRODUCT_XLSX_PATH"),
    )
    product_sync_photo_dir_path: Path = Field(
        default=Path("PRODUCTS/MU-KaiYue_Photos"),
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_PHOTO_DIR_PATH", "PRODUCT_SYNC_PHOTO_DIR_PATH"),
    )
    product_sync_photo_map_path: Path = Field(
        default=Path("PRODUCTS/MU-KaiYue_Photos/photo_map.csv"),
        validation_alias=AliasChoices("MU_CONTRACT_PRODUCT_SYNC_PHOTO_MAP_PATH", "PRODUCT_SYNC_PHOTO_MAP_PATH"),
    )
    exchange_rate_provider_url: str = Field(
        default="https://www.bankofchina.com/sourcedb/whpj/",
        validation_alias=AliasChoices("MU_CONTRACT_EXCHANGE_RATE_PROVIDER_URL", "EXCHANGE_RATE_PROVIDER_URL"),
    )
    exchange_rate_timeout_seconds: float = Field(
        default=5.0,
        validation_alias=AliasChoices("MU_CONTRACT_EXCHANGE_RATE_TIMEOUT_SECONDS", "EXCHANGE_RATE_TIMEOUT_SECONDS"),
    )
    business_default_customer_address: str = Field(
        default="",
        validation_alias=AliasChoices(
            "MU_CONTRACT_BUSINESS_DEFAULT_CUSTOMER_ADDRESS",
            "BUSINESS_DEFAULT_CUSTOMER_ADDRESS",
        ),
    )
    inbound_order_max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=1024 * 1024 * 1024)
    inbound_order_max_import_rows: int = Field(default=500, ge=1, le=100_000)
    inbound_order_max_supplied_rows: int = Field(default=500, ge=1, le=100_000)
    inbound_order_max_documents: int = Field(default=100, ge=1, le=10_000)
    inbound_order_max_output_bytes: int = Field(default=64 * 1024 * 1024, ge=1024, le=2 * 1024 * 1024 * 1024)
    inbound_order_spool_memory_bytes: int = Field(default=8 * 1024 * 1024, ge=1, le=1024 * 1024 * 1024)
    inbound_order_generation_concurrency: int = Field(default=2, ge=1, le=32)
    inbound_order_source_lock_retry_attempts: int = Field(default=40, ge=1, le=200)
    inbound_order_source_lock_retry_seconds: float = Field(default=0.05, ge=0, le=1)
    auth_operator_account: str = Field(
        default="admin",
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_OPERATOR_ACCOUNT", "AUTH_OPERATOR_ACCOUNT"),
    )
    auth_operator_account_id: str = Field(
        default="ops-1",
        validation_alias=AliasChoices(
            "MU_CONTRACT_AUTH_OPERATOR_ACCOUNT_ID",
            "AUTH_OPERATOR_ACCOUNT_ID",
        ),
    )
    auth_operator_password: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_OPERATOR_PASSWORD", "AUTH_OPERATOR_PASSWORD"),
    )
    auth_token_secret: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_TOKEN_SECRET", "AUTH_TOKEN_SECRET"),
    )
    auth_token_ttl_seconds: int = Field(
        default=60 * 60 * 24 * 30,
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_TOKEN_TTL_SECONDS", "AUTH_TOKEN_TTL_SECONDS"),
    )
    auth_cookie_path: str = "/"
    auth_cookie_name: str = Field(
        default="mucont_local_session",
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_COOKIE_NAME", "AUTH_COOKIE_NAME"),
    )
    auth_cookie_secure: bool | None = Field(
        default=None,
        validation_alias=AliasChoices("MU_CONTRACT_AUTH_COOKIE_SECURE", "AUTH_COOKIE_SECURE"),
    )

    @model_validator(mode="after")
    def validate_staff_configuration(self) -> "Settings":
        endpoints = (self.staff_base_url.rstrip("/"), self.collaboration_credit_base_url.rstrip("/"))
        relay = LEDGER_RELAY
        delivery = self.muledger_invoice_delivery_url
        if self.ledger_ca_file or relay in endpoints or delivery == LEDGER_DELIVERY:
            if (not self.ledger_ca_file or endpoints != (relay, relay)
                    or not self.staff_enabled or self.collaboration_credit_api_version != "v2"):
                raise ValueError("内网 Ledger 须同时设置员工、信保 v2 和专用 CA")
            # Legacy defaults belong only to standalone tooling. Check the effective
            # value after AliasChoices has resolved both environment spellings.
            legacy = {
                "muledger_base_url": "",
                "muledger_host_header": "",
                "muledger_forwarded_proto": "",
                "muledger_tls_verify": True,
            }
            for field, expected in legacy.items():
                if field in self.model_fields_set and getattr(self, field) != expected:
                    raise ValueError("专网禁止旧客户地址、代理路由头或跳过 TLS 校验")
                setattr(self, field, expected)
            enabled = self.muledger_invoice_delivery_enabled or self.muledger_prepayment_enabled
            if (delivery or enabled) and delivery != LEDGER_DELIVERY:
                raise ValueError("专网发票与预付款必须使用指定中继")
            if enabled:
                token = self.muledger_invoice_delivery_token
                if not token.strip() or token in (self.staff_service_token, self.handover_service_token,
                                                  self.collaboration_credit_token, self.collaboration_credit_write_token):
                    raise ValueError("专网发票须使用独立服务凭据")
        if not self.staff_enabled:
            return self
        from urllib.parse import urlsplit

        tokens = (self.staff_service_token, self.handover_service_token)
        if tokens[0] == tokens[1] or any(
            len(token) < 32 or not token.isascii() or any(c.isspace() for c in token)
            for token in tokens
        ):
            raise ValueError("员工与交接服务需要不同的有效凭据")
        for url in (self.staff_base_url, self.staff_public_url or self.staff_base_url):
            parsed = urlsplit(url.rstrip("/"))
            local_test = self.env == "test" and parsed.hostname in {"127.0.0.1", "localhost"}
            if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                    or parsed.port == 0 or parsed.path or parsed.query or parsed.fragment
                    or any(c.isspace() for c in url)
                    or not (parsed.scheme == "https" or (local_test and parsed.scheme == "http"))):
                raise ValueError("员工服务必须使用有效 HTTPS 站点地址")
        return self

    @property
    def effective_auth_cookie_secure(self) -> bool:
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.env == "production" or self.public_base_url.startswith("https://")

    @property
    def r2_enabled(self) -> bool:
        return self.file_storage_mode != "legacy_nas"

    @property
    def direct_r2_upload_enabled(self) -> bool:
        return self.file_storage_mode == "dual" and self.file_replica_migration_complete

    @model_validator(mode="after")
    def validate_file_storage_settings(self) -> "Settings":
        if self.r2_enabled:
            required = {
                "R2 endpoint": self.r2_endpoint_url,
                "R2 bucket": self.r2_bucket,
                "R2 access key": self.r2_access_key_id,
                "R2 secret key": self.r2_secret_access_key,
            }
            missing = [label for label, value in required.items() if not value.strip()]
            if missing:
                raise ValueError(f"R2 configuration is incomplete: {', '.join(missing)}")
        if not self.r2_key_prefix.strip().strip("/"):
            raise ValueError("R2 key prefix must not be blank")
        if self.file_job_renew_seconds >= self.file_job_lease_seconds:
            raise ValueError("file job renew interval must be shorter than the lease")
        manifest_sha256 = self.file_replica_migration_manifest_sha256.strip().lower()
        if self.file_replica_migration_complete and (
            len(manifest_sha256) != 64
            or any(character not in "0123456789abcdef" for character in manifest_sha256)
        ):
            raise ValueError(
                "completed file replica migration requires the accepted manifest SHA-256"
            )
        return self

    pi_brand_logo_path: Path = Field(
        default=Path("assets/pi/logo.png"),
        validation_alias=AliasChoices("MU_CONTRACT_PI_BRAND_LOGO_PATH", "PI_BRAND_LOGO_PATH"),
    )
    pi_seller_signature_path: Path = Field(
        default=Path("assets/pi/卖方签字图.png"),
        validation_alias=AliasChoices("MU_CONTRACT_PI_SELLER_SIGNATURE_PATH", "PI_SELLER_SIGNATURE_PATH"),
    )
    pi_seller_signature_reference: str = Field(
        default="卖方签字图",
        validation_alias=AliasChoices(
            "MU_CONTRACT_PI_SELLER_SIGNATURE_REFERENCE",
            "PI_SELLER_SIGNATURE_REFERENCE",
        ),
    )
    pi_image_png_compression_level: int = Field(
        default=3,
        ge=0,
        le=9,
        validation_alias=AliasChoices(
            "MU_CONTRACT_PI_IMAGE_PNG_COMPRESSION_LEVEL",
            "PI_IMAGE_PNG_COMPRESSION_LEVEL",
        ),
    )
    muledger_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_BASE_URL", "MULEDGER_BASE_URL"),
    )
    muledger_tls_verify: bool = Field(
        default=True,
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_TLS_VERIFY", "MULEDGER_TLS_VERIFY"),
    )
    muledger_host_header: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_HOST_HEADER", "MULEDGER_HOST_HEADER"),
    )
    muledger_forwarded_proto: str = Field(
        default="https",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_FORWARDED_PROTO", "MULEDGER_FORWARDED_PROTO"),
    )
    muledger_sync_token: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_SYNC_TOKEN", "MULEDGER_SYNC_TOKEN"),
    )
    muledger_customer_marks_cache_seconds: float = Field(default=30, ge=0, le=300)
    muledger_customers_read_token: str = Field(
        default="",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_CUSTOMERS_READ_TOKEN",
                                     "MULEDGER_CUSTOMERS_READ_TOKEN", "MUCONT_CUSTOMERS_READ_TOKEN"),
    )
    muledger_order_sync_token: str = Field(
        default="",
        validation_alias=AliasChoices("MULEDGER_ORDER_SYNC_TOKEN"),
    )
    muledger_invoice_read_token: str = Field(default="", validation_alias="MU_CONTRACT_MULEDGER_INVOICE_READ_TOKEN")
    muledger_invoice_delivery_enabled: bool = Field(default=False, validation_alias="MU_CONTRACT_MULEDGER_INVOICE_DELIVERY_ENABLED")
    muledger_prepayment_enabled: bool = False
    muledger_invoice_delivery_url: str = Field(default="", validation_alias="MU_CONTRACT_MULEDGER_INVOICE_DELIVERY_URL")
    muledger_invoice_delivery_token: str = Field(default="", validation_alias="MU_CONTRACT_MULEDGER_INVOICE_DELIVERY_TOKEN")
    muledger_order_lookup_path: str = Field(
        default="/api/sync/customers/by-orders",
        validation_alias=AliasChoices("MU_CONTRACT_MULEDGER_ORDER_LOOKUP_PATH", "MULEDGER_ORDER_LOOKUP_PATH"),
    )
    muledger_order_batch_lookup_path: str = Field(
        default="/api/sync/customers/by-orders",
        validation_alias=AliasChoices(
            "MU_CONTRACT_MULEDGER_ORDER_BATCH_LOOKUP_PATH",
            "MULEDGER_ORDER_BATCH_LOOKUP_PATH",
        ),
    )
    muledger_order_consignee_write_path: str = Field(
        default="/api/customers/order-consignee/write",
        validation_alias=AliasChoices(
            "MU_CONTRACT_MULEDGER_ORDER_CONSIGNEE_WRITE_PATH",
            "MULEDGER_ORDER_CONSIGNEE_WRITE_PATH",
        ),
    )
    mark_template_pdf_path: Path = Field(
        default=Path(__file__).resolve().parents[1] / "modules/marks/assets/MU.pdf",
        validation_alias=AliasChoices("MU_CONTRACT_MARK_TEMPLATE_PDF_PATH", "MARK_TEMPLATE_PDF_PATH"),
    )
    mark_font_path: Path = Field(
        default=Path(__file__).resolve().parents[1] / "modules/inbound_orders/assets/NotoSansSC-Regular.ttf",
        validation_alias=AliasChoices("MU_CONTRACT_MARK_FONT_PATH", "MARK_FONT_PATH"),
    )
    mark_generation_scale: int = Field(
        default=4,
        ge=1,
        le=8,
        validation_alias=AliasChoices("MU_CONTRACT_MARK_GENERATION_SCALE", "MARK_GENERATION_SCALE"),
    )
    mark_max_font_size_ratio: float = Field(
        default=2 / 3,
        ge=0.1,
        le=1.0,
        validation_alias=AliasChoices("MU_CONTRACT_MARK_MAX_FONT_SIZE_RATIO", "MARK_MAX_FONT_SIZE_RATIO"),
    )


def get_settings() -> Settings:
    return Settings()
