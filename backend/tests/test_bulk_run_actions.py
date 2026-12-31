"""Regression tests for admin bulk cancel/retry actions on workflow runs."""
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.api import bulk_operations
from app.api import workflow_runs as workflow_runs_api
from app.models.auth import User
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
            id=2, username="globex-admin", email="admin@globex.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=2,
        ),
    ])
    await s.flush()
    s.add_all([
        Workflow(id=5, tenant_id=1, name="Order Sync", description="", is_active=True),
        Workflow(id=7, tenant_id=2, name="Other Flow", description="", is_active=True),
        Workflow(id=8, tenant_id=1, name="Old Flow", description="", is_active=False),
    ])
    await s.flush()
    s.add_all([
        WorkflowRun(
            id=101, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
            status="failed", triggered_by="user:2", error_message="boom",
            input_data={"order_id": 42, "_engine_injected": "drop"},
        ),
        WorkflowRun(
            id=102, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
            status="completed", triggered_by="manual", error_message="",
        ),
        WorkflowRun(
            id=103, tenant_id=2, workflow_id=7, workflow_name="Other Flow",
            status="running", triggered_by="manual", error_message="",
        ),
        WorkflowRun(
            id=104, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
            status="running", triggered_by="manual", error_message="",
        ),
        WorkflowRun(
            id=105, tenant_id=1, workflow_id=8, workflow_name="Old Flow",
            status="failed", triggered_by="manual", error_message="inactive wf",
        ),
        WorkflowRun(
            id=106, tenant_id=1, workflow_id=5, workflow_name="Order Sync",
            status="paused", triggered_by="manual", error_message="",
        ),
    ])
    await s.commit()
    admin = (await s.execute(
        select(User).where(User.id == 1).options(selectinload(User.groups))
    )).scalar_one()
    other_admin = (await s.execute(
        select(User).where(User.id == 2).options(selectinload(User.groups))
    )).scalar_one()
    return admin, other_admin


@pytest.mark.asyncio
async def test_bulk_cancel_scopes_tenant_and_reports_partial_results(session):
    set_active_tenant_id(None)
    admin, _other_admin = await _seed(session)
    before = datetime.now(UTC)

    result = await bulk_operations.bulk_cancel_runs(
        bulk_operations.BulkRunRequest(run_ids=[104, 106, 102, 103, 999, 104]),
        current_user=admin,
        db=session,
    )

    assert result["cancelled"] == [104, 106]
    assert result["cancelled_count"] == 2
    failed = {item["run_id"]: item["error"] for item in result["failed"]}
    assert "completed" in failed[102]
    assert "not found" in failed[103]
    assert "not found" in failed[999]
    assert result["failed_count"] == 3

    run_104 = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.id == 104)
    )).scalar_one()
    run_106 = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.id == 106)
    )).scalar_one()
    run_103 = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.id == 103)
    )).scalar_one()
    assert run_104.status == "cancelled"
    assert run_106.status == "cancelled"
    assert run_104.completed_at is not None
    assert run_104.completed_at >= before
    assert run_103.status == "running"


@pytest.mark.asyncio
async def test_bulk_cancel_requires_nonempty_and_bounded_selection(session):
    set_active_tenant_id(None)
    admin, _other_admin = await _seed(session)

    with pytest.raises(HTTPException) as exc:
        await bulk_operations.bulk_cancel_runs(
            bulk_operations.BulkRunRequest(run_ids=[]),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        await bulk_operations.bulk_cancel_runs(
            bulk_operations.BulkRunRequest(run_ids=list(range(1, 102))),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "max 100" in exc.value.detail


@pytest.mark.asyncio
async def test_bulk_retry_uses_real_rerun_path(session, monkeypatch):
    set_active_tenant_id(None)
    monkeypatch.setattr(WorkflowEngine, "_spawn_run", lambda self, run_id: None)
    admin, _other_admin = await _seed(session)

    result = await bulk_operations.bulk_retry_runs(
        bulk_operations.BulkRunRequest(run_ids=[101, 102, 103, 105, 999, 101]),
        current_user=admin,
        db=session,
    )

    assert result["retried_count"] == 1
    assert result["failed_count"] == 4
    retried = result["retried"][0]
    assert retried["run_id"] == 101
    new_run_id = retried["new_run_id"]
    assert new_run_id != 101

    failed = {item["run_id"]: item["error"] for item in result["failed"]}
    assert "completed" in failed[102]
    assert "not found" in failed[103]
    assert "not active" in failed[105]
    assert "not found" in failed[999]

    new_run = (await session.execute(
        select(WorkflowRun).where(WorkflowRun.id == new_run_id)
    )).scalar_one()
    assert new_run.workflow_id == 5
    assert new_run.tenant_id == 1
    assert new_run.triggered_by == "rerun:acme-admin"
    assert new_run.input_data == {"order_id": 42}
    assert new_run.custom_data["triggered_by_user_id"] == 1


@pytest.mark.asyncio
async def test_bulk_retry_requires_access_to_workflow(session, monkeypatch):
    set_active_tenant_id(None)
    admin, _other_admin = await _seed(session)
    # Remove workflow access from the admin's tenant: a run in another tenant must fail.
    result = await bulk_operations.bulk_retry_runs(
        bulk_operations.BulkRunRequest(run_ids=[103]),
        current_user=admin,
        db=session,
    )
    assert result["retried_count"] == 0
    assert result["failed_count"] == 1
    assert "not found" in result["failed"][0]["error"]


@pytest.mark.asyncio
async def test_bulk_retry_requires_nonempty_selection(session):
    set_active_tenant_id(None)
    admin, _other_admin = await _seed(session)
    with pytest.raises(HTTPException) as exc:
        await bulk_operations.bulk_retry_runs(
            bulk_operations.BulkRunRequest(run_ids=[]),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_bulk_retry_turns_http_error_into_failure(session, monkeypatch):
    set_active_tenant_id(None)
    admin, _other_admin = await _seed(session)

    async def fake_rerun(run_id, current_user, db):
        raise HTTPException(status_code=400, detail="rerun refused")

    monkeypatch.setattr(workflow_runs_api, "rerun_run", fake_rerun)
    result = await bulk_operations.bulk_retry_runs(
        bulk_operations.BulkRunRequest(run_ids=[101]),
        current_user=admin,
        db=session,
    )
    assert result["retried_count"] == 0
    assert result["failed"] == [{"run_id": 101, "error": "rerun refused"}]
