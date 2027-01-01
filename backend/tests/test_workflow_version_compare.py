"""Workflow version compare: snapshot diff and endpoint."""

import uuid

import pytest
from fastapi import HTTPException

from app.api import workflows
from app.models.auth import User
from app.models.schemas import Workflow, WorkflowVersion
from app.models.tenancy import Tenant
from app.services.workflow_version_service import compare_snapshots, compare_versions


BASE_SNAPSHOT = {
    "name": "Order Sync",
    "description": "v1",
    "config": {"retries": 1, "flag": True},
    "tags": ["ops"],
    "entry_form_id": None,
    "service_id": None,
    "environment": "test",
    "steps": [
        {
            "step_type": "delay",
            "title": "Wait",
            "definition": {"seconds": 5},
            "position": 0,
            "condition_expr": "",
            "is_enabled": True,
            "description": "",
            "max_retries": 0,
            "retry_delay_seconds": 0,
            "failure_hook_url": "",
        },
        {
            "step_type": "end",
            "title": "Done",
            "definition": {},
            "position": 1,
            "condition_expr": "",
            "is_enabled": True,
            "description": "",
            "max_retries": 0,
            "retry_delay_seconds": 0,
            "failure_hook_url": "",
        },
    ],
}


def test_compare_snapshots_identical():
    result = compare_snapshots(BASE_SNAPSHOT, BASE_SNAPSHOT)
    assert result["summary"]["identical"] is True
    assert result["field_changes"] == []
    assert all(row["status"] == "unchanged" for row in result["steps"])


def test_compare_snapshots_fields_and_steps():
    changed = {
        **BASE_SNAPSHOT,
        "name": "Order Sync v2",
        "description": "v2",
        "config": {"retries": 2, "flag": True, "backoff": 3},
        "steps": [
            {
                **BASE_SNAPSHOT["steps"][0],
                "definition": {"seconds": 10},
                "title": "Wait longer",
            },
            {
                "step_type": "approval",
                "title": "Approve",
                "definition": {},
                "position": 1,
                "condition_expr": "",
                "is_enabled": True,
                "description": "",
                "max_retries": 0,
                "retry_delay_seconds": 0,
                "failure_hook_url": "",
            },
            {
                **BASE_SNAPSHOT["steps"][1],
                "position": 2,
            },
        ],
    }

    result = compare_snapshots(BASE_SNAPSHOT, changed)
    fields = {c["path"]: c for c in result["field_changes"]}
    assert fields["name"]["kind"] == "changed"
    assert fields["config.retries"]["before"] == 1
    assert fields["config.retries"]["after"] == 2
    assert fields["config.backoff"]["kind"] == "added"

    statuses = [row["status"] for row in result["steps"]]
    assert statuses == ["changed", "changed", "added"]
    first = result["steps"][0]
    changes = {c["path"]: c for c in first["changes"]}
    assert changes["definition.seconds"]["before"] == 5
    assert changes["definition.seconds"]["after"] == 10
    assert changes["title"]["after"] == "Wait longer"

    summary = result["summary"]
    assert summary["identical"] is False
    assert summary["fields_changed"] == len(result["field_changes"])
    assert summary["steps_changed"] == 2
    assert summary["steps_added"] == 1
    assert summary["steps_removed"] == 0


def test_compare_snapshots_removed_step():
    shorter = {**BASE_SNAPSHOT, "steps": BASE_SNAPSHOT["steps"][:1]}
    result = compare_snapshots(BASE_SNAPSHOT, shorter)
    assert result["steps"][0]["status"] == "unchanged"
    assert result["steps"][1]["status"] == "removed"
    assert result["summary"]["steps_removed"] == 1


async def _seed_versions(session):
    tenant = Tenant(name="Version Tenant", slug=f"ver-{uuid.uuid4().hex[:12]}")
    session.add(tenant)
    await session.flush()
    tenant_id = tenant.id
    user = User(
        username=f"ver-admin-{tenant_id}",
        email=f"ver-{tenant_id}@test.local",
        password_hash="x",
        role="admin",
        tenant_id=tenant_id,
    )
    workflow = Workflow(name="Version Workflow", tenant_id=tenant_id, config={})
    session.add_all([user, workflow])
    await session.flush()
    v1 = WorkflowVersion(
        workflow_id=workflow.id,
        version_number=1,
        label="first",
        snapshot=BASE_SNAPSHOT,
    )
    changed_snap = {**BASE_SNAPSHOT, "name": "Version Workflow v2"}
    v2 = WorkflowVersion(
        workflow_id=workflow.id,
        version_number=2,
        label="second",
        snapshot=changed_snap,
    )
    session.add_all([v1, v2])
    await session.flush()
    return user, workflow, v1, v2


@pytest.mark.asyncio
async def test_compare_versions_endpoint(db_session):
    session = db_session
    user, workflow, v1, v2 = await _seed_versions(session)

    result = await workflows.compare_workflow_versions(
        workflow_id=workflow.id,
        from_version_id=v1.id,
        to_version_id=v2.id,
        developer=user,
        db=session,
    )
    assert result["from_version"]["version_number"] == 1
    assert result["to_version"]["version_number"] == 2
    assert result["summary"]["identical"] is False
    assert result["field_changes"][0]["path"] == "name"
    assert result["steps"][0]["status"] == "unchanged"

    with pytest.raises(HTTPException) as exc:
        await workflows.compare_workflow_versions(
            workflow_id=workflow.id,
            from_version_id=v1.id,
            to_version_id=99999,
            developer=user,
            db=session,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_compare_versions_rejects_other_workflow_version(db_session):
    session = db_session
    user, workflow, v1, _ = await _seed_versions(session)
    other_wf = Workflow(name="Other Workflow", tenant_id=workflow.tenant_id, config={})
    session.add(other_wf)
    await session.flush()
    other_v = WorkflowVersion(
        workflow_id=other_wf.id,
        version_number=1,
        label="",
        snapshot=BASE_SNAPSHOT,
    )
    session.add(other_v)
    await session.flush()

    result = await compare_versions(session, workflow.id, v1.id, other_v.id)
    assert result is None
