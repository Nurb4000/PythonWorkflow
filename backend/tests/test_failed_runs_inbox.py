"""Regression tests for the My Failures run inbox and bulk retry API."""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.api import portal
from app.api import workflow_runs as workflow_runs_api
from app.models.auth import Group, User, user_groups, workflow_permissions
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services.tenant_scoping import set_active_tenant_id
from app.services.workflow_engine import WorkflowEngine


@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


async def _seed(s):
    s.add_all([
        Tenant(id=1, name="Acme", slug="acme", is_active=True),
        Tenant(id=2, name="Globex", slug="globex", is_active=True),
    ])
    await s.flush()
    s.add_all([
        User(
            id=1, username="acme-admin", email="admin@acme.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=1,
        ),
        User(
            id=2, username="acme-user", email="user@acme.test", password_hash="x",
            role="user", is_active=True, is_verified=True, tenant_id=1,
        ),
        User(
            id=3, username="globex-admin", email="admin@globex.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=2,
        ),
    ])
    await s.flush()
    s.add(Group(id=10, name="Order Team", tenant_id=1))
    await s.flush()
    await s.execute(insert(user_groups).values(user_id=2, group_id=10))
    s.add_all([
        Workflow(id=5, tenant_id=1, name="Order Sync", description="", is_active=True),
        Workflow(id=6, tenant_id=1, name="Secret Flow", description="", is_active=True),
        Workflow(id=7, tenant_id=2, name="Other Flow", description="", is_active=True),
        Workflow(id=8, tenant_id=1, name="Old Flow", description="", is_active=False),
    ])
    await s.flush()
    await s.execute(insert(workflow_permissions).values(workflow_id=5, group_id=10))
    s.add_all([
        WorkflowRun(id=101, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
                    status="failed", triggered_by="user:2", error_message="boom"),
        WorkflowRun(id=102, tenant_id=1, workflow_id=6, workflow_name="Secret Flow",
                    status="failed", triggered_by="manual", error_message="hidden"),
        WorkflowRun(id=103, tenant_id=2, workflow_id=7, workflow_name="Other Flow",
                    status="failed", triggered_by="manual", error_message="other tenant"),
        WorkflowRun(id=104, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
                    status="completed", triggered_by="user:2", error_message=""),
        WorkflowRun(id=105, tenant_id=1, workflow_id=8, workflow_name="Old Flow",
                    status="failed", triggered_by="manual", error_message="inactive wf"),
    ])
    await s.commit()
    admin = (await s.execute(
        select(User).where(User.id == 1).options(selectinload(User.groups))
    )).scalar_one()
    user = (await s.execute(
        select(User).where(User.id == 2).options(selectinload(User.groups))
    )).scalar_one()
    other_admin = (await s.execute(
        select(User).where(User.id == 3).options(selectinload(User.groups))
    )).scalar_one()
    return admin, user, other_admin


@pytest.mark.asyncio
async def test_failed_runs_are_scoped_by_tenant_and_workflow_access(session):
    set_active_tenant_id(None)
    admin, user, other_admin = await _seed(session)

    admin_result = await portal.get_failed_runs(current_user=admin, db=session)
    admin_ids = [item["id"] for item in admin_result["items"]]
    assert admin_ids == [101, 102, 105]
    assert admin_result["total"] == 3
    by_id = {item["id"]: item for item in admin_result["items"]}
    assert by_id[101]["workflow_name"] == "Order Sync"
    assert by_id[101]["can_retry"] is True
    assert by_id[105]["can_retry"] is False

    user_result = await portal.get_failed_runs(current_user=user, db=session)
    assert [item["id"] for item in user_result["items"]] == [101]

    other_result = await portal.get_failed_runs(current_user=other_admin, db=session)
    assert [item["id"] for item in other_result["items"]] == [103]


@pytest.mark.asyncio
async def test_bulk_retry_reports_partial_success_and_rejects_invalid_runs(session, monkeypatch):
    set_active_tenant_id(None)
    admin, _user, _other_admin = await _seed(session)
    called = []

    async def fake_rerun(run_id, current_user, db):
        called.append((run_id, current_user.username))
        return SimpleNamespace(id=501)

    monkeypatch.setattr(workflow_runs_api, "rerun_run", fake_rerun)
    result = await portal.retry_failed_runs(
        portal.FailedRunRetryRequest(run_ids=[101, 104, 103, 105, 999, 101]),
        current_user=admin,
        db=session,
    )

    assert called == [(101, "acme-admin")]
    assert result["retried"] == [{"run_id": 101, "new_run_id": 501}]
    failed = {item["run_id"]: item["error"] for item in result["failed"]}
    assert "completed" in failed[104]
    assert "not found" in failed[103]
    assert "not active" in failed[105]
    assert "not found" in failed[999]
    assert result["retried_count"] == 1
    assert result["failed_count"] == 4


@pytest.mark.asyncio
async def test_bulk_retry_requires_access_and_nonempty_selection(session, monkeypatch):
    set_active_tenant_id(None)
    _admin, user, _other_admin = await _seed(session)
    called = []

    async def fake_rerun(run_id, current_user, db):
        called.append(run_id)
        return SimpleNamespace(id=601)

    monkeypatch.setattr(workflow_runs_api, "rerun_run", fake_rerun)
    result = await portal.retry_failed_runs(
        portal.FailedRunRetryRequest(run_ids=[102]),
        current_user=user,
        db=session,
    )
    assert result["retried_count"] == 0
    assert called == []
    assert "permission" in result["failed"][0]["error"]

    with pytest.raises(HTTPException) as exc:
        await portal.retry_failed_runs(
            portal.FailedRunRetryRequest(run_ids=[]),
            current_user=user,
            db=session,
        )
    assert exc.value.status_code == 400

    too_many = list(range(1, 102))
    with pytest.raises(HTTPException) as exc:
        await portal.retry_failed_runs(
            portal.FailedRunRetryRequest(run_ids=too_many),
            current_user=user,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "max 100" in exc.value.detail


@pytest.mark.asyncio
async def test_bulk_retry_uses_real_rerun_path_and_creates_new_run(session, monkeypatch):
    set_active_tenant_id(None)
    monkeypatch.setattr(WorkflowEngine, "_spawn_run", lambda self, run_id: None)
    admin, _user, _other_admin = await _seed(session)
    original = await session.get(WorkflowRun, 101)
    original.input_data = {"order_id": 42, "_engine_injected": "drop"}
    await session.commit()

    result = await portal.retry_failed_runs(
        portal.FailedRunRetryRequest(run_ids=[101]),
        current_user=admin,
        db=session,
    )

    assert result["retried_count"] == 1
    assert result["failed_count"] == 0
    new_run_id = result["retried"][0]["new_run_id"]
    assert new_run_id != 101
    new_run = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.id == new_run_id)
    )).scalar_one()
    assert new_run.workflow_id == 5
    assert new_run.tenant_id == 1
    assert new_run.triggered_by == "rerun:acme-admin"
    assert new_run.input_data == {"order_id": 42}
    assert new_run.custom_data["triggered_by_user_id"] == 1

    await session.refresh(original)
    assert original.status == "failed"
