"""Per-tenant worker pool tests (Phase 3).

Default behavior stays one shared pool for all tenants. A dedicated worker
claims only its tenant ids, and shared workers skip tenants that have
dedicated workers.
"""
import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, settings
from app.models.schemas import StepInstance, Workflow, WorkflowRun, WorkflowStep
from app.models.tenancy import Tenant
from app.services.run_worker import RunWorker


def _find_repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def factory(db_engine):
    return async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)


async def _tenant(session, label: str) -> Tenant:
    tenant = Tenant(name=f"Pool {label}", slug=f"pool-{label}-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    await session.flush()
    return tenant


async def _pending_run(session, tenant_id=None) -> WorkflowRun:
    workflow = Workflow(name=f"pool-{uuid.uuid4().hex[:8]}", tenant_id=tenant_id)
    session.add(workflow)
    await session.flush()
    step = WorkflowStep(
        workflow_id=workflow.id,
        step_type="pool_step",
        definition={},
        position=0,
        title="step-0",
        is_enabled=True,
    )
    session.add(step)
    await session.flush()
    run = WorkflowRun(
        workflow_id=workflow.id,
        status="pending",
        workflow_name=workflow.name,
        tenant_id=tenant_id,
    )
    session.add(run)
    await session.flush()
    session.add(
        StepInstance(
            workflow_run_id=run.id,
            step_id=step.id,
            step_title=step.title,
            step_type=step.step_type,
            step_definition={},
            status="pending",
            position=0,
            input_data={},
        )
    )
    await session.commit()
    await session.refresh(run)
    return run


@pytest.mark.asyncio
async def test_dedicated_worker_claims_only_its_tenants(session, factory):
    t1 = await _tenant(session, "a")
    t2 = await _tenant(session, "b")
    run_other = await _pending_run(session, t2.id)
    run_mine = await _pending_run(session, t1.id)

    worker = RunWorker(
        session_factory=factory,
        worker_id="dedicated-a",
        tenant_ids=[t1.id],
    )
    first = await worker.claim_next_run()
    assert first == run_mine.id
    # No more runs for this tenant: the other tenant's run stays untouched.
    assert await worker.claim_next_run() is None
    await session.refresh(run_other)
    assert run_other.claimed_by is None


@pytest.mark.asyncio
async def test_shared_worker_skips_dedicated_tenant_runs(session, factory, monkeypatch):
    monkeypatch.setattr(settings, "worker_tenant_ids", [])
    monkeypatch.setattr(settings, "dedicated_worker_tenants", [])
    t1 = await _tenant(session, "a")
    t2 = await _tenant(session, "b")
    run_dedicated = await _pending_run(session, t1.id)
    run_shared = await _pending_run(session, t2.id)

    monkeypatch.setattr(settings, "dedicated_worker_tenants", [t1.id])
    worker = RunWorker(session_factory=factory, worker_id="shared")
    first = await worker.claim_next_run()
    assert first == run_shared.id
    assert await worker.claim_next_run() is None
    await session.refresh(run_dedicated)
    assert run_dedicated.claimed_by is None


@pytest.mark.asyncio
async def test_shared_worker_default_claims_any_tenant(session, factory, monkeypatch):
    monkeypatch.setattr(settings, "worker_tenant_ids", [])
    monkeypatch.setattr(settings, "dedicated_worker_tenants", [])
    t1 = await _tenant(session, "a")
    t2 = await _tenant(session, "b")
    run_first = await _pending_run(session, t1.id)
    await _pending_run(session, t2.id)

    worker = RunWorker(session_factory=factory, worker_id="shared-default")
    assert await worker.claim_next_run() == run_first.id


@pytest.mark.asyncio
async def test_shared_worker_still_claims_runs_without_tenant(session, factory, monkeypatch):
    t1 = await _tenant(session, "a")
    monkeypatch.setattr(settings, "dedicated_worker_tenants", [t1.id])
    run_no_tenant = await _pending_run(session, None)

    worker = RunWorker(session_factory=factory, worker_id="shared-null")
    assert await worker.claim_next_run() == run_no_tenant.id


def test_tenant_worker_settings_validation():
    cfg = Settings(worker_tenant_ids=[3, 4], dedicated_worker_tenants=[5])
    assert cfg.worker_tenant_ids == [3, 4]
    assert cfg.dedicated_worker_tenants == [5]
    assert Settings().worker_tenant_ids == []
    assert Settings().dedicated_worker_tenants == []
    with pytest.raises(ValueError, match="WORKER_TENANT_IDS"):
        Settings(worker_tenant_ids=[0])
    with pytest.raises(ValueError, match="DEDICATED_WORKER_TENANTS"):
        Settings(dedicated_worker_tenants=[-1])


def test_prod_compose_has_tenant_dedicated_worker_profile():
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "DEDICATED_WORKER_TENANTS=${DEDICATED_WORKER_TENANTS:-[]}" in compose
    service = compose.split("  worker-tenant:", 1)[1].split("  scheduler:", 1)[0]
    assert 'profiles: ["tenant-dedicated"]' in service
    assert "PROCESS_ROLE=worker" in service
    assert "WORKER_TENANT_IDS=${WORKER_TENANT_IDS:-[]}" in service
    assert "python -m app.process_roles worker" in service


def test_readme_documents_scaling_and_storage():
    readme = _find_repo_file("README.md").read_text()
    for marker in (
        "PROCESS_ROLE",
        "scale` profile",
        "STORAGE_BACKEND=s3",
        "WORKER_TENANT_IDS",
        "DEDICATED_WORKER_TENANTS",
        "Scaling and Enterprise Deployment",
    ):
        assert marker in readme, marker
