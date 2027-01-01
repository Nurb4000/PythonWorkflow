"""Run diff: compare two runs of the same workflow (service and API)."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import workflow_runs
from app.models.auth import User
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services.run_diff_service import build_run_diff, diff_values


def _run(**overrides):
    base = dict(
        id=1,
        workflow_id=10,
        workflow_name="Order Sync",
        status="completed",
        triggered_by="manual",
        created_at=None,
        started_at=None,
        completed_at=None,
        duration_seconds=2.5,
        error_message="",
        input_data={"order": 1, "region": "EU"},
        output_data={"ok": True},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _inst(**overrides):
    base = dict(
        id=1,
        step_id=5,
        step_title="Call API",
        step_type="api_call",
        position=0,
        status="completed",
        duration_seconds=1.25,
        custom_data={"route_taken": [6]},
        error_message="",
        input_data={"a": 1},
        output_data={"result": "old"},
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_diff_values_reports_added_removed_changed_with_nested_paths():
    before = {"a": 1, "b": {"c": 2, "d": 4}, "gone": True}
    after = {"a": 2, "b": {"c": 2, "d": 5}, "new": "x"}

    changes = diff_values(before, after)
    by_path = {change["path"]: change for change in changes}

    assert by_path["a"] == {"path": "a", "kind": "changed", "before": 1, "after": 2}
    assert by_path["b.d"] == {"path": "b.d", "kind": "changed", "before": 4, "after": 5}
    assert by_path["gone"]["kind"] == "removed"
    assert by_path["new"] == {
        "path": "new",
        "kind": "added",
        "before": None,
        "after": "x",
    }
    assert "b.c" not in by_path
    assert diff_values({"x": 1}, {"x": 1}) == []


def test_build_run_diff_marks_identical_runs():
    run_a = _run()
    run_b = _run(id=2)
    step = _inst()

    diff = build_run_diff(run_a, [step], run_b, [_inst(id=2)])

    assert diff["same_workflow"] is True
    assert diff["summary"]["identical"] is True
    assert diff["summary"]["steps_changed"] == 0
    assert diff["input_changes"] == []
    assert diff["steps"][0]["changed"] is False


def test_build_run_diff_reports_changes_and_only_steps():
    run_a = _run(status="failed", error_message="boom", duration_seconds=2.5)
    run_b = _run(
        id=2,
        status="completed",
        error_message="",
        input_data={"order": 2, "extra": True},
        output_data={"ok": False},
    )

    steps_a = [
        _inst(
            id=1,
            step_id=5,
            status="failed",
            error_message="boom",
            custom_data={"route_taken": []},
            output_data={"result": "old"},
        ),
        _inst(id=2, step_id=6, position=1, step_title="Only A"),
    ]
    steps_b = [
        _inst(
            id=3,
            step_id=5,
            status="completed",
            error_message="",
            output_data={"result": "new"},
        ),
        _inst(id=4, step_id=7, position=2, step_title="Only B"),
    ]

    diff = build_run_diff(run_a, steps_a, run_b, steps_b)

    assert diff["summary"]["identical"] is False
    assert diff["summary"]["status_changed"] is True
    assert diff["summary"]["input_changed"] is True
    assert diff["summary"]["output_changed"] is True
    assert diff["summary"]["error_changed"] is True
    assert diff["summary"]["steps_only_a"] == 1
    assert diff["summary"]["steps_only_b"] == 1

    input_paths = {c["path"]: c for c in diff["input_changes"]}
    assert input_paths["order"]["before"] == 1 and input_paths["order"]["after"] == 2
    assert input_paths["region"]["kind"] == "removed"
    assert input_paths["extra"]["kind"] == "added"

    shared = next(row for row in diff["steps"] if row["step_id"] == 5)
    assert shared["only_in"] is None
    assert shared["status_changed"] is True
    assert shared["error_changed"] is True
    assert shared["duration_a"] == 1.25 and shared["duration_b"] == 1.25
    assert shared["output_changes"] == [
        {"path": "result", "kind": "changed", "before": "old", "after": "new"}
    ]

    only_a = next(row for row in diff["steps"] if row["step_id"] == 6)
    only_b = next(row for row in diff["steps"] if row["step_id"] == 7)
    assert only_a["only_in"] == "a" and only_a["status_a"] == "completed"
    assert only_b["only_in"] == "b" and only_b["status_b"] == "completed"


async def _seed_diff_runs(session):
    tenant = Tenant(name="Diff Tenant", slug=f"diff-{uuid.uuid4().hex[:12]}")
    session.add(tenant)
    await session.flush()
    tenant_id = tenant.id
    user = User(
        username=f"diff-admin-{tenant_id}",
        email=f"diff-{tenant_id}@test.local",
        password_hash="x",
        role="admin",
        tenant_id=tenant_id,
    )
    wf = Workflow(name="Diff Workflow", tenant_id=tenant_id, config={})
    session.add_all([user, wf])
    await session.flush()

    run_a = WorkflowRun(
        workflow_id=wf.id,
        tenant_id=tenant_id,
        status="failed",
        workflow_name="Diff Workflow",
        input_data={"x": 1},
        output_data={"y": 1},
        error_message="boom",
    )
    run_b = WorkflowRun(
        workflow_id=wf.id,
        tenant_id=tenant_id,
        status="completed",
        workflow_name="Diff Workflow",
        input_data={"x": 2},
        output_data={"y": 2},
        error_message="",
    )
    session.add_all([run_a, run_b])
    await session.flush()

    step_a = StepInstance(
        workflow_run_id=run_a.id,
        tenant_id=tenant_id,
        step_id=None,
        step_title="Step",
        step_type="delay",
        position=0,
        status="failed",
        input_data={"a": 1},
        output_data={"out": "old"},
        error_message="boom",
    )
    step_b = StepInstance(
        workflow_run_id=run_b.id,
        tenant_id=tenant_id,
        step_id=None,
        step_title="Step",
        step_type="delay",
        position=0,
        status="completed",
        input_data={"a": 2},
        output_data={"out": "new"},
        error_message="",
    )
    session.add_all([step_a, step_b])
    await session.flush()
    return user, wf, run_a, run_b


@pytest.mark.asyncio
async def test_diff_endpoint_returns_changes_and_checks_access(db_session):
    session = db_session
    user, wf, run_a, run_b = await _seed_diff_runs(session)

    result = await workflow_runs.diff_runs(
        run_id=run_a.id,
        other_run_id=run_b.id,
        current_user=user,
        db=session,
    )

    assert result["same_workflow"] is True
    assert result["run_a"]["id"] == run_a.id
    assert result["run_b"]["id"] == run_b.id
    assert result["summary"]["identical"] is False
    assert result["steps"][0]["status_a"] == "failed"
    assert result["steps"][0]["status_b"] == "completed"
    assert result["input_changes"][0]["path"] == "x"

    with pytest.raises(HTTPException) as exc:
        await workflow_runs.diff_runs(
            run_id=run_a.id,
            other_run_id=99999,
            current_user=user,
            db=session,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_diff_endpoint_rejects_different_workflows(db_session):
    session = db_session
    user, wf_a, run_a, _ = await _seed_diff_runs(session)
    other_wf = Workflow(name="Other Workflow", tenant_id=user.tenant_id, config={})
    session.add(other_wf)
    await session.flush()
    other_run = WorkflowRun(
        workflow_id=other_wf.id,
        tenant_id=user.tenant_id,
        status="completed",
        workflow_name="Other Workflow",
        input_data={},
        output_data={},
    )
    session.add(other_run)
    await session.flush()

    with pytest.raises(HTTPException) as exc:
        await workflow_runs.diff_runs(
            run_id=run_a.id,
            other_run_id=other_run.id,
            current_user=user,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "different workflows" in exc.value.detail
