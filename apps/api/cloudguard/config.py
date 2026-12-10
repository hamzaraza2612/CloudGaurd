from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CG_", env_file=".env", extra="ignore")

    env: str = "development"  # development | test | production
    # saas: public sign-up, organizations, plans and billing.
    # company: one company's own install. No plans, limits or billing; the first account sets it up, others join by invitation.
    edition: str = "saas"
    database_url: str = "postgresql+psycopg://postgres@localhost:5432/cloudguard"
    redis_url: str = ""  # empty -> in-process fallbacks (dev/test only)
    secret_key: str = "change-me-dev-only"
    public_url: str = "http://localhost:3000"  # browser-facing base URL
    otlp_grpc_port: int = 4317  # host port nginx publishes OTLP/gRPC on (shown on the set-up page)
    api_public_url: str = ""  # agent-facing base URL; defaults to public_url
    cors_origins: str = ""  # comma separated; same-origin deployments leave empty

    # sessions / cookies
    session_ttl_hours: int = 24 * 7
    session_idle_hours: int = 24
    cookie_secure: bool = False
    cookie_domain: str = ""

    # tokens
    enrollment_token_ttl_minutes: int = 60
    password_reset_ttl_minutes: int = 30
    email_verify_ttl_hours: int = 48
    invitation_ttl_hours: int = 72

    # monitoring
    offline_after_seconds: int = 90
    metric_retention_days: int = 14
    heartbeat_retention_days: int = 3
    agent_min_interval: int = 10
    agent_max_interval: int = 300
    agent_default_interval: int = 30

    # logs
    log_retention_days: int = 7  # platform-level only
    storage_backend: str = "local"  # local | s3
    storage_local_dir: str = "/var/lib/cloudguard/logs"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = "us-east-1"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    log_chunk_max_compressed_bytes: int = 5 * 1024 * 1024
    log_chunk_max_uncompressed_bytes: int = 32 * 1024 * 1024
    log_container_daily_max_bytes: int = 512 * 1024 * 1024
    log_upload_session_ttl_minutes: int = 15
    log_page_max_lines: int = 1000

    # email (optional)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "CloudGuard <no-reply@localhost>"
    smtp_starttls: bool = True

    # billing
    trial_days: int = 14
    trial_plan: str = "trial"
    billing_provider: str = "manual"  # manual | stripe
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    # outbound checks / webhooks: block private, loopback and link-local targets unless allowed.
    # Self-hosted company installs usually want True (monitor internal services); public SaaS should keep False.
    allow_private_targets: bool = False
    monitor_check_retention_days: int = 30
    monitor_min_interval: int = 30

    # APM / OpenTelemetry
    span_retention_days: int = 7
    otlp_max_body_bytes: int = 8 * 1024 * 1024
    rl_otlp_per_minute: int = 1200

    # Incident explainer (optional AI summary)
    anthropic_api_key: str = ""
    ai_model: str = ""

    # rate limits (requests per window)
    rl_auth_per_minute: int = 10
    rl_enroll_per_minute: int = 10
    rl_agent_per_minute: int = 600

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def company(self) -> bool:
        return self.edition == "company"

    @property
    def agent_url(self) -> str:
        return (self.api_public_url or self.public_url).rstrip("/")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production and (s.secret_key.startswith("change-me") or len(s.secret_key) < 32):
        raise RuntimeError("CG_SECRET_KEY must be set to a random value of at least 32 characters in production")
    return s
