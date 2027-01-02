"""
Application settings and configuration
"""
import logging
from pathlib import Path
from typing import List, Optional

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    # Application
    app_name: str = "Instant Workflow"
    # L3 fix: default to False; set DEBUG=True explicitly for development.
    # When False, the JWT secret key validator raises on the default value.
    debug: bool = False
    # Deployment mode. "production" enables the fail-fast startup checks in
    # validate_startup_config() (strong SECRET_KEY, shared rate limiter, explicit
    # CORS and frontend URL, durable scheduler job store). Defaults to development
    # so local runs and the test suite keep working without production secrets.
    environment: str = "development"

    @field_validator("environment")
    @classmethod
    def check_environment(cls, v):
        value = (v or "development").strip().lower()
        if value not in ("development", "production"):
            raise ValueError("ENVIRONMENT must be 'development' or 'production'")
        return value

    # Process role (scaling). "all" (default) keeps the current single-process
    # behavior: HTTP API, run queue worker and scheduler owner in one process.
    # "api" serves HTTP only, "worker" runs only the run queue worker, and
    # "scheduler" runs only the scheduler owner (cron, scheduled reports, IMAP
    # monitor, demo seed). Small and medium installs keep the default.
    process_role: str = "all"

    @field_validator("process_role")
    @classmethod
    def check_process_role(cls, v):
        value = (v or "all").strip().lower()
        if value not in ("all", "api", "worker", "scheduler"):
            raise ValueError("PROCESS_ROLE must be 'all', 'api', 'worker' or 'scheduler'")
        return value

    # Database (PostgreSQL only).
    # L3 fix: no shipped credentials. In deployment DATABASE_URL is provided via
    # environment variable / secret manager (docker-compose sets it); this
    # placeholder only serves as a non-sensitive local fallback.
    database_url: str = "postgresql+asyncpg://localhost:5432/workflow_db"

    @field_validator('database_url')
    @classmethod
    def check_database_url(cls, v):
        if not v.startswith('postgresql+asyncpg://'):
            raise ValueError('database_url must start with postgresql+asyncpg:// (SQLite not supported)')
        return v

    # Database pool size per process. Defaults match the previous fixed values
    # (20 + 10 overflow). Lower them when many processes share one Postgres
    # max_connections limit; raise them only with a connection pooler in front.
    db_pool_size: int = 20
    db_max_overflow: int = 10

    @field_validator("db_pool_size")
    @classmethod
    def check_db_pool_size(cls, v):
        if v is not None and int(v) < 1:
            raise ValueError("DB_POOL_SIZE must be at least 1")
        return v

    @field_validator("db_max_overflow")
    @classmethod
    def check_db_max_overflow(cls, v):
        if v is not None and int(v) < 0:
            raise ValueError("DB_MAX_OVERFLOW must be 0 or more")
        return v

    # CORS
    # localhost:3000 = local dev frontend, :8000 = local dev backend-served SPA,
    # :9000 = the bundled Docker frontend (docker-compose maps 9000:80). N5: the
    # Docker origin was missing, so cross-origin tenant switching preflighted-failed
    # in the intended deployment. Overridable via CORS_ORIGINS (JSON array of URLs).
    cors_origins: List[str] = ["http://localhost:3000", "http://localhost:8000", "http://localhost:9000"]

    # Public base URL of the frontend, used to build absolute links in emails
    # (for example the password reset link). When empty, a request Origin header
    # is used only if it is listed in cors_origins; otherwise the API host is
    # used. Set this in production (e.g. https://workflow.example.com).
    frontend_url: str = ""

    # Second review security items:
    #   * metrics_token: bearer token for Prometheus scraping of GET /metrics.
    #     When set, a request with "Authorization: Bearer <token>" can read the
    #     metrics without a user account. When empty, /metrics requires a logged-in
    #     admin or developer (JWT). It is never anonymous.
    #   * allow_self_registration: set to false to close POST /auth/register. Admin
    #     user creation through /auth/users is not affected.
    metrics_token: Optional[str] = None
    allow_self_registration: bool = True

    # AI / llama.cpp
    llama_cpp_url: str = "http://localhost:8081"
    llama_cpp_model: str = "default"

    # AI / OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    openai_base_url: str = "https://api.openai.com/v1"

    # AI / Anthropic Claude (F3)
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    anthropic_base_url: str = "https://api.anthropic.com/v1"

    # AI provider selection (llama_cpp, openai, or anthropic)
    ai_provider: str = "llama_cpp"

    # M8 fix: optional ordered fallback providers, e.g. "openai,llama_cpp".
    # Empty (the default) preserves single-provider behavior exactly. Parsing is
    # done in ai_service.ai_provider_chain() so both comma-separated env values
    # and runtime API updates are accepted.
    ai_fallback_providers: str = ""

    # M7 fix: per-user AI usage throttle. Caps the number of paid LLM requests
    # a single user may make within a rolling window to prevent unbounded cost
    # from chaining generate/assist calls. Tune via env vars.
    ai_requests_per_window: int = 100
    ai_request_window_seconds: int = 3600

    # M5 fix: per-IP API rate limiting for the high-cost / high-touch endpoints
    # (/ai/*, /data-query/*, /data-export/*). Caps how many requests a single
    # source IP may make within a rolling window before the shared
    # `require_api_rate_limit` dependency returns HTTP 429. This bounds request
    # frequency per IP for DoS/abuse; it is separate from the login brute-force
    # guard (per-username lockout, app.api.auth) and from the per-user AI cost
    # throttle above (which caps LLM spend per account). Tune via env vars.
    api_requests_per_window: int = 60
    api_request_window_seconds: int = 60

    # N4 fix: rate-limiter backend + proxy-header handling.
    #   * rate_limiter_backend: "memory" (default) is a single-worker in-process store;
    #     "redis" shares one bucket across Gunicorn workers and needs REDIS_URL plus the
    #     optional `redis` package. The production guide runs multiple workers, so those
    #     deployments must use "redis" or their effective limit multiplies by worker count.
    rate_limiter_backend: str = "memory"
    #   * trusted_proxies: comma-separated IPs/networks (and the test-peer hostname
    #     'testclient') whose connections are allowed to supply the real client IP via
    #     X-Forwarded-For / X-Real-IP (ProxyHeadersMiddleware). Defaults to loopback +
    #     private ranges so it works out of the box on localhost and inside Docker
    #     (nginx is a separate container), while still not trusting public IPs that reach
    #     the backend directly. 'testclient' is the Starlette TestClient peer host, used
    #     by the suite; a real TCP peer can never report it, so including it is safe.
    #     Tighten to nginx's address in public deployments.
    #     Second review: the default no longer trusts all RFC1918 LAN ranges
    #     (10/8, 192.168/16); any LAN host could then spoof X-Forwarded-For and
    #     bypass per-IP limits. It keeps loopback, the Docker bridge ranges that
    #     the bundled compose nginx uses, and the TestClient peer name. Add your
    #     reverse-proxy network through TRUSTED_PROXIES when it is not one of these.
    trusted_proxies: str = "127.0.0.1,::1,testclient,172.17.0.0/16,172.18.0.0/16,172.19.0.0/16"
    #   * redis_url: connection string for rate_limiter_backend="redis" (e.g.
    #     redis://localhost:6379/0). Optional dependency; unused unless backend="redis".
    redis_url: Optional[str] = None
    #   * Redis Sentinel (high availability, optional). When redis_sentinel_hosts
    #     is set (comma-separated host:port entries, e.g.
    #     "sentinel1:26379,sentinel2:26379"), the rate limiter asks Sentinel for
    #     the master named redis_sentinel_master (default "mymaster") instead of
    #     connecting to REDIS_URL directly. REDIS_URL becomes optional; its
    #     username/password/db still apply to the master when set.
    #     redis_sentinel_password is used for the Sentinel connections themselves
    #     when they require auth (falls back to the REDIS_URL password).
    redis_sentinel_hosts: str = ""
    redis_sentinel_master: str = "mymaster"
    redis_sentinel_password: str = ""

    @field_validator("redis_sentinel_hosts")
    @classmethod
    def check_redis_sentinel_hosts(cls, v):
        value = (v or "").strip()
        if not value:
            return ""
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            host, sep, port = part.rpartition(":")
            if not sep or not host:
                raise ValueError(
                    "REDIS_SENTINEL_HOSTS must be host:port entries separated by commas"
                )
            try:
                port_num = int(port)
            except ValueError as exc:
                raise ValueError(
                    "REDIS_SENTINEL_HOSTS must be host:port entries separated by commas"
                ) from exc
            if port_num < 1 or port_num > 65535:
                raise ValueError("REDIS_SENTINEL_HOSTS port must be between 1 and 65535")
        return value

    # G7 fix: export alerting. Cap hits (requested/clamped or row count at the
    # 100k hard cap) and export rate-limit hits are pushed through the configured
    # admin notification channels. Repeated identical events are deduped for this
    # many seconds so one client/table cannot spam operators.
    export_alerts_enabled: bool = True
    export_alert_cooldown_seconds: int = 300

    # G3 fix: per-step retry backoff policy. Per-step retries previously used a single
    # fixed delay, so transient failures re-hit the same limit and waste budget. These
    # tune an exponential-backoff curve (base * multiplier^(attempt-1), capped at
    # max_delay, with full jitter). A step's `retry_delay_seconds` overrides the base
    # for that step specifically. Tune via env vars.
    retry_backoff_base_seconds: float = 1.0
    retry_backoff_multiplier: float = 2.0
    retry_backoff_max_seconds: float = 60.0

    # M4 fix: webhook execution logs (every inbound invocation and outbound
    # delivery attempt) are kept in the DB for operator inspection. Bound both
    # retention and per-row payload size so the audit table cannot grow forever.
    webhook_log_retention_days: int = 30
    webhook_log_payload_chars: int = 4000
    # N14: payload redaction controls. Admins can override these at runtime via
    # /admin/webhook-logs/redaction (persisted in system_settings).
    webhook_log_store_payloads: bool = True
    webhook_log_redact_fields: str = ""  # extra comma-separated field-name fragments

    # T2.1 fix: scheduled report exports write CSV/JSON files under a base data
    # directory and are pruned after this many days. `data_dir` defaults next to
    # the app (backend_data) so no deployment config is required; override via env
    # for cloud-storage-backed deployments. Retention mirrors webhook_log_retention.
    data_dir: str = "backend_data"
    scheduled_export_retention_days: int = 30

    # T3.2: workflow run history (workflow_runs + step_instances + their tasks,
    # email-trigger logs and form submissions) is retained for this many days
    # before a daily scheduled job prunes it. Mirrors webhook_log_retention_days /
    # scheduled_export_retention_days so operators bound storage growth. 90 days is
    # a reasonable audit-vs-storage balance; override via env for stricter/looser
    # retention. Runs off-peak (02:00 scheduler_timezone) in scheduler.py.
    run_history_retention_days: int = 90

    # Durable run queue / worker model (findings section 6). A background worker
    # polls pending workflow runs and claims them with FOR UPDATE SKIP LOCKED,
    # so several API/worker processes can share the queue. Runs update
    # heartbeat_at while they execute. Concurrency limits are per workflow and
    # per tenant (0 = unlimited). On shutdown the worker stops claiming new
    # runs and waits up to shutdown_drain_timeout_seconds for active runs.
    run_queue_enabled: bool = True
    run_worker_poll_seconds: float = 2.0
    run_worker_max_concurrent: int = 4
    run_worker_heartbeat_seconds: float = 15.0
    run_heartbeat_stale_seconds: int = 120
    max_concurrent_runs_per_workflow: int = 0
    max_concurrent_runs_per_tenant: int = 0
    shutdown_drain_timeout_seconds: float = 30.0

    # Per-tenant worker pools (optional, Phase 3). JSON lists of tenant ids.
    # worker_tenant_ids: when set (for example [3,4]), this worker claims runs
    # only for these tenants. dedicated_worker_tenants: on shared workers,
    # tenants that have their own dedicated workers; shared workers never claim
    # their runs. Both empty (default) keep one shared pool for all tenants.
    worker_tenant_ids: List[int] = []
    dedicated_worker_tenants: List[int] = []

    @field_validator("worker_tenant_ids", "dedicated_worker_tenants")
    @classmethod
    def check_worker_tenant_ids(cls, v):
        values = []
        for item in v or []:
            try:
                tenant_id = int(item)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "WORKER_TENANT_IDS and DEDICATED_WORKER_TENANTS must be JSON lists of positive integers"
                ) from exc
            if tenant_id < 1:
                raise ValueError(
                    "WORKER_TENANT_IDS and DEDICATED_WORKER_TENANTS must be JSON lists of positive integers"
                )
            values.append(tenant_id)
        return values

    # T4.3: size caps for run data (T4.3 runs). A runaway step output or an
    # unbounded chain of merges can bloat the run context and the JSON columns in
    # Postgres. Both limits are measured as UTF-8 bytes of the canonical JSON
    # representation of the value. 0 disables the check. Step outputs are checked
    # first (clearer error), then the accumulated run context after each merge.
    max_step_output_bytes: int = 1_048_576   # 1 MiB per step output
    max_run_context_bytes: int = 5_242_880  # 5 MiB accumulated run context

    # Engine residual limits: sub-workflow and loop nesting depths are configurable
    # (previously fixed constants of 5).
    max_subworkflow_depth: int = 5
    max_loop_depth: int = 5

    # Custom-code isolation mode: "subprocess" (default, Python-level sandbox in a
    # separate process) or "docker" (run inside a locked-down, network-less
    # container when the Docker CLI and image are available).
    custom_code_sandbox_mode: str = "subprocess"
    custom_code_docker_image: str = "python:3.13-alpine"

    # File storage (scale). "local" (default) keeps the current local disk
    # paths under uploads/ and data_dir/; small and medium installs need no
    # change. "s3" stores new files in an S3-compatible bucket (AWS S3, MinIO,
    # Ceph, ...). See app/services/storage.py for the key layout.
    storage_backend: str = "local"
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_prefix: str = ""
    # "auto" (default), "path" or "virtual". Use "path" for MinIO/server URLs.
    s3_addressing_style: str = "auto"

    @field_validator("storage_backend")
    @classmethod
    def check_storage_backend(cls, v):
        value = (v or "local").strip().lower()
        if value not in ("local", "s3"):
            raise ValueError("STORAGE_BACKEND must be 'local' or 's3'")
        return value

    @field_validator("s3_addressing_style")
    @classmethod
    def check_s3_addressing_style(cls, v):
        value = (v or "auto").strip().lower()
        if value not in ("auto", "path", "virtual"):
            raise ValueError("S3_ADDRESSING_STYLE must be 'auto', 'path' or 'virtual'")
        return value

    # LDAP configuration (optional)
    ldap_server_url: str = ""  # e.g., ldap://ldap.example.com:389
    ldap_base_dn: str = ""  # e.g., dc=example,dc=com
    ldap_bind_dn: str = ""  # Service account DN for binding
    ldap_bind_password: str = ""  # Service account password
    ldap_user_filter: str = "(objectClass=person)"  # LDAP filter for users
    ldap_username_attribute: str = "uid"  # Attribute to use as username
    ldap_email_attribute: str = "mail"  # Attribute for email
    ldap_fullname_attribute: str = "cn"  # Attribute for full name
    ldap_sync_enabled: bool = False  # Enable automatic sync
    ldap_sync_interval_hours: int = 24  # How often to sync

    # T3.4: OIDC single sign-on (optional). Admin-managed values are persisted in
    # system_settings and re-applied at startup (load_oidc_overrides); these are
    # the env defaults.
    oidc_enabled: bool = False
    oidc_issuer_url: str = ""  # e.g. https://login.microsoftonline.com/<tenant>/v2.0
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid email profile"
    oidc_allowed_domains: str = ""  # comma-separated email domains; empty = allow all
    oidc_auto_provision: bool = True  # create a local user on first SSO login
    oidc_default_role: str = "user"  # role for auto-provisioned users
    oidc_redirect_uri: str = ""  # explicit callback URL; empty = derived from request
    oidc_frontend_url: str = ""  # frontend origin for redirect; empty = relative path
    oidc_provider_name: str = "Single Sign-On"  # label shown on the login button

    # T3.4: SAML 2.0 single sign-on (optional). Admin-managed values are persisted
    # in system_settings and re-applied at startup (load_saml_overrides); these
    # are the env defaults.
    saml_enabled: bool = False
    saml_idp_entity_id: str = ""  # IdP Entity ID / Issuer, e.g. https://idp.example.com
    saml_idp_sso_url: str = ""  # IdP SSO URL (HTTP-Redirect binding)
    saml_idp_x509_cert: str = ""  # IdP signing certificate (PEM)
    saml_sp_entity_id: str = ""  # our SP Entity ID; empty = "instant-workflow"
    saml_acs_url: str = ""  # explicit Assertion Consumer Service URL; empty = derived
    saml_frontend_url: str = ""  # frontend origin for redirect; empty = OIDC setting/relative
    saml_provider_name: str = "Single Sign-On (SAML)"  # label shown on the login button
    saml_allowed_domains: str = ""  # comma-separated email domains; empty = allow all
    saml_auto_provision: bool = True  # create a local user on first SSO login
    saml_default_role: str = "user"  # role for auto-provisioned users

    # Security
    secret_key: str = "change-me-in-production"
    # N13: secret rotation. After changing SECRET_KEY, list the previous key(s)
    # here (comma-separated) so encrypted system_settings secrets still decrypt
    # until they are re-encrypted with the new key. Run
    # `scripts/rotate_secrets.py --reencrypt` (or
    # POST /settings/secrets/rotate-encryption), then remove the old key.
    secret_key_previous: str = ""
    # N13: optional external secret backend for stored credential keys
    # (smtp_password, imap_password, ldap_bind_password, webhook_secret,
    # openai_api_key, anthropic_api_key). "db" uses encrypted system_settings
    # rows (default). "env" reads <SECRET_BACKEND_PREFIX><KEY_UPPER> (for
    # example SECRET_BACKEND_PREFIX="PW_" reads PW_SMTP_PASSWORD). "file" reads
    # <SECRET_BACKEND_DIR>/<key> (for example /run/secrets/smtp_password).
    # An external value overrides the database value when present.
    secret_backend: str = "db"
    secret_backend_dir: str = "/run/secrets"
    secret_backend_prefix: str = ""
    algorithm: str = "HS256"

    @field_validator("secret_backend")
    @classmethod
    def check_secret_backend(cls, v):
        value = (v or "db").strip().lower()
        if value not in ("db", "env", "file"):
            raise ValueError("SECRET_BACKEND must be 'db', 'env' or 'file'")
        return value
    access_token_expire_minutes: int = 1440
    # Refresh-token rotation (feature gap #1b). Opaque, DB-backed, bcrypt-hashed
    # tokens that outlive the access token. Each successful rotation issues a new
    # refresh token and retires the presented one; replaying a retired token is
    # treated as a leak and revokes the whole chain for the user.
    refresh_token_expire_days: int = 7
    refresh_token_rotation: bool = True

    @model_validator(mode="after")
    def check_secret_key(self):
        # N9: fail fast in production for empty/placeholder values too, not only the
        # exact default, so copying .env.example (CHANGE_ME_...) cannot ship.
        weak = (
            not self.secret_key.strip()
            or self.secret_key == "change-me-in-production"
            or self.secret_key.startswith("CHANGE_ME")
        )
        if weak:
            message = (
                "SECRET_KEY is empty or still a placeholder. "
                "Set SECRET_KEY to a long random value for production deployments."
            )
            # H2 fix: raise in production (debug=False), warn in dev
            if not self.debug:
                raise ValueError(message)
            logger.warning(message)
        return self

    # Database echo (separate from debug to avoid SQL spam in prod)
    sql_echo: bool = False

    # OpenTelemetry run/step tracing. Off by default so tests and small local
    # installs have no exporter overhead. Set OTEL_TRACING_ENABLED=true to emit
    # spans for each workflow run and step; when OTEL_EXPORTER_OTLP_ENDPOINT is
    # set spans go to that OTLP/HTTP endpoint, otherwise they print to stdout.
    otel_tracing_enabled: bool = False
    otel_service_name: str = "instant-workflow"
    otel_exporter_otlp_endpoint: str = ""

    # Logging — "text" for human-readable, "json" for structured logs
    log_format: str = "text"
    # N11: console log level for the root logger (stdout), read at startup.
    # Accepts DEBUG, INFO, WARNING, ERROR, CRITICAL (case-insensitive).
    log_level: str = "INFO"

    @field_validator("log_format")
    @classmethod
    def check_log_format(cls, v):
        value = (v or "text").strip().lower()
        if value not in ("text", "json"):
            raise ValueError("LOG_FORMAT must be 'text' or 'json'")
        return value

    @field_validator("log_level")
    @classmethod
    def check_log_level(cls, v):
        value = (v or "INFO").strip().upper()
        if value not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
        return value

    # Scheduler
    scheduler_timezone: str = "UTC"
    # Optional scheduler sharding. With SCHEDULER_SHARD_COUNT=N (default 1),
    # workflow schedules and scheduled reports are split across N scheduler
    # processes by tenant id (tenant_id % N == SCHEDULER_SHARD_INDEX). Each shard
    # uses its own APScheduler job-store table and its own leader lock, so one
    # owner per shard runs only its tenants' jobs. Global monitors (SLA, date
    # targets, retention, IMAP monitor, demo seed) run only on shard 0.
    # Count 1 (default) keeps the old single scheduler behavior.
    scheduler_shard_index: int = 0
    scheduler_shard_count: int = 1

    # Run Monitor WebSocket: server watches run + step rows for changes at this
    # interval and pushes an update to connected clients. 1 second keeps the UI
    # near-live without a message broker; raise it for very large deployments.
    run_ws_poll_seconds: float = 1.0

    @model_validator(mode="after")
    def check_scheduler_shard(self):
        count = int(self.scheduler_shard_count)
        index = int(self.scheduler_shard_index)
        if count < 1:
            raise ValueError("SCHEDULER_SHARD_COUNT must be 1 or more")
        if index < 0 or index >= count:
            raise ValueError(
                "SCHEDULER_SHARD_INDEX must be between 0 and SCHEDULER_SHARD_COUNT - 1"
            )
        return self
    # APScheduler job store URL. A persistent (DB-backed) job store — instead of
    # APScheduler's default in-memory store — is what makes scheduled workflows safe
    # under horizontal scaling: every app instance shares one job store so each
    # schedule is registered once and only one instance runs it, and jobs survive a
    # process restart instead of being lost. Defaults to a file-based SQLite DB inside
    # the app data dir (dependency-free); point this at a PostgreSQL/MySQL URL for a
    # multi-host deployment.
    scheduler_job_store_url: str = "sqlite:///" + str(Path("backend_data") / "jobstore.db")

    # SMTP / admin notices (leave host empty to disable)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@pythonworkflow.local"
    smtp_tls: bool = True
    admin_notify_email: str = ""

    # Webhook authentication. Verification now fails closed: if this is empty,
    # POST /webhook/{workflow_id} rejects triggers with 401 (findings #30).
    # Reused as the shared secret for signing *outgoing* G4 notification webhooks.
    webhook_secret: str = ""

    # G4 external notification channels (leave empty to disable that channel).
    # Runtime overrides can be persisted in system_settings and re-applied at
    # startup via load_channel_overrides().
    slack_webhook_url: str = ""
    teams_webhook_url: str = ""
    webhook_url: str = ""  # generic outgoing G4 webhook endpoint

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        # Ignore unknown env vars (e.g. TEST_DATABASE_URL, used by the test suite
        # to point DATABASE_URL at the isolated DB). pydantic-settings defaults to
        # extra="forbid", which would make Settings() crash on any non-mapping env
        # var; tests and deployments routinely export such variables.
        extra = "ignore"


settings = Settings()


def role_runs_workflows(role: str | None) -> bool:
    """Return True when this process role executes workflow runs."""
    return (role or "all").strip().lower() in ("all", "worker")


def role_runs_scheduler(role: str | None) -> bool:
    """Return True when this process role can own background jobs."""
    return (role or "all").strip().lower() in ("all", "scheduler")


def scheduler_shard(settings_obj=None) -> tuple[int, int]:
    """Return (index, count) for the scheduler shard of this process."""
    cfg = settings_obj or settings
    count = max(1, int(getattr(cfg, "scheduler_shard_count", 1) or 1))
    index = int(getattr(cfg, "scheduler_shard_index", 0) or 0)
    if index < 0 or index >= count:
        index = 0
    return index, count


def tenant_in_scheduler_shard(tenant_id, settings_obj=None) -> bool:
    """Return True when a tenant's scheduled jobs belong to this shard."""
    index, count = scheduler_shard(settings_obj)
    if count <= 1:
        return True
    return int(tenant_id or 0) % count == index


def validate_startup_config(config: Settings | None = None) -> None:
    """Fail fast on missing or unsafe settings in production deployments.

    Runs at application startup (see ``app.main.lifespan``). In development the
    checks are skipped so local runs and tests need no production secrets. In
    production (``ENVIRONMENT=production``) every problem is collected and raised
    as one ``RuntimeError`` so the operator fixes all of them at once:

    * ``DEBUG`` must be off.
    * ``SECRET_KEY`` must be at least 32 characters long.
    * ``RATE_LIMITER_BACKEND`` must be ``redis`` and ``REDIS_URL`` must be set, so
      rate limits are shared across workers instead of multiplied per process.
    * ``CORS_ORIGINS`` must list explicit origins (no wildcard ``*``).
    * ``FRONTEND_URL`` must be set, so email links (for example password reset)
      never depend on a request origin header.
    * ``SCHEDULER_JOB_STORE_URL`` must not be the in-memory SQLite store, so
      schedules survive restarts.
    """
    cfg = config or settings
    if (getattr(cfg, "environment", "development") or "development").strip().lower() != "production":
        return

    problems: list[str] = []
    if getattr(cfg, "debug", False):
        problems.append("DEBUG must be False when ENVIRONMENT=production")
    if len((getattr(cfg, "secret_key", "") or "").strip()) < 32:
        problems.append("SECRET_KEY must be at least 32 characters long")
    limiter = (getattr(cfg, "rate_limiter_backend", "") or "").strip().lower()
    if limiter != "redis":
        problems.append("RATE_LIMITER_BACKEND must be 'redis' in production")
    elif not (getattr(cfg, "redis_url", None) or "").strip() and not (
        getattr(cfg, "redis_sentinel_hosts", "") or ""
    ).strip():
        problems.append(
            "REDIS_URL must be set when RATE_LIMITER_BACKEND=redis "
            "(or set REDIS_SENTINEL_HOSTS for Redis Sentinel)"
        )
    cors = getattr(cfg, "cors_origins", None) or []
    if any(str(origin).strip() == "*" for origin in cors):
        problems.append("CORS_ORIGINS must not contain the wildcard '*'")
    if not (getattr(cfg, "frontend_url", "") or "").strip():
        problems.append("FRONTEND_URL must be set in production")
    # Worker-only roles never start the scheduler, so they do not need the
    # shared scheduler job store. API (all) and scheduler roles do.
    if role_runs_scheduler(getattr(cfg, "process_role", "all")):
        job_store = (getattr(cfg, "scheduler_job_store_url", "") or "").strip()
        if not job_store or job_store.startswith("sqlite"):
            problems.append(
                "SCHEDULER_JOB_STORE_URL must be PostgreSQL or MySQL in production "
                "(file SQLite is not safe for multiple backend hosts)"
            )
    storage_backend = (getattr(cfg, "storage_backend", "local") or "local").strip().lower()
    if storage_backend == "s3" and not (getattr(cfg, "s3_bucket", "") or "").strip():
        problems.append("S3_BUCKET must be set when STORAGE_BACKEND=s3")

    if problems:
        message = "Invalid production configuration:\n- " + "\n- ".join(problems)
        logger.error(message)
        raise RuntimeError(message)


def resolve_project_root() -> Path:
    """Return the directory that contains the ``knowledge-base`` folder.

    Walks up from the app package so it works both in the dev checkout
    (``<repo>/backend/app/...``) and inside the container where the code is
    mounted at ``/app/...`` and the knowledge base sits at ``/app/knowledge-base``.

    Robustness (findings #36): prefer a ``knowledge-base`` that actually has
    content. Without this, a stray *empty* ``backend/knowledge-base/`` directory
    in a dev checkout shadows the real repo-root ``knowledge-base/`` and the
    resolver returns the wrong root — so ``template_service`` and ``ai_service``
    silently load zero templates / KB prompts (no error). Falls back to the
    closest ``knowledge-base`` dir, then the historical default, if none are
    populated.
    """
    current = Path(__file__).resolve().parent  # app/core
    fallback = None
    while current != current.parent:
        kb = current / "knowledge-base"
        if kb.is_dir():
            if any(kb.iterdir()):  # populated knowledge-base wins
                return current
            if fallback is None:  # remember the closest empty one as a fallback
                fallback = current
        current = current.parent
    return fallback or Path(__file__).resolve().parent.parent.parent.parent
