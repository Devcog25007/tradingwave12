"""Runtime configuration (12-factor: everything from environment variables)."""

from __future__ import annotations

import logging
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("tw_api")

_DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"
# 32 bytes, base64. Dev/test only; production must set DATA_ENCRYPTION_KEY (KMS-managed).
_DEV_DATA_KEY = "ZGV2LW9ubHktZGF0YS1rZXktMzItYnl0ZXMtbG9uZyE="
# Format-valid placeholder (Karnataka); production must set the registered GSTIN.
_DEV_SUPPLIER_GSTIN = "29AAJCT4821K1ZW"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: str = Field("development", alias="TW_ENV")
    api_prefix: str = "/api/v1"
    database_url: str = Field("sqlite:///./tradingwave-dev.db", alias="DATABASE_URL")
    auto_create_schema: bool = Field(True, alias="AUTO_CREATE_SCHEMA")  # dev convenience; prod runs Alembic
    jwt_secret: str = Field(_DEV_JWT_SECRET, alias="JWT_SECRET")
    jwt_ttl_minutes: int = Field(60, alias="JWT_TTL_MINUTES")
    mfa_token_ttl_minutes: int = Field(5, alias="MFA_TOKEN_TTL_MINUTES")
    data_encryption_key: str = Field(_DEV_DATA_KEY, alias="DATA_ENCRYPTION_KEY")
    cors_origins: str = Field("http://localhost:3000,http://127.0.0.1:3000", alias="CORS_ORIGINS")
    redis_url: str | None = Field(None, alias="REDIS_URL")
    rate_limit_enabled: bool = Field(True, alias="RATE_LIMIT_ENABLED")
    rate_limit_default: int = Field(600, alias="RATE_LIMIT_PER_MINUTE")
    rate_limit_auth: int = Field(20, alias="RATE_LIMIT_AUTH_PER_MINUTE")
    max_backtest_bars: int = Field(250_000, alias="MAX_BACKTEST_BARS")
    max_api_bars: int = Field(20_000, alias="MAX_API_BARS")
    paper_lookback_days: int = Field(5, alias="PAPER_LOOKBACK_TRADING_DAYS")
    # --- broker gateway (Phase 6) -------------------------------------------------
    # Live order egress stays OFF: no API route places orders, and adapters refuse egress
    # unless this flag is true AND each call carries an explicit confirmation.
    live_trading_enabled: bool = Field(False, alias="LIVE_TRADING_ENABLED")
    # Envelope keys for broker credentials: "kid:base64key[,kid2:base64key]" (first = current).
    # Unset -> derived from DATA_ENCRYPTION_KEY under key id "data-1". KMS: see core/vault.py.
    broker_encryption_keys: str | None = Field(None, alias="BROKER_ENCRYPTION_KEYS")
    # Identity headers SmartAPI requires; production must set these to the registered static egress IP.
    broker_client_public_ip: str = Field("127.0.0.1", alias="BROKER_CLIENT_PUBLIC_IP")
    broker_client_local_ip: str = Field("127.0.0.1", alias="BROKER_CLIENT_LOCAL_IP")
    broker_mac_address: str = Field("02:00:00:00:00:01", alias="BROKER_MAC_ADDRESS")
    broker_http_timeout: float = Field(10.0, alias="BROKER_HTTP_TIMEOUT_SECONDS")
    # --- billing (Phase 10) ------------------------------------------------------
    # "auto" uses Razorpay when RAZORPAY_KEY_ID + RAZORPAY_KEY_SECRET are set, else the offline mock provider.
    billing_provider: str = Field("auto", alias="BILLING_PROVIDER")
    razorpay_key_id: str | None = Field(None, alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: str | None = Field(None, alias="RAZORPAY_KEY_SECRET")
    razorpay_webhook_secret: str | None = Field(None, alias="RAZORPAY_WEBHOOK_SECRET")
    razorpay_base_url: str = Field("https://api.razorpay.com", alias="RAZORPAY_BASE_URL")
    billing_http_timeout: float = Field(15.0, alias="BILLING_HTTP_TIMEOUT_SECONDS")
    supplier_legal_name: str = Field("TradingWave Technologies Private Limited", alias="BILLING_SUPPLIER_NAME")
    supplier_gstin: str = Field(_DEV_SUPPLIER_GSTIN, alias="BILLING_SUPPLIER_GSTIN")
    supplier_address: str = Field("4th Floor, Prestige Atlanta, 80 Feet Road, Koramangala 1A Block, Bengaluru 560034",
                                  alias="BILLING_SUPPLIER_ADDRESS")
    invoice_prefix: str = Field("TW", alias="BILLING_INVOICE_PREFIX")
    billing_grace_days: int = Field(3, alias="BILLING_GRACE_DAYS")
    trial_days: int = Field(14, alias="BILLING_TRIAL_DAYS")
    refund_dual_control_inr: int = Field(10_000, alias="BILLING_REFUND_DUAL_CONTROL_INR")
    # --- admin (Phase 11) ----------------------------------------------------------
    admin_require_mfa: bool = Field(True, alias="ADMIN_REQUIRE_MFA")

    @property
    def is_production(self) -> bool:
        return self.env.lower() in ("production", "prod", "staging")

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def check(self) -> None:
        insecure = self.jwt_secret == _DEV_JWT_SECRET or self.data_encryption_key == _DEV_DATA_KEY
        if self.is_production:
            if insecure:
                raise RuntimeError("JWT_SECRET and DATA_ENCRYPTION_KEY must be set in production")
            if self.database_url.startswith("sqlite"):
                raise RuntimeError("SQLite is for development/tests only")
            if len(self.jwt_secret) < 32:
                raise RuntimeError("JWT_SECRET must be at least 32 characters")
            if self.live_trading_enabled:
                raise RuntimeError("LIVE_TRADING_ENABLED cannot be set before the regulatory gate (Phase 7)")
            if self.supplier_gstin == _DEV_SUPPLIER_GSTIN:
                raise RuntimeError("BILLING_SUPPLIER_GSTIN must be set to the registered GSTIN in production")
            if self.billing_provider == "mock" or not (self.razorpay_key_id and self.razorpay_key_secret
                                                       and self.razorpay_webhook_secret):
                raise RuntimeError("Production billing needs RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and "
                                   "RAZORPAY_WEBHOOK_SECRET; the mock provider is for development and tests only")
            if not self.admin_require_mfa:
                raise RuntimeError("ADMIN_REQUIRE_MFA cannot be disabled in production")
        elif insecure:
            log.warning("Using development secrets. Never use this configuration outside local development.")


@lru_cache
def get_settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]
    s.check()
    return s
