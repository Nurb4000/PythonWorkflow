"""Regression tests for in-app failed-run notifications (bell/inbox).

A failed workflow run now creates an unread ``workflow_failed`` notification
for the triggering user, the workflow owner/creator and active admins of the
run's tenant. Other tenants and inactive users must not receive it.
"""
import asyncio
import time
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User
from app.models.schemas import (
    Notification,
    StepInstance,
    Workflow,
    WorkflowRun,
    WorkflowStep,
)
from app.models.tenancy import Tenant
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services import workflow_engine as we_module
from app.services.auth_service import pwd_context
from app.services.notification_service import unread_count
from app.services.workflow_engine import WorkflowEngine


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


class _FailingExecutor:
    async def execute(self, input_data, step_definition, db=None):
        raise RuntimeError("intentional boom")


async def _make_user(db, *, role="staff", tenant_id=None, is_active=True):
    username = f"runnotif-{uuid.uuid4().hex[:10]}"
    user = User(
        username=username,
        email=f"{username}@runnotif.test",
        password_hash=pwd_context.hash("strongpassword123"),
        role=role,
        is_active=is_active,
        is_verified=True,
        tenant_id=tenant_id,
    )
    db.add(user)
    await db.flush()
    return user


async def _wait_notifications(session, run_id, timeout=8.0):
    deadline = time.time() + timeout
    last = []
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        last = list(
            (
                await session.execute(
                    select(Notification).where(
                        Notification.related_entity_type == "workflow_run",
                        Notification.related_entity_id == run_id,
                    )
                )
            ).scalars().all()
        )
        if last:
            return last
    raise AssertionError("failed-run notification was not created in time")


@pytest.mark.asyncio
async def test_failed_run_notifies_actor_owner_and_tenant_admins(engine, session, monkeypatch):
    monkeypatch.setattr(we_module, "notify_admin", lambda *a, **k: True)
    tenant = Tenant(name="Run Notify A", slug=f"rna-{uuid.uuid4().hex[:8]}", is_active=True)
    other = Tenant(name="Run Notify B", slug=f"rnb-{uuid.uuid4().hex[:8]}", is_active=True)
    session.add_all([tenant, other])
    await session.flush()

    actor = await _make_user(session, tenant_id=tenant.id)
    owner = await _make_user(session, tenant_id=tenant.id)
    admin = await _make_user(session, role="admin", tenant_id=tenant.id)
    other_admin = await _make_user(session, role="admin", tenant_id=other.id)
    inactive_admin = await _make_user(session, role="admin", tenant_id=tenant.id, is_active=False)
    await session.commit()

    engine.step_executors["api_call"] = _FailingExecutor()
    wf = await engine.create_workflow(
        session,
        WorkflowCreate(
            name=f"Failing run {uuid.uuid4().hex[:6]}",
            owner_user_id=owner.id,
            steps=[{"step_type": "api_call", "definition": {"method": "GET", "url": "http://x"}}],
        ),
        created_by=actor.id,
    )
    run = await engine.trigger_workflow(
        session,
        wf.id,
        WorkflowRunCreate(triggered_by=f"user:{actor.id}", triggered_by_user_id=actor.id),
    )
    await session.refresh(run)
    deadline = time.time() + 8.0
    while run.status not in ("failed", "completed") and time.time() < deadline:
        await asyncio.sleep(0.05)
        await session.refresh(run)
    assert run.status == "failed"

    notes = await _wait_notifications(session, run.id)
    recipients = {n.user_id for n in notes}
    assert recipients == {actor.id, owner.id, admin.id}
    assert other_admin.id not in recipients
    assert inactive_admin.id not in recipients
    for note in notes:
        assert note.type == "workflow_failed"
        assert note.is_read is False
        assert str(run.id) in note.title
        assert wf.name in note.message
        assert note.tenant_id == tenant.id
        assert await unread_count(session, note.user_id) >= 1


@pytest.mark.asyncio
async def test_recovered_orphan_run_creates_in_app_notification(engine, session, monkeypatch):
    monkeypatch.setattr(we_module, "notify_admin", lambda *a, **k: True)
    tenant = Tenant(name="Run Notify C", slug=f"rnc-{uuid.uuid4().hex[:8]}", is_active=True)
    session.add(tenant)
    await session.flush()
    actor = await _make_user(session, tenant_id=tenant.id)
    admin = await _make_user(session, role="admin", tenant_id=tenant.id)
    await session.commit()

    wf = Workflow(name=f"Orphan run {uuid.uuid4().hex[:6]}", tenant_id=tenant.id)
    session.add(wf)
    await session.flush()
    step = WorkflowStep(
        workflow_id=wf.id,
        step_type="delay",
        definition={"seconds": 0},
        position=0,
        title="step",
        is_enabled=True,
    )
    session.add(step)
    await session.flush()
    run = WorkflowRun(
        workflow_id=wf.id,
        workflow_name=wf.name,
        status="running",
        tenant_id=tenant.id,
        custom_data={"triggered_by_user_id": actor.id},
    )
    session.add(run)
    await session.flush()
    session.add(
        StepInstance(
            workflow_run_id=run.id,
            step_id=step.id,
            step_title="step",
            step_type="delay",
            step_definition={"seconds": 0},
            status="running",
            position=0,
            input_data={},
            tenant_id=tenant.id,
        )
    )
    await session.commit()

    assert await engine.recover_orphaned_runs() == 1
    notes = await _wait_notifications(session, run.id, timeout=2.0)
    assert {n.user_id for n in notes} == {actor.id, admin.id}
    assert all(n.type == "workflow_failed" for n in notes)
    assert all(n.related_entity_type == "workflow_run" for n in notes)
    assert all(n.related_entity_id == run.id for n in notes)
