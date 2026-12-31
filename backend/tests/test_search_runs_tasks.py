"""Unified search regression tests for runs and tasks.

Covers matching, tenant isolation, and permission scoping for the run and task
groups added to GET /search: admins see all rows in their tenant, regular users
see their own runs/tasks plus permitted group items, and other tenants never
appear.
"""
import uuid

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.search import unified_search
from app.models.auth import Group, User, user_groups
from app.models.schemas import Task, Workflow, WorkflowRun
from app.models.tenancy import Tenant


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


async def _make_user(db, *, role, tenant_id, username=None):
    username = username or f"search-{uuid.uuid4().hex[:10]}"
    user = User(
        username=username,
        email=f"{username}@search.test",
        password_hash="x",
        role=role,
        is_active=True,
        is_verified=True,
        tenant_id=tenant_id,
    )
    db.add(user)
    await db.flush()
    return user


@pytest.mark.asyncio
async def test_search_includes_runs_and_tasks_with_tenant_and_role_scope(session):
    tenant_a = Tenant(name="Search A", slug=f"search-a-{uuid.uuid4().hex[:8]}", is_active=True)
    tenant_b = Tenant(name="Search B", slug=f"search-b-{uuid.uuid4().hex[:8]}", is_active=True)
    session.add_all([tenant_a, tenant_b])
    await session.flush()

    group = Group(name=f"search-group-{uuid.uuid4().hex[:8]}", tenant_id=tenant_a.id)
    session.add(group)
    await session.flush()

    admin_a = await _make_user(session, role="admin", tenant_id=tenant_a.id, username="search-admin-a")
    staff_a = await _make_user(session, role="staff", tenant_id=tenant_a.id, username="search-staff-a")
    other_a = await _make_user(session, role="staff", tenant_id=tenant_a.id, username="search-other-a")
    admin_b = await _make_user(session, role="admin", tenant_id=tenant_b.id, username="search-admin-b")
    await session.execute(
        insert(user_groups).values(user_id=staff_a.id, group_id=group.id)
    )
    await session.flush()

    wf_a = Workflow(name="Password reset flow", tenant_id=tenant_a.id)
    wf_b = Workflow(name="Password reset flow", tenant_id=tenant_b.id)
    session.add_all([wf_a, wf_b])
    await session.flush()

    run_own = WorkflowRun(
        workflow_id=wf_a.id,
        workflow_name="Password reset flow",
        status="failed",
        triggered_by=f"user:{staff_a.id}",
        error_message="Password reset failed",
        tenant_id=tenant_a.id,
    )
    run_group = WorkflowRun(
        workflow_id=wf_a.id,
        workflow_name="Password reset flow",
        status="completed",
        triggered_by="schedule",
        error_message="",
        tenant_id=tenant_a.id,
    )
    run_other = WorkflowRun(
        workflow_id=wf_a.id,
        workflow_name="Password reset flow",
        status="completed",
        triggered_by="api",
        error_message="",
        tenant_id=tenant_a.id,
    )
    run_b = WorkflowRun(
        workflow_id=wf_b.id,
        workflow_name="Password reset flow",
        status="failed",
        triggered_by="schedule",
        error_message="Password reset failed",
        tenant_id=tenant_b.id,
    )
    session.add_all([run_own, run_group, run_other, run_b])

    task_own = Task(
        title="Approve password reset",
        description="Check the user identity",
        status="open",
        assigned_to_user_id=staff_a.id,
        tenant_id=tenant_a.id,
        is_active=True,
    )
    task_group = Task(
        title="Review password reset",
        description="",
        status="open",
        assigned_group_id=group.id,
        tenant_id=tenant_a.id,
        is_active=True,
    )
    task_other = Task(
        title="Approve password reset",
        description="Not assigned to the staff user",
        status="open",
        assigned_to_user_id=other_a.id,
        tenant_id=tenant_a.id,
        is_active=True,
    )
    task_b = Task(
        title="Approve password reset",
        description="",
        status="open",
        assigned_to_user_id=admin_b.id,
        tenant_id=tenant_b.id,
        is_active=True,
    )
    session.add_all([task_own, task_group, task_other, task_b])
    await session.commit()
    for user in (admin_a, staff_a, other_a, admin_b):
        await session.refresh(user, attribute_names=["groups"])

    # Admin in tenant A sees all matching tenant A runs/tasks and no tenant B rows.
    admin_result = await unified_search(
        q="password reset", page=1, page_size=20, current_user=admin_a, db=session
    )
    assert {r["id"] for r in admin_result["results"]["runs"]} == {
        run_own.id, run_group.id, run_other.id
    }
    assert {t["id"] for t in admin_result["results"]["tasks"]} == {
        task_own.id, task_group.id, task_other.id
    }
    assert admin_result["totals"]["workflow_runs"] == 3
    assert admin_result["totals"]["tasks"] == 3
    assert run_b.id not in {r["id"] for r in admin_result["results"]["runs"]}
    assert task_b.id not in {t["id"] for t in admin_result["results"]["tasks"]}

    # Staff sees own run, group-permitted tasks (once granted), and none of the
    # other tenant's data. Without a workflow grant they see only their own run.
    staff_result = await unified_search(
        q="password reset", page=1, page_size=20, current_user=staff_a, db=session
    )
    assert {r["id"] for r in staff_result["results"]["runs"]} == {run_own.id}
    assert {t["id"] for t in staff_result["results"]["tasks"]} == {
        task_own.id, task_group.id
    }
    assert task_other.id not in {t["id"] for t in staff_result["results"]["tasks"]}
    assert task_b.id not in {t["id"] for t in staff_result["results"]["tasks"]}
    assert staff_result["totals"]["workflow_runs"] == 1
    assert staff_result["totals"]["tasks"] == 2

    # Run id matches the numeric id search, and failed text matches the error.
    by_id = await unified_search(
        q=str(run_own.id), page=1, page_size=20, current_user=admin_a, db=session
    )
    assert {r["id"] for r in by_id["results"]["runs"]} == {run_own.id}
    by_error = await unified_search(
        q="reset failed", page=1, page_size=20, current_user=admin_a, db=session
    )
    assert {r["id"] for r in by_error["results"]["runs"]} == {run_own.id}
