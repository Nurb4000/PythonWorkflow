# Configuration

Instant Workflow is configured with environment variables. Copy `.env.example`
to `.env` at the repository root (Docker Compose reads it and passes it to the
backend through `env_file`), or set the variables in your container or deployment
secrets. The [Production Guide](./production.md) describes the required
production values.

## Environment Variables

### Environment Variables
```bash
# Database (PostgreSQL only)
DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/db

# Test database (used by make test-backend; auto-created if missing).
# Provide real credentials via your environment/secret manager, e.g.:
#   TEST_DATABASE_URL=postgresql+asyncpg://${DB_USER}:${DB_PASSWORD}@postgres:5432/workflow_db_test
TEST_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/workflow_db_test

# SMTP (optional, for admin notices + email steps)
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=user
SMTP_PASSWORD=pass
SMTP_FROM=noreply@example.com
ADMIN_NOTIFY_EMAIL=admin@example.com

# Webhook secret (optional)
WEBHOOK_SECRET=your-secret-here

# AI service (optional)
AI_PROVIDER=llama_cpp
AI_FALLBACK_PROVIDERS=
LLAMA_CPP_URL=http://localhost:8081
LLAMA_CPP_MODEL=default
# Cloud alternatives (GPT-4 or Claude); see .env.example
# OPENAI_API_KEY=
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=
# ANTHROPIC_MODEL=claude-sonnet-5-5

# Scaling (optional; defaults keep the single-process setup)
# PROCESS_ROLE=all          # all | api | worker | scheduler
# DB_POOL_SIZE=20           # connections per process
# DB_MAX_OVERFLOW=10        # extra connections above the pool size
# WORKER_TENANT_IDS=[]      # JSON list: this worker claims only these tenant ids
# DEDICATED_WORKER_TENANTS=[] # JSON list: shared workers skip these tenant ids
# SCHEDULER_SHARD_COUNT=1    # split scheduled jobs across N scheduler processes
# SCHEDULER_SHARD_INDEX=0    # this process's shard (0..COUNT-1); tenant_id % N == index
# RUN_WS_POLL_SECONDS=1.0    # server-side watch interval for Run Monitor WebSocket

# Connection pooler (optional, with the "pooler" profile and PgBouncer service)
# DB_HOST=pgbouncer          # compose URL host, default postgres
# DB_PORT=5432
# PGBOUNCER_DEFAULT_POOL_SIZE=50
# PGBOUNCER_MAX_CLIENT_CONN=500
# PGBOUNCER_RESERVE_POOL_SIZE=10

# Redis Sentinel (optional high availability for rate limits)
# REDIS_SENTINEL_HOSTS=sentinel1:26379,sentinel2:26379
# REDIS_SENTINEL_MASTER=mymaster
# REDIS_SENTINEL_PASSWORD=

# File storage (optional; default is local disk)
# STORAGE_BACKEND=local     # local | s3 (AWS S3, MinIO, Ceph, ...)
# S3_BUCKET=
# S3_REGION=
# S3_ENDPOINT_URL=          # set for MinIO or other S3-compatible services
# S3_ACCESS_KEY_ID=
# S3_SECRET_ACCESS_KEY=
# S3_PREFIX=                # optional key prefix, e.g. pythonworkflow
# S3_ADDRESSING_STYLE=auto  # auto | path | virtual (use path for MinIO)
```

See `.env.example` for the full list of settings. Admin-managed options (SSO,
LDAP, SMTP, LLM provider, branding, and so on) are stored in the database and
edited in the Settings page; see the [Administration docs](../administration/).

## Startup Validation

`ENVIRONMENT` selects `development` (default) or `production`. In production the
backend validates its configuration at startup and fails fast with one error
message that lists every problem: `DEBUG` must be `False`, `SECRET_KEY` must be
at least 32 characters, `RATE_LIMITER_BACKEND` must be `redis` with `REDIS_URL`
set, `CORS_ORIGINS` must not contain `*`, `FRONTEND_URL` must be set and
`SCHEDULER_JOB_STORE_URL` must be PostgreSQL or MySQL (file SQLite is rejected).
When `REDIS_SENTINEL_HOSTS` is set, it replaces `REDIS_URL` for the production
Redis check. `docker-compose.prod.yml`
sets `ENVIRONMENT=production`; local development skips these checks.
