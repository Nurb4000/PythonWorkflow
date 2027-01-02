"""Tests for the last residual limits from the findings document."""
import asyncio
import base64
import pickle
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.auth import User
from app.models.role_permissions import RolePermission
from app.models.roles import CustomRole
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services import step_executors as se
from app.services.step_executors import (
    CmdbUpdateExecutor,
    CustomCodeExecutor,
    DatabaseQueryExecutor,
    FormExecutor,
    LoopExecutor,
    ProgrammableDelayExecutor,
    SubWorkflowExecutor,
)

# --------------------------------------------------------------------------- #
# Residual 3: short-lived poll session (row must be visible across connections)
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_subworkflow_poll_uses_short_lived_session(db_session, monkeypatch):
    wf = Workflow(name="poll-wf", is_active=True)
    db_session.add(wf)
    await db_session.flush()
    run = WorkflowRun(workflow_id=wf.id, status="completed")
    db_session.add(run)
    await db_session.commit()
    run_id = run.id

    real_sleep = asyncio.sleep

    async def quick_sleep(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", quick_sleep)
    await SubWorkflowExecutor()._wait_for_run_completion(db_session, run_id, timeout=2)


# --------------------------------------------------------------------------- #
# Residual 5: configurable depth limits
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_loop_depth_limit_uses_setting(monkeypatch):
    monkeypatch.setattr(settings, "max_loop_depth", 1)
    with pytest.raises(ValueError, match="maximum of 1"):
        await LoopExecutor().execute({"_loop_depth": 1}, {})


@pytest.mark.asyncio
async def test_subworkflow_depth_limit_uses_setting(db_session, monkeypatch):
    tenant = Tenant(name="depth-t", slug="depth-t")
    db_session.add(tenant)
    await db_session.flush()
    admin = User(
        username="depth-admin", email="depth-admin@test.local",
        password_hash="x", role="admin", roles=[], is_active=True, tenant_id=tenant.id,
    )
    parent = Workflow(name="depth-parent", is_active=True, tenant_id=tenant.id, owner_user_id=None)
    target = Workflow(name="depth-target", is_active=True, tenant_id=tenant.id)
    db_session.add_all([admin, parent, target])
    await db_session.flush()
    parent.owner_user_id = admin.id
    run = WorkflowRun(
        workflow_id=parent.id, status="running", input_data={},
        custom_data={"triggered_by_user_id": admin.id}, tenant_id=tenant.id,
    )
    db_session.add(run)
    await db_session.commit()

    monkeypatch.setattr(settings, "max_subworkflow_depth", 0)
    with pytest.raises(ValueError, match="maximum of 0"):
        await SubWorkflowExecutor().execute(
            {"_workflow_run_id": run.id},
            {"workflow_id": target.id, "execution_mode": "async"},
            db=db_session,
        )


# --------------------------------------------------------------------------- #
# Residual 6: cron delay uses scheduler timezone
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_cron_delay_uses_scheduler_timezone(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_timezone", "America/New_York")
    real_sleep = asyncio.sleep

    async def quick_sleep(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", quick_sleep)
    result = await ProgrammableDelayExecutor().execute(
        {}, {"delay_type": "cron", "cron_expression": "0 9 * * *"}, db=None
    )
    target = ZoneInfo("America/New_York")
    assert result["next_run_at"].endswith(("-05:00", "-04:00"))
    from datetime import datetime

    parsed = datetime.fromisoformat(result["next_run_at"])
    assert parsed.utcoffset() == target.utcoffset(parsed.replace(tzinfo=None))
    assert parsed.hour == 9 and parsed.minute == 0


# --------------------------------------------------------------------------- #
# Residual 4: fail closed with no run user; tenant row scope
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_database_query_fails_closed_without_run_user(db_session):
    wf = Workflow(name="no-user-wf", is_active=True)
    db_session.add(wf)
    await db_session.flush()
    run = WorkflowRun(workflow_id=wf.id, status="running", input_data={}, custom_data={})
    db_session.add(run)
    await db_session.commit()
    with pytest.raises(ValueError, match="no triggering user"):
        await DatabaseQueryExecutor().execute(
            {"_workflow_run_id": run.id},
            {"type": "select", "table": "users"},
            db=db_session,
        )


@pytest.mark.asyncio
async def test_database_query_scopes_rows_to_run_user_tenant(db_session):
    t1 = Tenant(name="scope-a", slug="scope-a")
    t2 = Tenant(name="scope-b", slug="scope-b")
    user_a = User(username="scope-u-a", email="scope-a@test.local", password_hash="x",
                  role="user", roles=[], is_active=True)
    user_b = User(username="scope-u-b", email="scope-b@test.local", password_hash="x",
                  role="user", roles=[], is_active=True)
    role = CustomRole(name="scope-viewer", permissions=[])
    wf = Workflow(name="scope-wf", is_active=True)
    db_session.add_all([t1, t2, user_a, user_b, role, wf])
    await db_session.flush()
    user_a.tenant_id = t1.id
    user_b.tenant_id = t2.id
    user_a.roles = [role.name]
    db_session.add(RolePermission(
        role_id=role.id, table_name="users", can_view=True, visible_fields=["*"],
    ))
    run = WorkflowRun(
        workflow_id=wf.id, status="running", input_data={},
        custom_data={"triggered_by_user_id": user_a.id}, tenant_id=t1.id,
    )
    db_session.add(run)
    await db_session.commit()

    # Built-in privileged role is not needed: give user_a a custom role with view access.
    result = await DatabaseQueryExecutor().execute(
        {"_workflow_run_id": run.id},
        {"type": "select", "table": "users", "columns": "username, tenant_id"},
        db=db_session,
    )
    assert result["rows"]
    assert all(r["tenant_id"] == t1.id for r in result["rows"])
    assert "scope-u-b" not in {r["username"] for r in result["rows"]}


# --------------------------------------------------------------------------- #
# Residual 2: compensation for database_query, form and cmdb_update
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_database_query_update_compensation_restores_row(db_session):
    user = User(username="comp-upd", email="before@test.local", password_hash="x",
                role="user", roles=[], is_active=True)
    db_session.add(user)
    await db_session.commit()
    executor = DatabaseQueryExecutor()
    out = await executor.execute(
        {},
        {"type": "update", "table": "users", "data": {"email": "after@test.local"},
         "conditions": {"id": user.id}},
        db=db_session,
    )
    await db_session.commit()
    detail = await executor.compensate({}, {}, out, db=db_session)
    await db_session.commit()
    assert detail["compensated"] is True
    refreshed = (await db_session.execute(
        select(User).where(User.id == user.id).execution_options(populate_existing=True)
    )).scalar_one()
    assert refreshed.email == "before@test.local"


@pytest.mark.asyncio
async def test_database_query_delete_compensation_reinserts_row(db_session):
    user = User(username="comp-del", email="del@test.local", password_hash="x",
                role="user", roles=[], is_active=True)
    db_session.add(user)
    await db_session.commit()
    uid = user.id
    executor = DatabaseQueryExecutor()
    out = await executor.execute(
        {},
        {"type": "delete", "table": "users", "conditions": {"id": uid}},
        db=db_session,
    )
    await db_session.commit()
    db_session.expire_all()
    assert await db_session.get(User, uid) is None
    detail = await executor.compensate({}, {}, out, db=db_session)
    await db_session.commit()
    db_session.expire_all()
    assert detail["compensated"] is True
    assert await db_session.get(User, uid) is not None


@pytest.mark.asyncio
async def test_database_query_insert_compensation_deletes_row(db_session):
    executor = DatabaseQueryExecutor()
    out = await executor.execute(
        {},
        {"type": "insert", "table": "users",
         "data": {"username": "comp-ins", "email": "ins@test.local",
                  "password_hash": "x", "role": "user"}},
        db=db_session,
    )
    await db_session.commit()
    assert (await db_session.execute(select(User).where(User.username == "comp-ins"))).first()
    detail = await executor.compensate({}, {}, out, db=db_session)
    await db_session.commit()
    assert detail["compensated"] is True
    assert (await db_session.execute(select(User).where(User.username == "comp-ins"))).first() is None


class _FakeCompDB:
    def __init__(self, obj):
        self.obj = obj
        self.deleted = None

    async def get(self, model, pk):
        return self.obj

    async def delete(self, obj):
        self.deleted = obj

    async def flush(self):
        pass


@pytest.mark.asyncio
async def test_form_compensation_deletes_created_submission():
    db = _FakeCompDB(SimpleNamespace(id=11))
    detail = await FormExecutor().compensate(
        {}, {}, {"created_new": True, "submission_id": 11}, db=db
    )
    assert detail["compensated"] is True
    assert db.deleted is not None
    reused = await FormExecutor().compensate(
        {}, {}, {"created_new": False, "submission_id": 11}, db=db
    )
    assert reused["compensated"] is False


@pytest.mark.asyncio
async def test_cmdb_update_compensation_restores_fields():
    item = SimpleNamespace(id=5, ci_data={"cpu": 2}, status="active", name="old")
    db = _FakeCompDB(item)
    detail = await CmdbUpdateExecutor().compensate(
        {}, {},
        {"updated": True, "ci_id": 5, "previous_ci_data": {"cpu": 2},
         "previous_status": "active", "previous_name": "old"},
        db=db,
    )
    assert detail["compensated"] is True
    assert item.ci_data == {"cpu": 2}
    assert item.status == "active"
    assert item.name == "old"


# --------------------------------------------------------------------------- #
# Residual 1: optional Docker sandbox and honest custom-code compensation
# --------------------------------------------------------------------------- #

def test_docker_sandbox_command_is_locked_down(monkeypatch):
    captured = {}
    result = base64.b64encode(pickle.dumps(("ok", {"answer": 42})))

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout=result, stderr=b"")

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr("subprocess.run", fake_run)

    out = se._run_custom_code_in_docker("output['answer'] = 42", {}, 5)
    assert out == {"answer": 42}
    cmd = captured["cmd"]
    for needle in ("--network", "none", "--read-only", "--cap-drop", "ALL",
                   "no-new-privileges", "--pids-limit", "--memory", "--user",
                   "65534:65534"):
        assert needle in cmd


@pytest.mark.asyncio
async def test_custom_code_docker_mode_uses_container(monkeypatch):
    monkeypatch.setattr(settings, "custom_code_sandbox_mode", "docker")
    called = {}

    def fake_docker(code, input_data, timeout):
        called["code"] = code
        return {"answer": 7}

    monkeypatch.setattr(se, "_run_custom_code_in_docker", fake_docker)
    result = await CustomCodeExecutor().execute({}, {"code": "output['answer']=7"})
    assert result["answer"] == 7
    assert called["code"] == "output['answer']=7"


@pytest.mark.asyncio
async def test_custom_code_compensation_is_explicit_noop():
    detail = await CustomCodeExecutor().compensate({}, {}, {})
    assert detail["compensated"] is False
    assert "cannot be reversed" in detail["note"]
