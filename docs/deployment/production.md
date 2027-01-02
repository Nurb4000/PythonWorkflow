# Production Deployment

**Version:** 1.0+  
**Last Updated:** 2026-12-28

---

## Overview

Deploy Instant Workflow to production with security, performance, and reliability in mind.

### Prerequisites

- Docker + Docker Compose v2 (the production override uses the Compose `!reset`/`!override` tags)
- PostgreSQL 15+ (the bundled `postgres` service is used by default)
- Domain name (for SSL)
- SMTP server (for email)
- Optional: Redis (for caching), S3 (for file storage)

---

## Quick Start

```bash
# Clone repository
git clone <repo-url>
cd PythonWorkflow

# Configure environment (SECRET_KEY and POSTGRES_PASSWORD are required)
cp .env.example .env
# Generate a strong secret and put it in .env:
python -c "import secrets; print(secrets.token_urlsafe(48))"

# Build and start (docker-compose.prod.yml is included in the repository)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

# Migrations run automatically before the backend starts. To run them by hand:
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend alembic upgrade head

# Show the bootstrap admin password (the admin is created on first start)
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend python scripts/setup_admin.py --show
```

The platform publishes only the frontend on host port `9000` (nginx). It serves the
SPA and proxies `/api/` to the backend on the internal compose network. The database
and backend ports are not published on the host.

### Environment Variables

Edit `.env` with production values:

```bash
# Database
POSTGRES_DB=workflow_db
POSTGRES_USER=workflow_user
POSTGRES_PASSWORD=<strong-random-password>
DATABASE_URL=postgresql+asyncpg://workflow_user:<strong-random-password>@postgres:5432/workflow_db

# Security (required; empty or CHANGE_ME placeholders are rejected when DEBUG=False)
SECRET_KEY=<generate-random-key>

# SMTP (for notifications)
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=noreply@example.com
SMTP_PASSWORD=app-password
SMTP_FROM=noreply@example.com

# AI (optional)
LLAMA_CPP_URL=http://llama_cpp:8080
# OR
OPENAI_API_KEY=sk-...
```

**Generate SECRET_KEY:**
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Startup Configuration Checks

`docker-compose.prod.yml` sets `ENVIRONMENT=production`. In that mode the
backend checks its configuration at startup and stops with a clear error when a
required production setting is missing or unsafe:

- `DEBUG` must be `False`.
- `SECRET_KEY` must be at least 32 characters long.
- `RATE_LIMITER_BACKEND` must be `redis` and `REDIS_URL` must be set.
- `CORS_ORIGINS` must not contain the wildcard `*`.
- `FRONTEND_URL` must be set (used for email links such as password reset).
- `SCHEDULER_JOB_STORE_URL` must be PostgreSQL or MySQL (file SQLite is rejected because it is not safe for multiple backend hosts).

All problems are listed in one error message, so you can fix them together.
Local development (`ENVIRONMENT=development`, the default) skips these checks.

The production compose override (`docker-compose.prod.yml`):

- requires `SECRET_KEY` and `POSTGRES_PASSWORD` (`${VAR:?message}` fails fast when unset)
- removes the host port mappings for Postgres and the backend (`ports: !reset []`)
- runs the backend from the built image (drops the dev source bind mounts) with
  `alembic upgrade head` and `uvicorn --workers ${BACKEND_WORKERS:-1}` (no `--reload`).
  Background jobs (scheduler, scheduled reports, IMAP monitor and the demo
  seeder) have a single owner across workers: one worker takes a Postgres
  advisory lock and standbys take over if the owner exits (H5). The override
  also runs a Redis service and sets `RATE_LIMITER_BACKEND=redis` /
  `REDIS_URL=redis://redis:6379/0`, so rate limits are shared by all workers
  instead of multiplied by the worker count. Keep the default at one worker
  unless you need more request concurrency.
- passes the repo-root `.env` into the backend (`env_file`, optional). The image
  has no `.env` file, so settings such as `LOG_FORMAT`, `CORS_ORIGINS`,
  `RATE_LIMITER_BACKEND`, `SMTP_*`, `METRICS_TOKEN` and AI keys come from there.
  Values exported in the shell still work when no `.env` file exists.
- keeps persistent named volumes for `uploads/` and `backend_data/`. The image
  creates both directories owned by the `workflow` user, so the volumes inherit
  that owner on first start.

---

## Security Hardening

### Secret Management and Rotation

The platform uses two secret mechanisms:

- **Environment secrets** (`SECRET_KEY`, `POSTGRES_PASSWORD`, `SECRET_KEY_PREVIOUS`,
  `SECRET_BACKEND*`) live in `.env` or in your secret manager.
- **Stored credential settings** (SMTP/IMAP/LDAP passwords, `webhook_secret`,
  OpenAI/Anthropic API keys, and the generated `bootstrap_admin_password`) live in
  `system_settings` and are encrypted at rest with a key derived from `SECRET_KEY`.

#### Bootstrap admin password

On first start the backend creates `admin` with a random password. The password
is logged masked and stored encrypted in `system_settings.bootstrap_admin_password`
so it can be retrieved with `scripts/setup_admin.py --show` if the start log is
lost. After that admin changes their password (self-service password change or an
admin password reset), the stored bootstrap password and the bootstrap marker are
removed automatically, so `--show` reports none afterwards. Use
`scripts/setup_admin.py --reset` only if you need a new bootstrap password.

#### Rotate `SECRET_KEY` (JWT signing key and secrets encryption key)

Changing `SECRET_KEY` invalidates existing sessions and API tokens (users sign in
again). Stored credential settings are encrypted with the old key, so keep the old
key listed while you re-encrypt them:

1. Generate a new key:
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
2. Edit `.env`:
   ```bash
   SECRET_KEY=<new-random-key>
   SECRET_KEY_PREVIOUS=<old-random-key>
   ```
   If you have rotated more than once, list the old keys comma-separated in
   `SECRET_KEY_PREVIOUS`.
3. Restart the stack:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
   ```
4. Re-encrypt the stored secrets with the new key:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend \
     python scripts/rotate_secrets.py --reencrypt
   ```
   Or, as an admin, use **Settings -> Secrets & Rotation -> Re-encrypt stored
   secrets** (or call `POST /api/settings/secrets/rotate-encryption`). The
   result lists key names only: `rotated`, `already_current`, `failed`. A row that
   no configured key can decrypt stays unchanged and is listed under `failed`.
5. Remove the old key from `SECRET_KEY_PREVIOUS` (leave it empty) and restart
   again. Confirm with `scripts/rotate_secrets.py --status` that no key shows
   `previous_key`.

#### Rotate stored credentials

- **Webhook shared secret:** use **Settings -> Secrets & Rotation -> Rotate
  webhook signing secret** or `POST /api/settings/secrets/rotate` with body
  `{"key": "webhook_secret"}` (admin only). The new secret is returned once and
  applied immediately; update inbound and outbound webhook clients. Stored
  encrypted and applied on startup from then on.
- **SMTP / IMAP / LDAP passwords and AI provider API keys:** update them through
  their settings endpoints or the admin UI with the new value from the provider.
  Old values are overwritten.
- **Check state at any time:** `GET /api/settings/secrets` (admin only) shows the
  backend, current key fingerprint, number of previous keys configured, and per
  key the `source` (`database`, `external`, `unset`) and encryption state
  (`current_key`, `previous_key`, `plaintext`, `undecryptable`, `empty`). It never
  returns secret values. The same view is available with
  `scripts/rotate_secrets.py --status`.

#### Optional external secret backend

Instead of storing credentials in the database, you can supply them from an
external secret store. Set one backend in `.env`:

| Variable | Default | Meaning |
|----------|---------|---------|
| `SECRET_BACKEND` | `db` | `db` (encrypted database rows), `env`, or `file` |
| `SECRET_BACKEND_PREFIX` | empty | Prefix for `env` backend variable names, for example `PW_` |
| `SECRET_BACKEND_DIR` | `/run/secrets` | Directory for `file` backend secrets |

External backend keys are: `smtp_password`, `imap_password`,
`ldap_bind_password`, `webhook_secret`, `openai_api_key`, `anthropic_api_key`.
The generated `bootstrap_admin_password` is never read from an external backend.

- `SECRET_BACKEND=env` reads an environment variable named
  `<SECRET_BACKEND_PREFIX><KEY_UPPER>`. With no prefix: `SMTP_PASSWORD`,
  `IMAP_PASSWORD`, `LDAP_BIND_PASSWORD`, `WEBHOOK_SECRET`, `OPENAI_API_KEY`,
  `ANTHROPIC_API_KEY`. With `SECRET_BACKEND_PREFIX=PW_`: `PW_SMTP_PASSWORD`, etc.
- `SECRET_BACKEND=file` reads `<SECRET_BACKEND_DIR>/<key>`, for example
  `/run/secrets/smtp_password` (trailing newline is trimmed). This matches Docker
  secrets and Kubernetes secret volume mounts, including files written by a Vault
  Agent or the Secrets Store CSI driver.

When an external value exists it overrides the database value; when it is absent
the stored database value is used. Rotating a secret in an external store does not
need this application to re-encrypt anything: update the source and restart (or
reload) the backend so startup settings are reloaded. `POST
/api/settings/secrets/rotate` refuses to generate a new `webhook_secret` while the
external backend supplies it (HTTP 409).

For production, prefer injecting `SECRET_KEY`, `DATABASE_URL`,
`POSTGRES_PASSWORD` and the secret values above from a secret manager (Docker
Swarm secrets, Kubernetes Secrets, HashiCorp Vault, AWS Secrets Manager, Azure Key
Vault, or your platform's environment injection) instead of keeping them in a
plain `.env` file.

### HTTPS

Use a reverse proxy (nginx, Caddy) with Let's Encrypt in front of the frontend on port 9000:

```nginx
server {
    listen 443 ssl;
    server_name workflow.example.com;

    ssl_certificate /etc/letsencrypt/live/workflow.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/workflow.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:9000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

The frontend nginx container already strips the `/api/` prefix and proxies to
`http://backend:8000`, so no separate backend proxy block is needed.

### Firewall

Allow only necessary ports:

```bash
# Allow SSH
ufw allow 22/tcp

# Allow HTTPS
ufw allow 443/tcp

# Block everything else
ufw default deny incoming
ufw enable
```

### Database

- Use strong passwords (`POSTGRES_PASSWORD` is required by the prod compose file)
- Restrict access to backend container only (the prod compose file does not publish 5432)
- Enable SSL for connections
- Regular backups (see [Backups](../administration/backups.md))

### Application

- Set `DEBUG=False` in production
- Use HTTPS-only cookies
- Configure CORS origins (`CORS_ORIGINS`) for your public hostname
- Rate limit API endpoints at the reverse proxy as well (the built-in limiter is per process)

---

## Performance Optimization

### Database

```sql
-- Add indexes for common queries
CREATE INDEX IF NOT EXISTS idx_workflows_name ON workflows (name);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status);
CREATE INDEX IF NOT EXISTS idx_ci_items_type_id ON configuration_items (type_id);
```

### Backend

- Workers: the production compose command runs
  `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${BACKEND_WORKERS:-1}`
  (`uvicorn[standard]` is already in `backend/requirements.txt`). The scheduler,
  scheduled reports, IMAP monitor and demo seeder have one Postgres advisory-lock
  owner across workers; standbys take over if the owner stops (H5). The
  production override runs Redis and sets `RATE_LIMITER_BACKEND=redis` and
  `REDIS_URL` so rate limits are shared. Workflow runs use a durable database
  queue: each process runs a run-queue worker that claims pending runs with
  `FOR UPDATE SKIP LOCKED`, refreshes `heartbeat_at`, and waits for active runs
  on shutdown (`SHUTDOWN_DRAIN_TIMEOUT_SECONDS`, default 30 s). Set
  `MAX_CONCURRENT_RUNS_PER_WORKFLOW` or `MAX_CONCURRENT_RUNS_PER_TENANT`
  (default 0 = unlimited) to limit concurrent runs. If you run several backend
  hosts, also point `SCHEDULER_JOB_STORE_URL` at PostgreSQL (see below).
- Object storage (optional, off by default): files are stored on local disk
  (`uploads/` and `backend_data/`) unless `STORAGE_BACKEND=s3` is set. With S3,
  new form uploads, task attachments, branding logos and scheduled report
  exports go to the bucket (`S3_BUCKET`, plus `S3_REGION`, `S3_ENDPOINT_URL`,
  `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, optional `S3_PREFIX`;
  `S3_ADDRESSING_STYLE=path` for MinIO). The database stores object keys
  instead of paths. Existing local files are not uploaded automatically: copy
  them into the bucket under the same keys (`form_uploads/`, `branding/`,
  `task_attachments/`, `exports/reports/`) before you switch. Back up the bucket
  with bucket versioning or replication; `scripts/backup.sh` only covers the
  local volumes and the database.
- Connection pooling: each process uses `DB_POOL_SIZE` connections (default 20)
  plus up to `DB_MAX_OVERFLOW` extra connections (default 10). Lower these values
  when many processes share one Postgres `max_connections` limit.
- Scaling with separate roles (optional, off by default): `PROCESS_ROLE` selects
  what a process runs. The default `all` keeps API, run queue worker and scheduler
  owner in one process, so small and medium installs need no change. For larger
  installs, start the `scale` profile
  (`docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile scale up -d`)
  and set `BACKEND_PROCESS_ROLE=api` in `.env`. The `worker` service runs only
  the run queue worker, and the `scheduler` service runs only the scheduler owner.
  Both use the same image (`python -m app.process_roles worker|scheduler`), share
  the database queue and the advisory locks, and take no HTTP port. Add more
  `worker` replicas for run concurrency; each worker uses `RUN_WORKER_MAX_CONCURRENT`
  runs (default 4).
- Per-tenant worker pools (optional): a worker started with `WORKER_TENANT_IDS`
  as a JSON list (for example `[3]`) claims runs only for those tenants. Shared
  workers skip tenants listed in `DEDICATED_WORKER_TENANTS` (JSON list, default
  `[]`), so a large tenant's load cannot fill the shared queue. The
  `docker-compose.prod.yml` file has a `worker-tenant` service behind the
  `tenant-dedicated` profile for this. Leave both empty to keep one shared pool
  for all tenants. A tenant marked dedicated with no running dedicated worker
  waits in the queue.
- Scheduler sharding (optional, off by default): one scheduler process owns all
  tenants by default (`SCHEDULER_SHARD_COUNT=1`). For very heavy cron or
  scheduled-report load, run N `scheduler` services with the same
  `SCHEDULER_SHARD_COUNT=N` and a different `SCHEDULER_SHARD_INDEX` (0..N-1) on
  each. A shard owns tenants where `tenant_id % N == index` for workflow
  schedules and scheduled reports. Each shard has its own APScheduler job-store
  table and its own owner lock, so one active process per shard runs its jobs.
  Global jobs (SLA/date-target monitors, run-history retention, IMAP email
  monitor and demo seed) run on shard 0 only. Schedules and scheduled reports
  are synced from the database every 60 s, so changes made through the API
  process reach the right shard without a restart. Keep the default count 1 for
  small and medium installs.
- Database connection pooler (optional): the `pgbouncer` service behind the
  `pooler` profile sits in front of PostgreSQL (PgBouncer in session mode, safe
  with asyncpg prepared statements). Start it with the profile and set
  `DB_HOST=pgbouncer` (and `DB_PORT=5432`) in `.env`; the backend, worker,
  scheduler and tenant-worker services then connect through it. Tune
  `PGBOUNCER_DEFAULT_POOL_SIZE` (default 50), `PGBOUNCER_MAX_CLIENT_CONN`
  (default 500) and `PGBOUNCER_RESERVE_POOL_SIZE` (default 10). Without the
  pooler, keep `DB_HOST` unset (default `postgres`) and size `DB_POOL_SIZE` /
  `DB_MAX_OVERFLOW` so the total stays below Postgres `max_connections`.
- Live Run Monitor updates (WebSocket): while a run is active, the Run Monitor
  page opens `/api/v1/ws/runs/{run_id}?token=<access-token>` and refreshes the
  run view when the server reports a change in the run or its steps. The
  server watches the run and step rows every `RUN_WS_POLL_SECONDS` (default
  1.0) and must be reached through a WebSocket-capable proxy; the bundled nginx
  and Vite dev proxy support the upgrade. The socket closes when the run
  reaches a terminal status. If the socket is unavailable, the page falls back
  to polling every 3 s (15 s when the socket is connected). The same access
  rules as the run inspector apply; a missing or invalid token closes the
  socket with code 4401.
- Load testing and sizing: run `scripts/load_test.py` against a staging
  deployment to measure run throughput and DB pool use, then tune
  `RUN_WORKER_MAX_CONCURRENT`, worker replicas, `DB_POOL_SIZE` and
  `DB_MAX_OVERFLOW`. See [Load Testing and Sizing](load-testing.md) for the
  script options, a measured example (1 API + 2 workers: 500 runs completed,
  0 errors, about 244 runs/s in the run phase) and sizing guidance.

## High Availability

The application processes are stateless: run several API workers (behind a load
balancer) and several `worker` replicas. The Postgres advisory locks, durable
run queue and shared Redis rate limiter prevent duplicate work and duplicated
limits. The data stores themselves are single points in the bundled compose
file; use the following options for a highly available install:

- **PostgreSQL**: use a managed HA PostgreSQL service or your own HA setup
  (for example Patroni with a proxy/load-balanced endpoint). Point both
  `DATABASE_URL` and `SCHEDULER_JOB_STORE_URL` at the same HA endpoint. The
  compose file does not bundle Postgres replication or failover. `/readiness`
  returns 503 when the database is unreachable, so a load balancer stops
  routing to an instance with a lost connection.
- **Redis**: the shared rate limiter supports Redis Sentinel. Set
  `REDIS_SENTINEL_HOSTS` to comma-separated `host:port` entries (for example
  `sentinel1:26379,sentinel2:26379`) and `REDIS_SENTINEL_MASTER` (default
  `mymaster`); `REDIS_URL` becomes optional, but its username, password and
  database index still apply to the master. Use `REDIS_SENTINEL_PASSWORD` when
  the Sentinel nodes need their own auth. The production check accepts
  Sentinel instead of `REDIS_URL`. The bundled compose Redis is a single
  instance; use Sentinel or a managed Redis endpoint for HA.
- **Object storage**: keep `STORAGE_BACKEND=local` only when all API and worker
  processes share the same `uploads/` and `backend_data/` volumes on one host.
  For multiple hosts, use `STORAGE_BACKEND=s3` with a replicated/versioned
  bucket. Back up the bucket with bucket versioning or replication;
  `scripts/backup.sh` only covers the local volumes and the database.
- **Shared rate limits and sessions**: JWTs are validated without server-side
  session state, so load-balanced API workers need no sticky sessions. All
  workers must share Redis (or Sentinel) for rate limits.
- For more than one backend host, point `SCHEDULER_JOB_STORE_URL` at a shared
  PostgreSQL URL so scheduled jobs run once (the default file-backed store is for a
  single host)
- Cache frequently accessed data (Redis)

### Frontend

- Build for production: `npm run build` (the frontend image runs `npm ci`, using the
  committed `package-lock.json`)
- Enable gzip compression (the bundled nginx config enables it)
- Use CDN for static assets

---

## Monitoring

### Health Checks

The backend exposes `/health` (detailed report, always 200), `/liveness` (process
alive), `/readiness` (returns 503 when the database is unreachable) and `/metrics`
(Prometheus text format). The backend container has a built-in health check against
`/readiness`, so Docker marks it unhealthy when the database is down. The frontend
waits for the backend to become healthy before it starts:

```yaml
services:
  frontend:
    depends_on:
      backend:
        condition: service_healthy
```

The built-in backend check is equivalent to:

```yaml
services:
  backend:
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/readiness')"]
      interval: 30s
      timeout: 10s
      start_period: 5s
      retries: 3
```

### Logging

- Configure the console log level with `LOG_LEVEL` (`DEBUG`, `INFO`, `WARNING`,
  `ERROR`, `CRITICAL`) and the format with `LOG_FORMAT` (`text` or `json`), then let
  the Docker log driver or your platform collect stdout logs.
- The in-memory log viewer (`GET /admin/logs`) is for development; it is per process
  and is lost on restart.
- View logs:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f backend
```

### Tracing

Set `OTEL_TRACING_ENABLED=true` to send workflow run and step spans with
OpenTelemetry. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to your OTLP/HTTP collector
endpoint; when it is empty, spans print to stdout. Tracing is off by default.
See [Monitoring](../administration/monitoring.md#workflow-run-traces-opentelemetry).

### Metrics

`GET /metrics` is not anonymous. Set `METRICS_TOKEN` and configure Prometheus with
`authorization: { credentials: <token> }` (sent as `Authorization: Bearer <token>`),
or scrape it with a logged-in admin/developer access token. Useful dashboards:
- Request latency and error rates
- Workflow step counts and durations (`workflow_steps_total`,
  `workflow_step_duration_seconds`) by step type and status
- Workflow run success/failure rates
- Database query performance
- CPU/memory usage

---

## Backup Strategy

Use the backup script (`scripts/backup.sh`). It dumps the database, archives the
uploads and backend_data volumes, copies `.env` and the compose files, writes
SHA-256 checksums, and prunes old backups. See
[Backups](../administration/backups.md) for details.

```bash
# Daily at 02:00: one verified backup directory per run, retention 30 days
0 2 * * * cd /opt/pythonworkflow && BACKUP_DIR=/backups BACKUP_RETENTION_DAYS=30 scripts/backup.sh >> /var/log/pw-backup.log 2>&1
```

Verify a backup without changing data:

```bash
cd /opt/pythonworkflow && scripts/restore.sh /backups/backup_YYYYMMDD_HHMMSS --check
```

Restore a backup (destructive, replaces the database and uploaded files):

```bash
cd /opt/pythonworkflow && scripts/restore.sh /backups/backup_YYYYMMDD_HHMMSS --yes
```

Also back up `knowledge-base/` separately if you edit it on the host. Copy backups
off the host daily. Run the Restore Verification Checklist in
[Backups](../administration/backups.md) after each test restore.

---

## Updating

### Pull Latest Changes

```bash
git pull origin main
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend alembic upgrade head
```

### Rollback

If an update fails:

```bash
# Verify the backup first
scripts/restore.sh /backups/backup_YYYYMMDD_HHMMSS --check

# Restore database, uploads and backend_data, then restart the stack
scripts/restore.sh /backups/backup_YYYYMMDD_HHMMSS --yes
```

---

## Troubleshooting

### Backend won't start

**Check logs:**
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs backend
```

**Common issues:**
- `POSTGRES_PASSWORD must be set` / `SECRET_KEY must be set` → set them in `.env`
- `SECRET_KEY is empty or still a placeholder` → replace the `CHANGE_ME_...` value
- Database connection failed → Check `DATABASE_URL` and the `postgres` service health
- Migration errors → Run `alembic upgrade head` (also runs automatically on start)
- Port conflicts → Change the frontend port mapping (`9000:80`)

### Frontend 404

**Check:**
- Backend is running
- Proxy configuration is correct (`/api/` is proxied by the bundled `nginx.conf`)
- Frontend build completed successfully

### Slow performance

**Investigate:**
- Database query performance (slow queries log)
- API response times (`/metrics`)
- Resource usage (`docker stats`)

---

## Related Documentation

- [Backup Procedures](../administration/backups.md)
- [Load Testing and Sizing](load-testing.md)
- [Large Run History](large-run-history.md)
- [Monitoring](../administration/monitoring.md)
- [Admin setup / bootstrap password](../administration/user-management.md)
