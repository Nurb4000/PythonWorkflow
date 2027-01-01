"""Per-tenant run quotas and fair use regression tests."""

import uuid
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth import get_current_admin, get_current_user
from app.api.tenancy import router as tenancy_router
from app.api.workflows import router as workflows_router
from app.core.database import get_db
from app.models.auth import User
from app.models.schemas import Workflow, WorkflowRun, WorkflowStep
from app.models.tenancy import Tenant
from app.schemas.workflow import WorkflowRunCreate
from app.services import workflow_engine as we_module
from app.services.run_quotas import RunQuotaExceededError
from app.services.run_worker import RunWorker
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )() as s:
        yield s


@pytest.fixture
def factory(db_engine):
    return async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def engine(factory, monkeypatch):
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


async def _seed_tenant(session, **quotas):
    tenant = Tenant(
        name=f"Quota Tenant {uuid.uuid4().hex[:6]}",
        slug=f"quota-{uuid.uuid4().hex[:10]}",
        **quotas,
    )
    session.add(tenant)
    await session.flush()
    return tenant


async def _seed_workflow(session, tenant, step_count=1, name="Quota WF"):
    workflow = Workflow(name=name, tenant_id=tenant.id, is_active=True)
    session.add(workflow)
    await session.flush()
    for i in range(step_count):
        session.add(
            WorkflowStep(
                workflow_id=workflow.id,
                step_type="delay",
                definition={"seconds": 0},
                position=i,
                title=f"step-{i}",
                is_enabled=True,
                tenant_id=tenant.id,
            )
        )
    await session.commit()
    return workflow


async def _seed_run(session, workflow, tenant, status="pending"):
    run = WorkflowRun(
        workflow_id=workflow.id,
        tenant_id=tenant.id,
        status=status,
        triggered_by="manual",
        workflow_name=workflow.name,
        input_data={},
        output_data={},
    )
    session.add(run)
    await session.commit()
    return run


async def _seed_user(session, tenant, role="admin"):
    user = User(
        username=f"quota-{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@test.local",
        password_hash="x",
        role=role,
        is_active=True,
        tenant_id=tenant.id,
    )
    session.add(user)
    await session.commit()
    return user


@pytest.mark.asyncio
async def test_input_quota_rejects_before_creating_rows(session, engine):
    tenant = await _seed_tenant(session, max_run_input_bytes=50)
    workflow = await _seed_workflow(session, tenant)
    with pytest.raises(RunQuotaExceededError, match="run input") as exc:
        await engine.trigger_workflow(
            session,
            workflow.id,
            WorkflowRunCreate(input_data={"blob": "x" * 200}),
        )
    assert exc.value.quota == "max_run_input_bytes"
    runs = (
        (
            await session.execute(
                select(WorkflowRun).where(WorkflowRun.workflow_id == workflow.id)
            )
        )
        .scalars()
        .all()
    )
    assert runs == []


@pytest.mark.asyncio
async def test_step_quota_rejects_workflow_too_large(session, engine):
    tenant = await _seed_tenant(session, max_steps_per_run=1)
    workflow = await _seed_workflow(session, tenant, step_count=2)
    with pytest.raises(RunQuotaExceededError, match="2 steps"):
        await engine.trigger_workflow(session, workflow.id, WorkflowRunCreate())
    runs = (
        (
            await session.execute(
                select(WorkflowRun).where(WorkflowRun.workflow_id == workflow.id)
            )
        )
        .scalars()
        .all()
    )
    assert runs == []


@pytest.mark.asyncio
async def test_concurrency_quota_is_per_tenant(session, engine, monkeypatch):
    monkeypatch.setattr(engine, "_spawn_run", lambda run_id: None)
    tenant = await _seed_tenant(session, max_concurrent_runs=1)
    workflow = await _seed_workflow(session, tenant)
    await _seed_run(session, workflow, tenant, status="pending")

    with pytest.raises(RunQuotaExceededError, match="active runs"):
        await engine.trigger_workflow(session, workflow.id, WorkflowRunCreate())

    # Another tenant is not blocked by the first tenant's active run.
    other = await _seed_tenant(session, max_concurrent_runs=1)
    other_workflow = await _seed_workflow(session, other, name="Other WF")
    run = await engine.trigger_workflow(session, other_workflow.id, WorkflowRunCreate())
    assert run.tenant_id == other.id


@pytest.mark.asyncio
async def test_duration_quota_caps_timeout(session, engine, monkeypatch):
    monkeypatch.setattr(engine, "_spawn_run", lambda run_id: None)
    tenant = await _seed_tenant(session, max_run_duration_seconds=30)
    workflow = await _seed_workflow(session, tenant)

    no_timeout = await engine.trigger_workflow(
        session, workflow.id, WorkflowRunCreate()
    )
    assert no_timeout.timeout_seconds == 30

    too_long = await engine.trigger_workflow(
        session, workflow.id, WorkflowRunCreate(timeout_seconds=600)
    )
    assert too_long.timeout_seconds == 30

    within = await engine.trigger_workflow(
        session, workflow.id, WorkflowRunCreate(timeout_seconds=10)
    )
    assert within.timeout_seconds == 10


@pytest.mark.asyncio
async def test_worker_uses_tenant_concurrency_quota(session, factory, monkeypatch):
    tenant = await _seed_tenant(session, max_concurrent_runs=1)
    workflow = await _seed_workflow(session, tenant)
    running = await _seed_run(session, workflow, tenant, status="running")
    pending = await _seed_run(session, workflow, tenant, status="pending")
    worker = RunWorker(
        engine=object(), session_factory=factory, worker_id="quota-worker"
    )
    assert await worker.claim_next_run() is None
    running.status = "completed"
    await session.commit()
    assert await worker.claim_next_run() == pending.id


@pytest.mark.asyncio
async def test_tenant_quota_admin_api_and_trigger_429(session, engine, monkeypatch):
    monkeypatch.setattr(engine, "_spawn_run", lambda run_id: None)
    tenant = await _seed_tenant(session)
    workflow = await _seed_workflow(session, tenant)
    user = await _seed_user(session, tenant)
    factory = async_sessionmaker(
        session.bind, class_=AsyncSession, expire_on_commit=False
    )

    async def _get_db():
        async with factory() as s:
            yield s

    async def _get_admin():
        return User(
            id=user.id,
            username=user.username,
            email=user.email,
            role="admin",
            is_active=True,
            tenant_id=tenant.id,
        )

    app = FastAPI()
    app.include_router(tenancy_router, prefix="/tenants")
    app.include_router(workflows_router, prefix="/workflows")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_admin] = _get_admin
    app.dependency_overrides[get_current_user] = _get_admin

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        invalid = await client.put(
            f"/tenants/{tenant.id}", json={"max_steps_per_run": -1}
        )
        assert invalid.status_code == 422

        updated = await client.put(
            f"/tenants/{tenant.id}",
            json={
                "max_concurrent_runs": 2,
                "max_run_duration_seconds": 45,
                "max_steps_per_run": 10,
                "max_run_input_bytes": 100,
            },
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["max_concurrent_runs"] == 2
        assert body["max_run_duration_seconds"] == 45
        assert body["max_steps_per_run"] == 10
        assert body["max_run_input_bytes"] == 100

        # A trigger that violates the tenant input quota returns HTTP 429.
        rejected = await client.post(
            f"/workflows/{workflow.id}/run",
            json={"input_data": {"blob": "x" * 200}},
        )
        assert rejected.status_code == 429, rejected.text
        assert "Tenant run quota exceeded" in rejected.text


def test_tenant_quota_migration_columns():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "e9f0a1b2c3d4_add_tenant_run_quotas.py"
    )
    text = path.read_text()
    assert 'revision: str = "e9f0a1b2c3d4"' in text
    assert 'down_revision: str | None = "d8e9f0a1b2c3"' in text
    for column in (
        "max_concurrent_runs",
        "max_run_duration_seconds",
        "max_steps_per_run",
        "max_run_input_bytes",
    ):
        assert column in text
