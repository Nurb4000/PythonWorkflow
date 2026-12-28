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

The production compose override (`docker-compose.prod.yml`):

- requires `SECRET_KEY` and `POSTGRES_PASSWORD` (`${VAR:?message}` fails fast when unset)
- removes the host port mappings for Postgres and the backend (`ports: !reset []`)
- runs the backend from the built image (drops the dev source bind mounts) with
  `alembic upgrade head` and `uvicorn --workers 4` (no `--reload`)
- keeps persistent named volumes for `uploads/` and `backend_data/`

---

## Security Hardening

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

- Run multiple workers: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4`
  (this is the production compose command; `uvicorn[standard]` is already in
  `backend/requirements.txt`, so no extra package is needed)
- Connection pooling is configured in `backend/app/core/database.py` (`pool_size=20`,
  `max_overflow=10`)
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

The backend exposes `/health`, `/liveness` (process alive), `/readiness` (fails when
the database is unreachable) and `/metrics` (Prometheus text format). The backend
container has a built-in health check against `/health`; the compose healthcheck is:

```yaml
services:
  backend:
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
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

### Metrics

Scrape `/metrics` with Prometheus. Useful dashboards:
- Request latency and error rates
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
- [Monitoring](../administration/monitoring.md)
- [Admin setup / bootstrap password](../administration/user-management.md)
