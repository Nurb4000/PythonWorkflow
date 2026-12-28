# Known Issues

Open problems that are known and not fixed yet. Each entry says how to reproduce
the problem, what causes it and how to fix it. Remove an entry when the fix is
merged.

---

## Backend: `alembic upgrade head` fails on an empty database (open)

**Found:** 2026-12-28, during the N16 UI checks. A fresh database cannot be
built with Alembic.

**Check:** create an empty PostgreSQL database and run the migrations:

```bash
docker compose -f docker-compose.yml up -d postgres
docker exec pythonworkflow-postgres-1 psql -U workflow_user -d postgres \
  -c "DROP DATABASE IF EXISTS workflow_db_migcheck" \
  -c "CREATE DATABASE workflow_db_migcheck"
docker run --rm --network pythonworkflow_default -v "$PWD/backend:/app" \
  -e DATABASE_URL="postgresql+asyncpg://workflow_user:workflow_password@postgres:5432/workflow_db_migcheck" \
  -e SECRET_KEY=uicheck-secret-key -e PYTHONPATH=/app pythonworkflow-backend:latest \
  sh -c 'cd /app && alembic upgrade head'
```

**Result:**

```
INFO  [alembic.runtime.migration] Running upgrade r8s9t0u1v2w3 -> m9n0o1p2q3r4,
      add tenant_id to notifications table (Feature-Plan §3.1 / gap 3.7, part 3)
sqlalchemy.exc.ProgrammingError: (asyncpg.exceptions.UndefinedTableError)
relation "notifications" does not exist
[SQL: ALTER TABLE notifications ADD COLUMN tenant_id INTEGER]
```

**Cause:** the migration chain starts after the base schema. No Alembic
revision creates the `notifications` table (or the other base tables); they
exist only when `Base.metadata.create_all` runs in development. Migration
`m9n0o1p2q3r4_add_tenant_id_to_notifications.py` therefore fails on any empty
database. Every real deployment that uses `alembic upgrade head` (including
`docker-compose.prod.yml`) is affected.

**Fix:** add a baseline migration that creates the full base schema before the
first incremental revision (or make the earliest migration create the missing
tables), then make sure `m9n0o1p2q3r4` chains after it. Add a test that runs
`alembic upgrade head` on an empty database. This also closes the migration
part of T4.6/N8.

**Impact:** fresh installs and production migrations. Existing databases that
were created with `create_all` and stamped are not affected.
