"""Process role tests: PROCESS_ROLE, dedicated worker/scheduler entrypoints,
DB pool settings and the opt-in compose scale profile.

The default PROCESS_ROLE=all must keep the previous single-process behavior.
"""
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.config import (
    Settings,
    role_runs_scheduler,
    role_runs_workflows,
    settings,
    validate_startup_config,
)


def _find_repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def test_default_process_role_is_all():
    assert Settings().process_role == "all"


@pytest.mark.parametrize("role", ["all", "api", "worker", "scheduler"])
def test_process_role_accepts_valid_values(role):
    assert Settings(process_role=role).process_role == role


def test_process_role_rejects_unknown_value():
    with pytest.raises(ValueError, match="PROCESS_ROLE"):
        Settings(process_role="frontend")


def test_role_helpers():
    assert role_runs_workflows("all") and role_runs_scheduler("all")
    assert not role_runs_workflows("api") and not role_runs_scheduler("api")
    assert role_runs_workflows("worker") and not role_runs_scheduler("worker")
    assert not role_runs_workflows("scheduler") and role_runs_scheduler("scheduler")
    # Missing role falls back to the single-process default.
    assert role_runs_workflows(None) and role_runs_scheduler(None)


def test_worker_role_production_skips_scheduler_job_store_check():
    """Worker roles never start the scheduler, so they need no job store URL."""
    base = dict(
        environment="production",
        debug=False,
        secret_key="s" * 48,
        rate_limiter_backend="redis",
        redis_url="redis://redis:6379/0",
        cors_origins=["https://workflow.example.com"],
        frontend_url="https://workflow.example.com",
        scheduler_job_store_url="sqlite:///backend_data/jobstore.db",
    )
    validate_startup_config(Settings(**base, process_role="worker"))
    # API role serves HTTP only; background jobs run in the scheduler process.
    validate_startup_config(Settings(**base, process_role="api"))
    with pytest.raises(RuntimeError, match="SCHEDULER_JOB_STORE_URL"):
        validate_startup_config(Settings(**base, process_role="scheduler"))
    with pytest.raises(RuntimeError, match="SCHEDULER_JOB_STORE_URL"):
        validate_startup_config(Settings(**base, process_role="all"))


def test_db_pool_settings_keep_old_defaults_and_validate():
    cfg = Settings()
    assert cfg.db_pool_size == 20
    assert cfg.db_max_overflow == 10
    assert Settings(db_pool_size=5, db_max_overflow=0).db_pool_size == 5
    with pytest.raises(ValueError, match="DB_POOL_SIZE"):
        Settings(db_pool_size=0)
    with pytest.raises(ValueError, match="DB_MAX_OVERFLOW"):
        Settings(db_max_overflow=-1)


def test_prod_compose_has_opt_in_scale_services():
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    # Backend keeps the default role unless the operator opts in.
    assert "PROCESS_ROLE=${BACKEND_PROCESS_ROLE:-all}" in compose
    worker = compose.split("  worker:", 1)[1].split("  scheduler:", 1)[0]
    scheduler = compose.split("  scheduler:", 1)[1].split("  frontend:", 1)[0]
    assert 'profiles: ["scale"]' in worker
    assert "PROCESS_ROLE=worker" in worker
    assert "python -m app.process_roles worker" in worker
    assert "disable: true" in worker
    assert 'profiles: ["scale"]' in scheduler
    assert "PROCESS_ROLE=scheduler" in scheduler
    assert "python -m app.process_roles scheduler" in scheduler
    assert "disable: true" in scheduler


async def test_worker_role_starts_and_drains(monkeypatch):
    from app import process_roles
    from app.core import database
    from app.services import runtime_bootstrap, tracing
    from app.services.run_worker import run_worker
    from app.services.workflow_engine import workflow_engine

    monkeypatch.setattr(process_roles, "validate_startup_config", lambda: None)
    monkeypatch.setattr(process_roles, "_wait_for_shutdown", AsyncMock())
    monkeypatch.setattr(tracing, "configure_tracing", lambda: None)
    monkeypatch.setattr(tracing, "shutdown_tracing", lambda: None)
    monkeypatch.setattr(database, "init_db", AsyncMock())
    monkeypatch.setattr(database, "close_db", AsyncMock())
    monkeypatch.setattr(runtime_bootstrap, "load_runtime_overrides", AsyncMock())
    monkeypatch.setattr(
        workflow_engine, "recover_orphaned_runs", AsyncMock(return_value=0)
    )
    monkeypatch.setattr(
        workflow_engine,
        "drain_running_runs",
        AsyncMock(return_value={"waited": 0, "cancelled": 0}),
    )
    monkeypatch.setattr(run_worker, "start", AsyncMock())
    monkeypatch.setattr(run_worker, "stop", AsyncMock())
    monkeypatch.setattr(settings, "run_queue_enabled", True)

    await process_roles.run_worker_role()

    run_worker.start.assert_awaited_once()
    run_worker.stop.assert_awaited_once()
    workflow_engine.recover_orphaned_runs.assert_awaited_once()
    workflow_engine.drain_running_runs.assert_awaited_once()
    database.close_db.assert_awaited_once()


async def test_scheduler_role_takes_ownership_and_stops(monkeypatch):
    from app import process_roles
    from app.core import database
    from app.services import runtime_bootstrap, tracing
    from app.services.scheduler import scheduler_service
    from app.services.scheduler_leader import scheduler_leader

    monkeypatch.setattr(process_roles, "validate_startup_config", lambda: None)
    monkeypatch.setattr(process_roles, "_wait_for_shutdown", AsyncMock())
    monkeypatch.setattr(tracing, "configure_tracing", lambda: None)
    monkeypatch.setattr(tracing, "shutdown_tracing", lambda: None)
    monkeypatch.setattr(database, "init_db", AsyncMock())
    monkeypatch.setattr(database, "close_db", AsyncMock())
    monkeypatch.setattr(runtime_bootstrap, "load_runtime_overrides", AsyncMock())
    monkeypatch.setattr(scheduler_leader, "configure", lambda **kw: None)
    monkeypatch.setattr(scheduler_leader, "start", AsyncMock(return_value=True))
    monkeypatch.setattr(scheduler_leader, "stop", AsyncMock())
    monkeypatch.setattr(scheduler_service, "stop", lambda: None)

    await process_roles.run_scheduler_role()

    scheduler_leader.start.assert_awaited_once()
    scheduler_leader.stop.assert_awaited_once()
    database.close_db.assert_awaited_once()


@pytest.mark.asyncio
async def test_api_role_does_not_spawn_runs_in_the_api_process(monkeypatch):
    """PROCESS_ROLE=api must leave runs pending for queue workers."""
    from app.core.config import settings
    from app.services.workflow_engine import WorkflowEngine

    monkeypatch.setattr(settings, "process_role", "api")
    engine = WorkflowEngine()
    assert engine._spawn_run(123) is None
    assert len(engine._background_tasks) == 0
