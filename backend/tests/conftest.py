"""Shared PostgreSQL setup for the backend test suite.

SQLite is no longer used anywhere: every test runs against a dedicated
PostgreSQL database so test behavior matches production exactly.

- Target database defaults to workflow_db_test on the docker-compose
  Postgres; override with TEST_DATABASE_URL when running outside Docker
  (e.g. host localhost instead of the postgres service name).
- The database is created automatically if missing.
- Each test gets a pristine schema: public schema is dropped/recreated
  before metadata.create_all, which also clears any stray DB views left
  by SQLView tests.
"""
import os
import socket
import asyncio

# Point the app's DB connection at the isolated test database *before* any app
# module is imported. app.core.config reads DATABASE_URL via pydantic Settings,
# and app.core.database builds async_session_factory from it at import time.
# Without this, services that open their own sessions (e.g. load_ldap_overrides)
# read from the production DATABASE_URL while fixtures write to TEST_DATABASE_URL,
# so persisted overrides never surface and DB-backed tests see empty data.
def _resolve_test_database_url() -> str:
    """Return the test database URL to point the suite at.

    Honors an explicit ``TEST_DATABASE_URL`` (CI / docker). Otherwise defaults to
    the compose ``postgres`` service, but falls back to ``127.0.0.1`` when that
    host name does not resolve -- i.e. running the suite directly on a host/VM
    outside the compose network, where Postgres listens on loopback.
    """
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    default = "postgresql+asyncpg://workflow_user:workflow_password@postgres:5432/workflow_db_test"
    try:
        socket.gethostbyname("postgres")
        return default
    except socket.gaierror:
        return default.replace("@postgres:", "@127.0.0.1:")


_TEST_DATABASE_URL = _resolve_test_database_url()
os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
# config.py validates SECRET_KEY at import time; pin a test default so the suite is
# self-contained and does not depend on an externally exported secret (same pattern
# used by test_readme_consistency.py). A non-default value clears the validation.
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-ci")

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base


TEST_DATABASE_URL = os.environ["DATABASE_URL"]


@pytest_asyncio.fixture(autouse=True)
async def _dispose_shared_engine_pool():
    """Clear the app-wide engine pool after every test.

    Services that open their own sessions (LDAP/SMTP overrides, webhook
    execution logging in M4, ...) share ``app.core.database.async_session_factory``.
    pytest-asyncio creates a fresh event loop per test, so cached connections
    from an earlier test can be bound to a closed loop and fail with
    "Future ... attached to a different loop". Disposing after each test keeps
    that shared pool empty between loops without changing production behavior.
    """
    from app.core.database import engine as app_engine

    yield
    await app_engine.dispose()


@pytest.fixture(autouse=True)
def _reset_rate_limiter_state():
    """Isolate each test from the module-global per-IP API rate limiter.

    ``require_api_rate_limit`` (M5) keeps its sliding-window buckets in a single
    process-wide ``RateLimiter`` keyed by client IP. Every TestClient request
    comes from 127.0.0.1, so without resetting between tests those buckets would
    accumulate across the suite and later requests to rate-limited routers
    (/ai/*, /data-query/*, /data-export/*) could spuriously 429. Reset before and
    after each test so limiter state never leaks between tests.
    """
    from app.services.rate_limiter import api_rate_limiter

    api_rate_limiter.reset_all()
    from app.api.auth import reset_password_reset_rate_limit_state

    reset_password_reset_rate_limit_state()
    yield
    api_rate_limiter.reset_all()
    reset_password_reset_rate_limit_state()


@pytest.fixture(autouse=True)
def _reset_scheduler_singleton():
    """Isolate each test from the module-global ``scheduler_service`` singleton.

    ``SchedulerService.scheduler`` is an ``AsyncIOScheduler`` that captures the
    running event loop at ``start()``; its ``shutdown()`` does not clear the
    class-level ``_eventloop`` attribute, so a loop closed by one test leaks into
    the next (pytest-asyncio gives every async test its own loop). Later
    ``add_job`` calls on that stale scheduler raise
    ``RuntimeError: Event loop is closed`` -- surfaced as HTTP 400 from
    ``api.scheduled_reports._register_job``. Reset to a fresh, stopped scheduler
    before each test so no closed loop carries over. Production is unaffected:
    the scheduler starts once at app boot, never across per-test loops.
    """
    from app.services.scheduler import scheduler_service

    try:
        if scheduler_service.scheduler.running:
            scheduler_service.scheduler.shutdown(wait=False)
    except Exception:  # noqa: BLE001 - scheduler may hold a closed loop
        pass
    # Build the scheduler through the same factory production uses so tests exercise
    # the persistent job store path, but pin it to an isolated in-memory SQLite store
    # (StaticPool => one shared connection) so each test starts with an empty store
    # and nothing leaks across tests.
    scheduler_service.scheduler = scheduler_service._build_scheduler("sqlite:///:memory:")
    scheduler_service._initialized = False
    scheduler_service.db_session_factory = None


async def _create_database_if_missing() -> None:
    """Create the test database using the maintenance 'postgres' DB."""
    dbname = TEST_DATABASE_URL.rsplit("/", 1)[1]
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            exists = await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": dbname},
            )
            if exists.scalar() is None:
                await conn.execute(text(f'CREATE DATABASE "{dbname}"'))
    finally:
        await engine.dispose()


@pytest_asyncio.fixture()
async def db_engine():
    """Fresh-schema PostgreSQL engine handed to each test."""
    import app.models  # noqa: F401 -- register all models on Base.metadata

    await _create_database_if_missing()
    engine = create_async_engine(TEST_DATABASE_URL)

    @event.listens_for(engine.sync_engine, "connect")
    def _set_statement_timeout(dbapi_connection, connection_record):
        # Guard against a statement that waits on a lock (e.g. a lingering
        # orphan) turning into an indefinite hang: fail fast after 30s instead.
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SET statement_timeout = 30000")
        finally:
            cursor.close()

    try:
        await _reset_public_schema(engine)
        yield engine
    finally:
        await engine.dispose()


async def _reset_public_schema(engine):
    """Drop and recreate the public schema, tolerating lingering orphans.

    Orphaned asyncpg connections from a previously SIGTERM'd pytest run can stay
    "idle in transaction" and hold locks on the public schema, so a plain
    ``DROP SCHEMA public CASCADE`` deadlocks waiting on them. Terminate the other
    sessions first and retry a few times so the reset proceeds deterministically
    even under that race.
    """
    db_name = TEST_DATABASE_URL.rsplit("/", 1)[1]
    last_err = None
    for _ in range(5):
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": db_name},
                )
                await conn.execute(text("DROP SCHEMA public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
                await conn.run_sync(Base.metadata.create_all)
            return
        except Exception as err:  # noqa: BLE001 -- surfaced via the raise below
            last_err = err
        await asyncio.sleep(0.5)
    raise RuntimeError(f"failed to reset test schema after retries: {last_err!r}")


@pytest_asyncio.fixture()
async def db_session(db_engine):
    """Async database session for tests that need a session (not just an engine).

    Provides a transactional session that is rolled back after each test,
    so the schema remains pristine for the next test.
    """
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
