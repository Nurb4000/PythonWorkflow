"""
Instant Workflow - Main Application
"""
import asyncio
import json
import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import (
    admin,
    ai,
    audit,
    auth,
    bulk_operations,
    cmdb,
    credentials,
    data_export,
    data_fields,
    data_query,
    date_targets,
    email_templates,
    field_library,
    forms,
    knowledge_base,
    ldap,
    lookup,
    marketplace,
    notifications,
    oidc,
    portal,
    portfolio,
    privacy,
    report_dashboards,
    reports,
    role_permissions,
    roles,
    saml,
    scheduled_reports,
    search,
    services,
    sql_views,
    system_settings,
    task_escalation_rules,
    tasks,
    tenancy,
    webhook_logs,
    webhooks,
    where_used,
    workflow_import_export,
    workflow_runs,
    workflow_testing,
    workflows,
)
from app.core.api_versioning import (
    API_PREFIX,
    API_VERSION,
    LEGACY_SUNSET,
    apply_api_version_headers,
)
from app.core.config import settings, validate_startup_config
from app.core.database import async_session_factory, close_db, engine, get_db, init_db
from app.middleware.active_tenant import ActiveTenantMiddleware
from app.services.rate_limiter import require_api_rate_limit, require_export_rate_limit
from app.services.scheduler import scheduler_service


# E2 / N11: Configure logging — stdout with a configurable level (LOG_LEVEL) and
# JSON format for production (LOG_FORMAT=json), text for development.
def _configure_logging() -> None:
    """Set up root logger (stdout) with the level and formatter from settings."""
    import sys

    level = getattr(logging, settings.log_level, logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Remove existing stream handlers to avoid duplicates on reload, but keep the
    # admin log viewer's in-memory capture handler attached (it is registered when
    # app.api.admin is imported).
    for handler in root_logger.handlers[:]:
        if handler.__class__.__name__ == "LogCaptureHandler":
            continue
        root_logger.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)

    if settings.log_format == "json":
        from pythonjsonlogger import jsonlogger
        formatter = jsonlogger.JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s %(filename)s %(lineno)d",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
    else:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    handler.setFormatter(formatter)
    root_logger.addHandler(handler)


_configure_logging()
logger = logging.getLogger(__name__)

DEMO_METADATA = {
    "hello-world.xml": {
        "name": "Hello World",
        "description": "A simple linear workflow that fetches a random cat fact via API, displays it in a report, and sends an email notification. Great for testing import/export.",
        "category": "General",
        "tags": ["demo", "api", "report", "email", "getting-started"],
    },
    "expense-approval.xml": {
        "name": "Expense Approval",
        "description": "A complete expense approval process with form submission, manager approval, branching logic, and database updates.",
        "category": "Approvals & Tasks",
        "tags": ["demo", "approval", "form", "branching"],
    },
    "data-report.xml": {
        "name": "Data Report",
        "description": "SQL query to report node to scheduled email delivery. Demonstrates data pipeline patterns.",
        "category": "Reporting",
        "tags": ["demo", "report", "sql", "scheduled"],
    },
    "form-collection.xml": {
        "name": "Form Collection",
        "description": "Form submission followed by human review and conditional database update. Shows form-to-task workflows.",
        "category": "Onboarding",
        "tags": ["demo", "form", "human-task", "conditional"],
    },
    "scheduled-cleanup.xml": {
        "name": "Scheduled Cleanup",
        "description": "Weekly cron trigger that queries old data, generates a report, and emails a summary. Maintenance workflow pattern.",
        "category": "Schedules & Maintenance",
        "tags": ["demo", "scheduled", "cleanup", "maintenance"],
    },
    "4-column-demo.xml": {
        "name": "4 Column Demo",
        "description": "Demonstrates a 4-column entry form with Info Text labels. Submitter fills the intake form in the portal; data passes through and pre-fills the staff review task.",
        "category": "Forms & Tasks",
        "tags": ["demo", "form", "4-column", "review", "pass-through"],
    },
    "incident-management.xml": {
        "name": "Incident Management",
        "description": "Production-ready ITSM incident workflow: triage, priority assessment, team routing, optional QC verification with re-triage loop, and resolution notification. Also a documented learning reference.",
        "category": "IT Operations",
        "tags": ["itsm", "itil", "incident", "triage", "sla", "reference"],
    },
    "change-management.xml": {
        "name": "Change Management",
        "description": "Production-ready ITSM change workflow: change-type routing, manager/supervisor/CAB approval gates, calendar date target, implementation, post-implementation review, and outcome notifications. Also a documented learning reference.",
        "category": "IT Operations",
        "tags": ["itsm", "itil", "change", "approval", "cab", "reference"],
    },
    "problem-management.xml": {
        "name": "Problem Management",
        "description": "Production-ready ITSM problem workflow: triage, investigation routing, root-cause analysis, change handoff, verification loop, known error record, and closure notification. Also a documented learning reference.",
        "category": "IT Operations",
        "tags": ["itsm", "itil", "problem", "root-cause", "known-error", "reference"],
    },
    "service-request-fulfilment.xml": {
        "name": "Service Request Fulfilment",
        "description": "Production-ready ITSM service request workflow: Service Desk review, conditional manager approval, fulfilment team routing, delivery confirmation loop, and requester notifications. Also a documented learning reference.",
        "category": "IT Operations",
        "tags": ["itsm", "itil", "service-request", "fulfilment", "approval", "reference"],
    },
    "project-intake-management.xml": {
        "name": "Project Intake and Management",
        "description": "Production-ready non-ITSM project workflow: PMO intake review, tiered sponsor/finance/portfolio approvals, project planning, date target, delivery, business acceptance with one rework cycle, closure and lessons learned, and outcome notifications. Also a documented learning reference.",
        "category": "Business Operations",
        "tags": ["project", "intake", "portfolio", "approval", "delivery", "governance", "reference"],
    },
    "vendor-onboarding-risk-review.xml": {
        "name": "Vendor Onboarding and Risk Review",
        "description": "Production-ready vendor onboarding workflow: procurement intake, risk assessment, high-risk security and legal approvals, finance review by contract value, contract renewal date targets, vendor activation verification loop, and outcome notifications.",
        "category": "Business Operations",
        "tags": ["vendor", "onboarding", "risk", "procurement", "approval", "reference"],
    },
    "employee-onboarding-offboarding.xml": {
        "name": "Employee Onboarding and Offboarding",
        "description": "Production-ready employee lifecycle workflow: HR review, onboarding and offboarding branches, manager checklists, IT provisioning and access removal, asset recovery, date targets, and completion notifications.",
        "category": "Human Resources",
        "tags": ["employee", "onboarding", "offboarding", "hr", "provisioning", "reference"],
    },
    "access-request-review.xml": {
        "name": "Access Request and Review",
        "description": "Production-ready access workflow: intake review, manager and application owner approvals, privileged security review, provisioning or removal, periodic access review, expiry date targets, and outcome notifications.",
        "category": "IT Operations",
        "tags": ["access", "identity", "review", "approval", "security", "reference"],
    },
    "contract-legal-review.xml": {
        "name": "Contract and Legal Review",
        "description": "Production-ready contract workflow: procurement intake, legal review with bounded rework loop, value-based finance and executive approval, signature execution, contract expiry date targets, archive, and outcome notifications.",
        "category": "Legal & Compliance",
        "tags": ["contract", "legal", "review", "approval", "rework", "reference"],
    },
    "privacy-request-dsar.xml": {
        "name": "Privacy Request Handling",
        "description": "Production-ready privacy request workflow: intake verification, response deadline date targets, data search, legal review, response preparation, data action, response delivery, archive, and outcome notifications.",
        "category": "Legal & Compliance",
        "tags": ["privacy", "dsar", "data", "legal", "deadline", "reference"],
    },
    "procurement-purchase-request.xml": {
        "name": "Procurement Purchase Request",
        "description": "Production-ready purchase workflow: procurement review with bounded revision loop, amount-based manager and finance approvals, purchase order, delivery date targets, goods receipt and invoice matching loops, closure, and exception notifications.",
        "category": "Business Operations",
        "tags": ["procurement", "purchase", "approval", "invoice", "receiving", "reference"],
    },
}

_demo_seeded = False


async def _check_migrations() -> None:
    """Warn at startup if the DB is behind the alembic head (E3 / I7).

    I7 fix: previously referenced an undefined ``engine`` name, which raised a
    NameError that was silently swallowed by the bare ``except`` — so the check
    never actually ran. ``engine`` is now imported from ``app.core.database``
    and the connection is awaited properly.
    """
    try:
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        alembic_cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        script = ScriptDirectory.from_config(alembic_cfg)
        head_revision = script.get_current_head()

        async with engine.connect() as conn:
            # MigrationContext requires a synchronous connection; run_sync hands
            # us the underlying sync DBAPI-backed connection and expects a
            # synchronous callable that returns the revision string.
            def _configure(sync_conn):
                context = MigrationContext.configure(sync_conn)
                return context.get_current_revision()

            current_revision = await conn.run_sync(_configure)

        if current_revision and current_revision != head_revision:
            logger.warning(
                f"Database migration behind: current={current_revision}, "
                f"head={head_revision}. Run 'alembic upgrade head'."
            )
        elif not current_revision:
            logger.info("No Alembic revision found in database (may be fresh install).")
    except Exception as e:
        logger.warning(f"Migration check skipped: {e}")


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    """Initialize database and scheduler on startup; cleanup on shutdown."""
    # Fail fast in production when required settings are missing or unsafe.
    validate_startup_config()
    # Optional OpenTelemetry run/step tracing (OTEL_TRACING_ENABLED=true).
    from app.services.tracing import configure_tracing, shutdown_tracing
    configure_tracing()
    try:
        await init_db()
    except Exception:
        logger.exception("Database initialization failed at startup; check /readiness")
    await create_default_admin()
    from app.services.email_service import load_smtp_overrides
    await load_smtp_overrides()
    # N2: re-apply DB-persisted AI/LLM settings at startup so admin edits
    # (provider, models, base URLs, API keys) survive restarts instead of
    # resetting to env defaults.
    from app.api.system_settings import load_ai_overrides
    await load_ai_overrides()
    # G4: re-apply DB-persisted notification channel config + routing at startup
    # so admin edits (Slack/webhook URLs, per-type channel routing) survive restarts.
    from app.services.notification_service import apply_routing, load_channel_overrides
    await load_channel_overrides()
    try:
        async with async_session_factory() as db:
            await apply_routing(db)
    except Exception:
        logger.exception("Could not load notification routing at startup; using defaults")
    # N14: re-apply DB-persisted webhook retry policies + payload redaction config.
    from app.services.webhook_ops_service import load_webhook_ops_config
    await load_webhook_ops_config()
    # M9 fix: re-apply DB-persisted LDAP config (incl. bind password) at startup
    # so admin edits survive restarts instead of resetting to env defaults.
    from app.services.ldap_service import load_ldap_overrides
    await load_ldap_overrides()
    # T3.4: re-apply DB-persisted OIDC SSO settings (incl. encrypted client secret).
    from app.services.oidc_service import load_oidc_overrides
    await load_oidc_overrides()
    # T3.4: re-apply DB-persisted SAML SSO settings.
    from app.services.saml_service import load_saml_overrides
    await load_saml_overrides()
    # T5.1: seed the in-memory maintenance/read-only flag from persisted settings so
    # an operator's read-only window survives restarts.
    from app.services.maintenance_mode import load_maintenance_mode
    try:
        async with async_session_factory() as db:
            await load_maintenance_mode(db)
    except Exception:
        logger.exception("Could not load maintenance mode at startup")
    from app.services.sql_view_service import sql_view_service
    try:
        async with async_session_factory() as db:
            await sql_view_service.sync_views(db)
    except Exception:
        logger.exception("Could not sync SQL views at startup")
    # H5: exactly one worker owns the scheduler, scheduled reports, IMAP email
    # monitor and marketplace demo seed. A Postgres advisory lock elects the
    # owner; standbys take over if the owner exits or loses its lock. Before,
    # every uvicorn worker ran all of these and duplicated runs/emails/seeds.
    from app.services.scheduler_leader import scheduler_leader

    async def _start_background_owner() -> None:
        await scheduler_service.initialize(async_session_factory)
        # T2.1: register cron jobs for every enabled scheduled report now that the
        # scheduler is up (mirrors workflow schedules loaded in initialize()).
        from app.api.scheduled_reports import register_all_schedules
        async with async_session_factory() as db:
            await register_all_schedules(db)
        await scheduler_service.start_email_monitor()
        asyncio.create_task(seed_marketplace_demos())

    def _stop_background_owner() -> None:
        try:
            scheduler_service.stop()
        except Exception:
            logger.exception("Failed to stop scheduler after losing ownership")

    scheduler_leader.configure(
        on_become_owner=_start_background_owner,
        on_lose_owner=_stop_background_owner,
    )
    if await scheduler_leader.start():
        logger.info("This worker owns the scheduler, email monitor and demo seed")
    else:
        logger.info("Another worker owns background jobs; this worker is standing by")
    # E3/I7: Check migration version at startup (actually runs now)
    await _check_migrations()
    # Engine findings 1/2: runs left in running/pending by a crashed or
    # restarted worker are marked failed so they can be replayed or re-run.
    try:
        from app.services.workflow_engine import workflow_engine
        recovered = await workflow_engine.recover_orphaned_runs()
        if recovered:
            logger.warning(
                "Marked %d interrupted workflow run(s) as failed after restart",
                recovered,
            )
    except Exception:
        logger.exception("Failed to recover orphaned workflow runs at startup")
    # Durable run queue: each API/worker process polls pending runs and claims
    # them with FOR UPDATE SKIP LOCKED. Runs stay durable in the database, so a
    # restart or a crash does not lose queued work.
    from app.services.run_worker import run_worker
    if settings.run_queue_enabled:
        try:
            await run_worker.start()
            logger.info("Run queue worker started (id=%s)", run_worker.worker_id)
        except Exception:
            logger.exception("Failed to start the run queue worker")
    logger.info("Application started")
    yield
    # Graceful shutdown: stop claiming new runs, wait for active runs up to the
    # configured drain timeout, then cancel leftovers (marked failed so they can
    # be replayed after restart).
    try:
        await run_worker.stop()
    except Exception:
        logger.exception("Failed to stop the run queue worker")
    try:
        from app.services.workflow_engine import workflow_engine
        drained = await workflow_engine.drain_running_runs(
            timeout=float(settings.shutdown_drain_timeout_seconds)
        )
        if drained["cancelled"]:
            logger.warning(
                "Shutdown drain timeout: cancelled %d run(s) and marked them failed",
                drained["cancelled"],
            )
        elif drained["waited"]:
            logger.info("Shutdown drain finished %d run(s)", drained["waited"])
    except Exception:
        logger.exception("Failed to drain running workflow runs at shutdown")
    await scheduler_leader.stop()
    scheduler_service.stop()
    shutdown_tracing()
    await close_db()
    logger.info("Application stopped")


app = FastAPI(
    lifespan=lifespan,
    title="Instant Workflow",
    description="Web-based workflow management with AI-generated steps",
    version="0.1.0"
)

# FastAPI (<=0.163) leaks the ASGI `receive`/`send` callables into the OpenAPI schema
# for any endpoint that injects `request: Request`; pydantic 2.14 cannot build a JSON
# schema for those and raises `PydanticInvalidForJsonSchema`, which makes
# `/openapi.json` return 500 and breaks Swagger UI. Tolerate callable schemas here so
# the spec still generates, then drop the resulting placeholder parameters (they carry
# no request data worth documenting). Workaround added during the Docker e2e pass.
from pydantic.json_schema import GenerateJsonSchema as _GenerateJsonSchema  # noqa: E402

_app_openapi = app.openapi
_CALLABLE_MARKER = {"type": "string", "x-openapi-callable": True}


def _openapi_tolerant_callables():
    _original = _GenerateJsonSchema.handle_invalid_for_json_schema

    def _patched(self, schema, error_info):
        if "Callable" in str(error_info):
            return dict(_CALLABLE_MARKER)
        return _original(self, schema, error_info)

    _GenerateJsonSchema.handle_invalid_for_json_schema = _patched
    try:
        spec = _app_openapi()
    finally:
        _GenerateJsonSchema.handle_invalid_for_json_schema = _original

    # Remove the placeholder parameters (e.g. login's ASGI receive/send) so the docs
    # only show real request fields.
    for _path, _ops in spec.get("paths", {}).items():
        for _method, _op in _ops.items():
            if not isinstance(_op, dict):
                continue
            _ops[_method]["parameters"] = [
                p for p in _op.get("parameters", [])
                if not (isinstance(p.get("schema"), dict)
                        and p["schema"].get("x-openapi-callable"))
            ]
    return spec


app.openapi = _openapi_tolerant_callables

# Multi-tenant switching: read X-Tenant-Id first (outermost) so get_current_user can
# resolve the active tenant for every request. Runs before CORS/GZip/routing.
app.add_middleware(ActiveTenantMiddleware)

# N4 fix: recover the real client IP from proxy headers before anything keys on it.
# Registered outermost so `request.client` (and thus the per-client rate limiter) sees
# the true source behind the bundled nginx, not the nginx container IP. Only trusted
# proxies (see settings.trusted_proxies) may supply X-Forwarded-For / X-Real-IP.
from app.services.rate_limiter import ProxyHeadersMiddleware  # noqa: E402

app.add_middleware(ProxyHeadersMiddleware)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Webhook-Secret", "X-Api-Key", "X-Tenant-Id", "X-Request-ID"],
    # N5: X-Tenant-Id (sent by the frontend on every request for tenant switching) and
    # X-Request-ID (echoed on every response for distributed tracing) were missing from
    # allow_headers, so cross-origin preflight (OPTIONS) failed for them.
    # M8/F3: let browser clients read request-level AI provider attribution and
    # API version/deprecation response headers.
    expose_headers=["X-AI-Provider", "X-API-Version", "Deprecation", "Sunset", "Link"],
)

# E1: Request ID tracing — attach unique ID to every request
@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    apply_api_version_headers(response, request.url.path, request.url.query)
    # Basic browser security headers for every response (second review security
    # item). nginx sets the same headers for the SPA; this also covers direct
    # API access and the dev server.
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response

# E5: GZip compression for API responses
app.add_middleware(GZipMiddleware, minimum_size=1024)

# T5.1: read-only enforcement. Registered before metrics so a 503 from maintenance mode
# is still counted; bypasses health probes and the management endpoint so orchestrators
# keep the instance healthy and admins can toggle the mode back off.
from app.middleware.maintenance import MaintenanceMiddleware  # noqa: E402

app.add_middleware(
    MaintenanceMiddleware,
    bypass_paths=["/liveness", "/readiness", "/settings/maintenance"],
)

# T3.1: Observability — capture request metrics for every HTTP request. Added last so it
# wraps the full chain and observes final status codes (including those set by later
# middleware / route handlers). Dependency-free; see app/services/metrics.py.
from app.services.metrics import MetricsMiddleware, metrics_registry  # noqa: E402

app.add_middleware(MetricsMiddleware)

def _include_api_routers(target, prefix: str = "", include_in_schema: bool = True) -> None:
    """Mount every API router under *prefix*.

    Called once with ``/api/v1`` (the documented stable API, included in the
    OpenAPI schema) and once with no prefix (deprecated legacy aliases, hidden
    from the schema). Nginx/Vite keep the public ``/api/v1`` prefix and strip
    only the old ``/api`` prefix before forwarding to these backend paths.
    """
    def path(value: str) -> str:
        return f"{prefix}{value}" if prefix else value

    target.include_router(workflows.router, prefix=path("/workflows"), tags=["workflows"], include_in_schema=include_in_schema)
    target.include_router(workflow_testing.router, prefix=path("/workflows"), tags=["workflow-testing"], include_in_schema=include_in_schema)
    target.include_router(workflow_runs.router, prefix=path("/workflows/{workflow_id}/runs"), tags=["workflow-runs"], include_in_schema=include_in_schema)
    target.include_router(workflow_runs.runs_router, prefix=prefix, tags=["workflow-runs"], include_in_schema=include_in_schema)
    target.include_router(admin.router, prefix=path("/admin"), tags=["admin"], include_in_schema=include_in_schema)
    target.include_router(webhook_logs.router, prefix=path("/admin"), tags=["admin"], include_in_schema=include_in_schema)
    # M5 fix: per-IP rate limiting on the spend-exposed AI routes (in addition to the
    # existing per-user AI cost throttle). Bounds request frequency per source IP.
    target.include_router(
        ai.router,
        prefix=prefix,
        tags=["ai"],
        dependencies=[Depends(require_api_rate_limit)],
        include_in_schema=include_in_schema,
    )
    target.include_router(knowledge_base.router, prefix=prefix, tags=["knowledge-base"], include_in_schema=include_in_schema)
    target.include_router(auth.router, prefix=prefix, include_in_schema=include_in_schema)
    target.include_router(portal.router, prefix=prefix, include_in_schema=include_in_schema)
    target.include_router(forms.router, prefix=prefix, tags=["forms"], include_in_schema=include_in_schema)
    target.include_router(system_settings.router, prefix=prefix, tags=["system-settings"], include_in_schema=include_in_schema)
    target.include_router(tasks.router, prefix=prefix, tags=["tasks"], include_in_schema=include_in_schema)
    target.include_router(task_escalation_rules.router, prefix=prefix, tags=["task-escalation-rules"], include_in_schema=include_in_schema)
    target.include_router(notifications.router, prefix=prefix, tags=["notifications"], include_in_schema=include_in_schema)
    target.include_router(tenancy.router, prefix=path("/tenants"), tags=["tenants"], include_in_schema=include_in_schema)
    target.include_router(webhooks.router, prefix=prefix, tags=["webhooks"], include_in_schema=include_in_schema)
    if not prefix:
        # Hidden compatibility alias for the pre-versioning /api/trigger path.
        target.include_router(webhooks.legacy_router, include_in_schema=False)
    target.include_router(data_fields.router, prefix=path("/data-fields"), tags=["data-fields"], include_in_schema=include_in_schema)
    # M5 fix: per-IP rate limiting on the unbounded data-query endpoints (DoS guard).
    target.include_router(
        data_query.router,
        prefix=path("/data-query"),
        tags=["data-query"],
        dependencies=[Depends(require_api_rate_limit)],
        include_in_schema=include_in_schema,
    )
    # M5 fix: per-IP rate limiting on the unbounded data-export endpoints (DoS guard
    # against table dumps). G7: the export-specific dependency also emits a deduped
    # admin alert when the throttle fires.
    target.include_router(
        data_export.router,
        prefix=path("/data-export"),
        tags=["data-export"],
        dependencies=[Depends(require_export_rate_limit)],
        include_in_schema=include_in_schema,
    )
    target.include_router(sql_views.router, prefix=path("/sql-views"), tags=["sql-views"], include_in_schema=include_in_schema)
    target.include_router(workflow_import_export.router, prefix=path("/workflows"), tags=["workflow-import-export"], include_in_schema=include_in_schema)
    target.include_router(marketplace.router, prefix=path("/marketplace"), tags=["marketplace"], include_in_schema=include_in_schema)
    target.include_router(cmdb.router, prefix=path("/cmdb"), tags=["cmdb"], include_in_schema=include_in_schema)
    target.include_router(services.router, prefix=path("/services"), tags=["services"], include_in_schema=include_in_schema)
    target.include_router(date_targets.router, prefix=path("/date-targets"), tags=["date-targets"], include_in_schema=include_in_schema)
    target.include_router(portfolio.router, prefix=path("/portfolio"), tags=["portfolio"], include_in_schema=include_in_schema)
    target.include_router(email_templates.router, prefix=path(""), tags=["email-templates"], include_in_schema=include_in_schema)
    target.include_router(field_library.router, prefix=prefix, tags=["field-library"], include_in_schema=include_in_schema)
    target.include_router(credentials.router, prefix=prefix, tags=["credentials"], include_in_schema=include_in_schema)
    target.include_router(search.router, prefix=prefix, tags=["search"], include_in_schema=include_in_schema)
    target.include_router(bulk_operations.router, prefix=prefix, tags=["bulk-operations"], include_in_schema=include_in_schema)
    # Mounted before reports.router so /reports/dashboards is not captured by
    # the generic /reports/{report_id} route.
    target.include_router(report_dashboards.router, prefix=prefix, tags=["report-dashboards"], include_in_schema=include_in_schema)
    target.include_router(reports.router, prefix=prefix, tags=["reports"], include_in_schema=include_in_schema)
    target.include_router(scheduled_reports.router, prefix=prefix, tags=["scheduled-reports"], include_in_schema=include_in_schema)
    target.include_router(ldap.router, prefix=prefix, tags=["ldap"], include_in_schema=include_in_schema)
    target.include_router(oidc.router, prefix=prefix, tags=["oidc"], include_in_schema=include_in_schema)
    target.include_router(saml.router, prefix=prefix, tags=["saml"], include_in_schema=include_in_schema)
    target.include_router(lookup.router, prefix=prefix, tags=["lookup"], include_in_schema=include_in_schema)
    target.include_router(roles.router, prefix=prefix, tags=["roles"], include_in_schema=include_in_schema)
    target.include_router(where_used.router, prefix=prefix, tags=["where-used"], include_in_schema=include_in_schema)
    target.include_router(audit.router, prefix=prefix, tags=["audit"], include_in_schema=include_in_schema)
    target.include_router(role_permissions.router, prefix=prefix, tags=["role-permissions"], include_in_schema=include_in_schema)
    target.include_router(privacy.router, prefix=path("/privacy"), tags=["privacy"], include_in_schema=include_in_schema)


# Current stable API under /api/v1, plus deprecated unversioned aliases.
_include_api_routers(app, API_PREFIX, include_in_schema=True)
_include_api_routers(app, "", include_in_schema=False)


async def create_default_admin():
    """Create default admin user if none exists.

    H3 fix: uses a high-entropy random password instead of the weak "admin123".
    The password is logged once (masked) so the operator can retrieve it.

    Findings #7 fix: in addition to the masked log line, the plaintext bootstrap
    password is persisted encrypted-at-rest in ``system_settings``
    (``bootstrap_admin_password``) so the operator can still retrieve it if the
    startup log was never captured/retained (otherwise a lost log = permanent
    lock-out). Retrieve it later with ``scripts/setup_admin.py --show``.
    """
    try:
        async with async_session_factory() as db:
            from sqlalchemy import select

            from app.models.auth import User

            stmt = select(User)
            result = await db.execute(stmt)
            users = result.scalars().all()

            if not users:
                # No users exist, create default admin
                import secrets

                from app.api.system_settings import set_setting
                from app.services.auth_service import AuthService, pwd_context

                # Multi-tenancy (§3.1): the first user must belong to a tenant.
                tenant_id = await AuthService._resolve_default_tenant_id(db)

                # H3: high-entropy random password (24-char URL-safe token)
                bootstrap_password = secrets.token_urlsafe(18)  # ~128 bits of entropy

                admin = User(
                    username="admin",
                    email="admin@example.com",
                    password_hash=pwd_context.hash(bootstrap_password),
                    full_name="Administrator",
                    role="admin",
                    is_active=True,
                    is_verified=True,
                    custom_data={"bootstrap": True},
                    tenant_id=tenant_id,
                )
                db.add(admin)
                await db.commit()
                # Findings #7 fix: persist the plaintext bootstrap password
                # encrypted-at-rest so it survives a lost/unretained startup log.
                # set_setting encrypts keys in SECRET_SETTING_KEYS (Fernet, keyed off
                # SECRET_KEY); read back via decrypt_secret(get_setting(...)).
                await set_setting(db, "bootstrap_admin_password", bootstrap_password)
                # L4 fix: mask the password in logs (show first 4 + last 4 chars)
                masked = f"{bootstrap_password[:4]}****{bootstrap_password[-4:]}"
                logger.info(
                    "Created default admin user (username: admin, password: %s). "
                    "Change it immediately via PUT /auth/users/{id}. "
                    "If this log is not retained, retrieve the password with "
                    "'python scripts/setup_admin.py --show'.",
                    masked,
                )
            else:
                logger.info(f"Found {len(users)} existing user(s), skipping admin creation")
    except Exception as e:
        logger.error(f"Failed to create default admin: {str(e)}")


async def seed_marketplace_demos():
    """Seed demo marketplace items on startup (idempotent)"""
    global _demo_seeded
    if _demo_seeded:
        return
    try:
        from app.models.auth import User
        from app.models.marketplace import MarketplaceItem

        demo_dir = Path(__file__).resolve().parent / "data" / "demo-workflows"
        if not demo_dir.is_dir():
            logger.warning(f"Demo directory not found: {demo_dir}")
            _demo_seeded = True
            return

        async with async_session_factory() as db:
            result = await db.execute(select(User).where(User.role == "admin").limit(1))
            admin_user = result.scalar_one_or_none()
            if not admin_user:
                logger.warning("No admin user found, skipping marketplace demo seeding")
                _demo_seeded = True
                return

            seeded = 0
            skipped = 0
            for filename, metadata in DEMO_METADATA.items():
                fpath = demo_dir / filename
                if not fpath.is_file():
                    logger.warning(f"Demo file not found: {fpath}")
                    continue

                content = fpath.read_text(encoding="utf-8")

                # Check for existing item — update content so XML changes propagate
                result = await db.execute(
                    select(MarketplaceItem).where(
                        MarketplaceItem.name == metadata["name"],
                        MarketplaceItem.author_id == admin_user.id,
                    )
                )
                existing = result.scalar_one_or_none()
                if existing:
                    old_steps = existing.content.count("<Step")
                    existing.content = content
                    existing.description = metadata["description"]
                    existing.category = metadata["category"]
                    existing.version += 1
                    existing.tags_list = metadata["tags"]
                    new_steps = content.count("<Step")
                    logger.info(f"Updated demo: {metadata['name']} (id={existing.id}, version={existing.version}, steps: {old_steps}->{new_steps})")
                    skipped += 1
                    continue
                item = MarketplaceItem(
                    item_type="workflow",
                    name=metadata["name"],
                    description=metadata["description"],
                    category=metadata["category"],
                    author_id=admin_user.id,
                    tenant_id=admin_user.tenant_id,
                    content=content,
                    content_format="xml",
                    status="published",
                    is_active=True,
                    downloads_count=0,
                )
                item.tags_list = metadata["tags"]
                db.add(item)
                await db.flush()
                seeded += 1
                logger.info(f"Seeded demo: {item.name} (id={item.id})")

            # Seed KB article demos
            kb_demos = [
                {
                    "name": "Getting Started Guide",
                    "description": "A comprehensive guide for new users on how to navigate the system, submit requests, and track their workflow progress.",
                    "category": "General",
                    "tags": ["demo", "getting-started", "guide"],
                    "content": {
                        "title": "Getting Started Guide",
                        "slug": "getting-started-guide",
                        "content": """# Getting Started Guide

Welcome to the workflow system! This guide will help you get up and running quickly.

## Navigating the System

- **Offerings**: Browse available workflows and services
- **My Submissions**: Track your submitted requests
- **Catalog**: Explore all available services

## Submitting a Request

1. Go to the Offerings page
2. Select a workflow you'd like to use
3. Fill out the required form
4. Submit and track progress in My Submissions

## Need Help?

Check the Knowledge Base for detailed articles or contact your administrator.""",
                        "is_published": True,
                        "sort_order": 1,
                    },
                },
                {
                    "name": "FAQ — Common Questions",
                    "description": "Frequently asked questions about account management, workflow status, and system features.",
                    "category": "General",
                    "tags": ["demo", "faq", "help"],
                    "content": {
                        "title": "FAQ — Common Questions",
                        "slug": "faq-common-questions",
                        "content": """# Frequently Asked Questions

## Account & Access

**Q: How do I reset my password?**
A: Click the 'Change Password' button in the top navigation bar.

**Q: I can't see a workflow I was told about.**
A: Workflows may be restricted to specific groups. Contact your administrator to verify your group membership.

## Workflow Status

**Q: What does 'Pending' mean?**
A: Your request has been submitted and is waiting for the next step in the workflow.

**Q: How long do approvals take?**
A: This depends on the workflow configuration and the availability of approvers. Check with your team lead for expected timelines.

## General

**Q: Can I edit a submission after sending it?**
A: No, submissions cannot be edited once submitted. If you need changes, please submit a new request.""",
                        "is_published": True,
                        "sort_order": 2,
                    },
                },
            ]

            kb_seeded = 0
            kb_skipped = 0
            for demo in kb_demos:
                result = await db.execute(
                    select(MarketplaceItem).where(
                        MarketplaceItem.name == demo["name"],
                        MarketplaceItem.author_id == admin_user.id,
                    )
                )
                existing = result.scalar_one_or_none()
                if existing:
                    existing.content = json.dumps(demo["content"])
                    existing.description = demo["description"]
                    existing.category = demo["category"]
                    existing.version += 1
                    existing.tags_list = demo["tags"]
                    logger.info(f"Updated KB demo: {demo['name']} (id={existing.id}, version={existing.version})")
                    kb_skipped += 1
                    continue

                item = MarketplaceItem(
                    item_type="kb_article",
                    name=demo["name"],
                    description=demo["description"],
                    category=demo["category"],
                    author_id=admin_user.id,
                    tenant_id=admin_user.tenant_id,
                    content=json.dumps(demo["content"]),
                    content_format="json",
                    status="published",
                    is_active=True,
                    downloads_count=0,
                )
                item.tags_list = demo["tags"]
                db.add(item)
                await db.flush()
                kb_seeded += 1
                logger.info(f"Seeded KB demo: {item.name} (id={item.id})")

            await db.commit()
            logger.info(f"Marketplace demo seeding done. Workflows: Seeded={seeded}, Skipped={skipped}. KB Articles: Seeded={kb_seeded}, Skipped={kb_skipped}")

        _demo_seeded = True
    except Exception as e:
        logger.error(f"Marketplace demo seeding failed: {e}", exc_info=True)


@app.get("/")
async def root():
    return {"message": "Instant Workflow API", "version": "0.1.0", "api_version": API_VERSION}


@app.get(f"{API_PREFIX}/version", tags=["observability"])
async def api_version():
    """Return the current API version and the legacy deprecation policy."""
    return {
        "api_version": API_VERSION,
        "app_version": app.version,
        "prefix": API_PREFIX,
        "legacy_deprecated": True,
        "legacy_sunset": LEGACY_SUNSET,
    }


@app.get("/health")
async def health_check():
    """Detailed health check for production monitoring."""
    from sqlalchemy import text

    components = {}

    # Database connectivity + FG6: pool monitoring
    try:
        async with async_session_factory() as db:
            await db.execute(text("SELECT 1"))
        from app.core.database import get_pool_status
        pool = get_pool_status()
        components["database"] = {
            "status": "healthy",
            "pool": pool,
        }
    except Exception:
        logger.exception("Health check: database probe failed")
        components["database"] = {"status": "unhealthy", "detail": "database unavailable"}

    # Scheduler status
    try:
        from app.services.scheduler import scheduler_service
        active = scheduler_service.get_active_schedules()
        components["scheduler"] = {
            "status": "healthy" if scheduler_service._initialized else "degraded",
            "active_schedules": len(active),
        }
    except Exception:
        logger.exception("Health check: scheduler probe failed")
        components["scheduler"] = {"status": "unhealthy", "detail": "scheduler unavailable"}

    overall = "healthy" if all(c.get("status") == "healthy" for c in components.values()) else "degraded"

    return {
        "status": overall,
        "components": components,
    }


@app.get("/liveness", tags=["observability"])
async def liveness():
    """Liveness probe: 200 while the process is up, regardless of dependency health.

    Kubernetes/orchestrators use this to decide whether to restart the container. It must
    never fail closed on a downstream outage -- a healthy process with a down DB should
    still report alive so the orchestrator doesn't thrash.
    """
    return {"status": "ok"}


@app.get("/readiness", tags=["observability"])
async def readiness():
    """Readiness probe: 503 when the database is unreachable, else 200.

    Load balancers stop routing traffic to an instance that cannot serve requests. Unlike
    /liveness this fails closed on DB outage so the instance is marked not-ready.
    """
    from sqlalchemy import text

    try:
        async with async_session_factory() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        # Log the detail for operators; do not expose raw exception text to
        # unauthenticated probes (second review security item).
        logger.exception("Readiness probe: database unreachable")
        return JSONResponse(
            status_code=503, content={"status": "not_ready", "detail": "database unavailable"}
        )
    return {"status": "ready"}


_metrics_bearer = HTTPBearer(auto_error=False)


@app.get("/metrics", tags=["observability"])
async def metrics(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_metrics_bearer),
    db: AsyncSession = Depends(get_db),
):
    """Prometheus text-exposition endpoint (T3.1).

    Returns in-process request counters, latency histogram, active-request gauge, uptime
    and an app_info constant. See app/services/metrics.py for the registry.

    Second review: not anonymous. Access is allowed when the request carries the
    configured METRICS_TOKEN ("Authorization: Bearer <token>") or a logged-in
    admin/developer access token. Otherwise 401 (no token) or 403 (not a developer).
    """
    from fastapi.responses import PlainTextResponse

    supplied = credentials.credentials if credentials is not None else None
    expected = (settings.metrics_token or "").strip()
    authorized = bool(expected and supplied and secrets.compare_digest(supplied, expected))
    if not authorized:
        if not supplied:
            raise HTTPException(
                status_code=401,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user = await auth.get_current_user(token=supplied, db=db)
        if not (auth.has_role(user, "admin") or auth.has_role(user, "developer")):
            raise HTTPException(status_code=403, detail="Developer access required")

    return PlainTextResponse(metrics_registry.render(), media_type="text/version=0.0.4")
