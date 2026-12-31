"""Engine items 6/9: per-run-user permission checks.

Engine item 6: DatabaseQueryExecutor bypassed the table/field permissions used
by /data-query. Engine item 9: SubWorkflowExecutor checked tenant equality but
not whether the parent run's user may access the target workflow. Runs now carry
``triggered_by_user_id`` (set by server endpoints; stored in run.custom_data),
with the workflow owner/creator as fallback for system triggers.
"""
import uuid

import pytest

from app.models.auth import User
from app.models.roles import CustomRole
from app.models.role_permissions import RolePermission
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services import workflow_engine as we_module
from app.services.step_executors import DatabaseQueryExecutor, SubWorkflowExecutor


def _uid():
    return uuid.uuid4().hex[:10]


async def _make_user_role(db, role_name, table_perms):
    role = CustomRole(name=f"r-{role_name}-{_uid()}", permissions=[])
    user = User(
        username=f"u-{_uid()}", email=f"{_uid()}@test.local", password_hash="x",
        role="user", roles=[role.name], is_active=True,
    )
    wf = Workflow(name=f"wf-{_uid()}", is_active=True)
    db.add_all([role, user, wf])
    await db.flush()
    for table, kwargs in table_perms:
        db.add(RolePermission(role_id=role.id, table_name=table, **kwargs))
    await db.flush()
    return user, wf


async def _make_run(db, workflow_id, custom_data=None, tenant_id=None):
    run = WorkflowRun(
        workflow_id=workflow_id, status="running", input_data={},
        custom_data=custom_data or {}, tenant_id=tenant_id,
    )
    db.add(run)
    await db.flush()
    return run


@pytest.mark.asyncio
async def test_database_query_select_filters_fields_by_run_user(db_session):
    user, wf = await _make_user_role(
        db_session, "viewer",
        [("users", dict(can_view=True, visible_fields=["username"]))],
    )
    run = await _make_run(db_session, wf.id, {"triggered_by_user_id": user.id})

    result = await DatabaseQueryExecutor().execute(
        {"_workflow_run_id": run.id},
        {"type": "select", "table": "users", "columns": "username, password_hash"},
        db=db_session,
    )
    assert result["rows"]
    assert all(set(r.keys()) == {"username"} for r in result["rows"])
    assert {r["username"] for r in result["rows"]} >= {user.username}


@pytest.mark.asyncio
async def test_database_query_denied_without_table_permission(db_session):
    user, wf = await _make_user_role(db_session, "noperm", [])
    run = await _make_run(db_session, wf.id, {"triggered_by_user_id": user.id})

    with pytest.raises(ValueError, match="Access denied to table: users"):
        await DatabaseQueryExecutor().execute(
            {"_workflow_run_id": run.id},
            {"type": "select", "table": "users"},
            db=db_session,
        )


@pytest.mark.asyncio
async def test_database_query_write_requires_edit_and_editable_fields(db_session):
    user, wf = await _make_user_role(
        db_session, "editor",
        [("users", dict(can_view=True, can_edit=True, visible_fields=["username"],
                        editable_fields=["username"]))],
    )
    run = await _make_run(db_session, wf.id, {"triggered_by_user_id": user.id})

    # Table allows edit, but email is not in editable_fields.
    with pytest.raises(ValueError, match="Access denied to fields: email"):
        await DatabaseQueryExecutor().execute(
            {"_workflow_run_id": run.id},
            {"type": "update", "table": "users", "data": {"email": "nope@test.local"},
             "conditions": {"id": user.id}},
            db=db_session,
        )

    # A role with view only cannot update at all.
    user2, wf2 = await _make_user_role(
        db_session, "readonly",
        [("users", dict(can_view=True, can_edit=False, visible_fields=["username"]))],
    )
    run2 = await _make_run(db_session, wf2.id, {"triggered_by_user_id": user2.id})
    with pytest.raises(ValueError, match="Access denied to table: users"):
        await DatabaseQueryExecutor().execute(
            {"_workflow_run_id": run2.id},
            {"type": "update", "table": "users", "data": {"username": "x"},
             "conditions": {"id": user2.id}},
            db=db_session,
        )


@pytest.mark.asyncio
async def test_database_query_admin_bypasses_role_rows(db_session):
    admin = User(
        username=f"a-{_uid()}", email=f"{_uid()}@test.local", password_hash="x",
        role="admin", roles=[], is_active=True,
    )
    wf = Workflow(name=f"wf-{_uid()}", is_active=True)
    db_session.add_all([admin, wf])
    await db_session.flush()
    run = await _make_run(db_session, wf.id, {"triggered_by_user_id": admin.id})

    result = await DatabaseQueryExecutor().execute(
        {"_workflow_run_id": run.id},
        {"type": "select", "table": "users", "columns": "username, password_hash"},
        db=db_session,
    )
    assert result["rows"]
    assert "password_hash" in result["rows"][0]


@pytest.mark.asyncio
async def test_database_query_system_run_uses_workflow_owner_permissions(db_session):
    owner, wf = await _make_user_role(db_session, "owner-noperm", [])
    wf.owner_user_id = owner.id
    await db_session.flush()
    run = await _make_run(db_session, wf.id, custom_data={})

    with pytest.raises(ValueError, match="Access denied to table: users"):
        await DatabaseQueryExecutor().execute(
            {"_workflow_run_id": run.id},
            {"type": "select", "table": "users"},
            db=db_session,
        )


@pytest.mark.asyncio
async def test_trigger_workflow_persists_triggering_user_id(db_session, monkeypatch):
    from app.schemas.workflow import WorkflowRunCreate
    from app.services.workflow_engine import WorkflowEngine

    user, wf = await _make_user_role(db_session, "trigger", [])
    await db_session.commit()
    engine = WorkflowEngine()
    monkeypatch.setattr(engine, "_spawn_run", lambda run_id: None)
    run = await engine.trigger_workflow(
        db_session, wf.id,
        WorkflowRunCreate(triggered_by_user_id=user.id, triggered_by="manual"),
    )
    assert run.custom_data["triggered_by_user_id"] == user.id


@pytest.mark.asyncio
async def test_subworkflow_denies_target_without_user_access(db_session, monkeypatch):
    t = Tenant(name=f"t-{_uid()}", slug=f"t-{_uid()}")
    db_session.add(t)
    await db_session.flush()
    user, parent_wf = await _make_user_role(db_session, "sub-denied", [])
    user.tenant_id = t.id
    parent_wf.tenant_id = t.id
    target = Workflow(name=f"target-{_uid()}", is_active=True, tenant_id=t.id)
    db_session.add(target)
    await db_session.flush()
    parent_run = await _make_run(
        db_session, parent_wf.id, {"triggered_by_user_id": user.id}, tenant_id=t.id
    )
    await db_session.commit()

    async def must_not_trigger(*args, **kwargs):
        raise AssertionError("trigger_workflow must not be called")

    monkeypatch.setattr(we_module.workflow_engine, "trigger_workflow", must_not_trigger)
    with pytest.raises(ValueError, match="Access denied to sub-workflow"):
        await SubWorkflowExecutor().execute(
            {"_workflow_run_id": parent_run.id},
            {"workflow_id": target.id, "execution_mode": "async"},
            db=db_session,
        )


@pytest.mark.asyncio
async def test_subworkflow_propagates_parent_run_user_to_child(db_session, monkeypatch):
    t = Tenant(name=f"t-{_uid()}", slug=f"t-{_uid()}")
    db_session.add(t)
    await db_session.flush()
    admin = User(
        username=f"a-{_uid()}", email=f"{_uid()}@test.local", password_hash="x",
        role="admin", roles=[], is_active=True, tenant_id=t.id,
    )
    parent_wf = Workflow(name=f"parent-{_uid()}", is_active=True, tenant_id=t.id)
    target = Workflow(name=f"target-{_uid()}", is_active=True, tenant_id=t.id)
    db_session.add_all([admin, parent_wf, target])
    await db_session.flush()
    parent_run = await _make_run(
        db_session, parent_wf.id, {"triggered_by_user_id": admin.id}, tenant_id=t.id
    )
    await db_session.commit()

    captured = {}
    child = WorkflowRun(workflow_id=target.id, tenant_id=t.id, status="pending")

    async def fake_trigger(db, workflow_id, run_data):
        captured["run_data"] = run_data
        db.add(child)
        await db.flush()
        return child

    monkeypatch.setattr(we_module.workflow_engine, "trigger_workflow", fake_trigger)
    result = await SubWorkflowExecutor().execute(
        {"_workflow_run_id": parent_run.id},
        {"workflow_id": target.id, "execution_mode": "async"},
        db=db_session,
    )
    assert result["success"] is True
    assert captured["run_data"].triggered_by_user_id == admin.id
