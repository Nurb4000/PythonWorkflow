"""Task escalation rules regression tests.

Covers rule CRUD/validation, reminder before deadline, auto-reassign,
escalate-to-manager, auto-approve/deny on expiry with workflow resume,
workflow scoping, one-time firing, and the scheduler hook.
"""
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import notifications as notif_api
from app.models.auth import User
from app.models.schemas import Notification, Task, Workflow, WorkflowRun
from app.services import task_escalation_service as svc
from app.services.auth_service import pwd_context
from app.services.scheduler import SchedulerService


async def _make_user(db, *, role="staff", custom_data=None):
    username = f"esc-{uuid.uuid4().hex[:10]}"
    user = User(
        username=username,
        email=f"{username}@esc.test",
        password_hash=pwd_context.hash("strongpassword123"),
        role=role,
        is_active=True,
        is_verified=True,
        custom_data=custom_data or {},
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _make_task(db, owner, *, age_hours=0.0, **extra):
    task = Task(
        title="Escalation task",
        description="",
        status="open",
        assigned_to_user_id=owner.id if owner else None,
        task_data={},
        result_data={},
        custom_data={},
        is_active=True,
    )
    for key, value in extra.items():
        setattr(task, key, value)
    db.add(task)
    await db.commit()
    await db.refresh(task)
    task.created_at = datetime.now(UTC) - timedelta(hours=age_hours)
    await db.commit()
    await db.refresh(task)
    return task


async def _notifications(db, task_id):
    return list(
        (
            await db.execute(
                select(Notification).where(Notification.related_entity_id == task_id)
            )
        ).scalars().all()
    )


@pytest.mark.asyncio
async def test_rule_crud_validation_and_tenant_scope(db_session):
    tenant_id = None
    with pytest.raises(ValueError, match="cannot be empty"):
        await svc.create_rule(db_session, name="  ")
    with pytest.raises(ValueError, match="trigger_type"):
        await svc.create_rule(db_session, name="Bad trigger", trigger_type="later")
    with pytest.raises(ValueError, match="action"):
        await svc.create_rule(db_session, name="Bad action", action="explode")
    with pytest.raises(ValueError, match="negative"):
        await svc.create_rule(db_session, name="Bad offset", offset_minutes=-5)
    with pytest.raises(ValueError, match="fallback_hours"):
        await svc.create_rule(db_session, name="Bad fallback", fallback_hours=0)
    with pytest.raises(ValueError, match="requires target"):
        await svc.create_rule(db_session, name="No target", action="reassign")

    target = await _make_user(db_session)
    rule = await svc.create_rule(
        db_session,
        tenant_id=tenant_id,
        name="Reassign overdue",
        action="reassign",
        trigger_type="after_due",
        offset_minutes=30,
        target_user_id=target.id,
    )
    assert rule.id is not None
    listed = await svc.list_rules(db_session, tenant_id)
    assert [r.id for r in listed] == [rule.id]

    updated = await svc.update_rule(
        db_session, rule.id, tenant_id=tenant_id, name="Remind soon",
        action="remind", target_user_id=None, enabled=False,
    )
    assert updated.name == "Remind soon"
    assert updated.enabled is False
    assert updated.action == "remind"

    with pytest.raises(ValueError, match="not found"):
        await svc.get_rule(db_session, rule.id, tenant_id=999999)
    with pytest.raises(ValueError, match="not found"):
        await svc.get_rule(db_session, 999999, tenant_id=tenant_id)

    await svc.delete_rule(db_session, rule.id, tenant_id=tenant_id)
    assert await svc.list_rules(db_session, tenant_id) == []


@pytest.mark.asyncio
async def test_reminder_before_due_fires_once(db_session):
    owner = await _make_user(db_session)
    task = await _make_task(db_session, owner, age_hours=3.0, ola_closure_target_hours=4)
    rule = await svc.create_rule(
        db_session,
        name="Remind before deadline",
        trigger_type="before_due",
        offset_minutes=120,
        action="remind",
        message="Please finish this task soon.",
    )
    now = datetime.now(UTC)
    first = await svc.process_escalation_rules(db_session, now)
    assert first["reminded"] == 1
    assert first["total"] == 1
    notes = await _notifications(db_session, task.id)
    assert any(n.user_id == owner.id and n.type == "task_reminder" and
               "Please finish" in n.message for n in notes)

    await db_session.refresh(task)
    assert str(rule.id) in task.custom_data["escalation_rule_runs"]

    second = await svc.process_escalation_rules(db_session, now + timedelta(minutes=5))
    assert second["total"] == 0

    # A task whose reminder window has not started is left alone.
    fresh = await _make_task(db_session, owner, age_hours=0.0, ola_closure_target_hours=4)
    rule2 = await svc.create_rule(
        db_session, name="Too early", trigger_type="before_due",
        offset_minutes=30, action="remind",
    )
    assert rule2.id != rule.id
    await db_session.refresh(fresh)
    result = await svc.process_escalation_rules(db_session, now)
    assert result["total"] == 0


@pytest.mark.asyncio
async def test_auto_reassign_after_due(db_session):
    owner = await _make_user(db_session)
    target = await _make_user(db_session)
    task = await _make_task(db_session, owner, age_hours=10.0, ola_closure_target_hours=4)
    rule = await svc.create_rule(
        db_session,
        name="Reassign overdue",
        trigger_type="after_due",
        offset_minutes=0,
        action="reassign",
        target_user_id=target.id,
    )
    summary = await svc.process_escalation_rules(db_session, datetime.now(UTC))
    assert summary["reassigned"] == 1
    await db_session.refresh(task)
    assert task.assigned_to_user_id == target.id
    assert task.escalation_level == 1
    assert task.escalated_at is not None
    assert task.custom_data["reassignments"][0]["rule_id"] == rule.id
    notes = await _notifications(db_session, task.id)
    assert any(n.user_id == target.id and n.type == "task_assigned" for n in notes)


@pytest.mark.asyncio
async def test_escalate_to_manager_from_assignee_manager(db_session):
    manager = await _make_user(db_session)
    owner = await _make_user(db_session, custom_data={"manager_id": manager.id})
    task = await _make_task(db_session, owner, age_hours=10.0, ola_closure_target_hours=4)
    await svc.create_rule(
        db_session,
        name="Escalate to manager",
        trigger_type="after_due",
        action="escalate_manager",
        message="Overdue: manager action needed.",
    )
    summary = await svc.process_escalation_rules(db_session, datetime.now(UTC))
    assert summary["escalated"] == 1
    await db_session.refresh(task)
    assert task.escalation_level == 1
    notes = await _notifications(db_session, task.id)
    assert any(n.user_id == manager.id and n.type == "task_escalated" and
               "manager action needed" in n.message for n in notes)
    assert not any(n.user_id == owner.id for n in notes)


@pytest.mark.asyncio
async def test_auto_approve_and_auto_deny_complete_task_and_resume(db_session, monkeypatch):
    owner = await _make_user(db_session)
    workflow = Workflow(name="Escalation WF")
    db_session.add(workflow)
    await db_session.flush()
    run_approve = WorkflowRun(workflow_id=workflow.id, status="waiting", workflow_name=workflow.name)
    run_deny = WorkflowRun(workflow_id=workflow.id, status="waiting", workflow_name=workflow.name)
    db_session.add_all([run_approve, run_deny])
    await db_session.commit()
    await db_session.refresh(run_approve)
    await db_session.refresh(run_deny)

    approve_task = await _make_task(
        db_session, owner, age_hours=2.0, status="open", workflow_run_id=run_approve.id,
    )
    deny_task = await _make_task(
        db_session, owner, age_hours=2.0, status="owned", workflow_run_id=run_deny.id,
    )
    # Rule 1 approves tasks in the first workflow run only via a separate
    # workflow rule; use explicit expires_at values and shared on_due triggers.
    approve_task.workflow_run_id = run_approve.id
    approve_task.custom_data = {"expires_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}
    deny_task.workflow_run_id = run_deny.id
    deny_task.custom_data = {"expires_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}
    await db_session.commit()
    wf2 = Workflow(name="Escalation WF deny")
    db_session.add(wf2)
    await db_session.flush()
    run_deny.workflow_id = wf2.id
    await db_session.commit()

    await svc.create_rule(
        db_session, name="Auto approve", trigger_type="on_due", action="auto_approve",
        workflow_id=workflow.id,
    )
    await svc.create_rule(
        db_session, name="Auto deny", trigger_type="on_due", action="auto_deny",
        workflow_id=wf2.id,
    )

    mock_resume = AsyncMock()
    monkeypatch.setattr(
        "app.services.workflow_engine.workflow_engine.resume_workflow", mock_resume
    )
    summary = await svc.process_escalation_rules(db_session, datetime.now(UTC))
    assert summary["approved"] == 1
    assert summary["denied"] == 1

    await db_session.refresh(approve_task)
    assert approve_task.status == "completed"
    assert approve_task.result_data["approved"] is True
    assert approve_task.result_data["decision"] == "approved"
    assert approve_task.completed_at is not None

    await db_session.refresh(deny_task)
    assert deny_task.status == "completed"
    assert deny_task.result_data["approved"] is False
    assert deny_task.result_data["decision"] == "denied"

    resumed = {call.args[0] for call in mock_resume.await_args_list}
    assert resumed == {run_approve.id, run_deny.id}


@pytest.mark.asyncio
async def test_workflow_scope_and_disabled_rules_are_skipped(db_session):
    owner = await _make_user(db_session)
    wf_a = Workflow(name="Escalation scope A")
    wf_b = Workflow(name="Escalation scope B")
    db_session.add_all([wf_a, wf_b])
    await db_session.flush()
    run_b = WorkflowRun(workflow_id=wf_b.id, status="waiting", workflow_name=wf_b.name)
    db_session.add(run_b)
    await db_session.commit()
    await db_session.refresh(run_b)
    task = await _make_task(
        db_session, owner, age_hours=10.0, ola_closure_target_hours=4,
        workflow_run_id=run_b.id,
    )
    await svc.create_rule(
        db_session, name="Only workflow A", trigger_type="after_due",
        action="remind", workflow_id=wf_a.id,
    )
    await svc.create_rule(
        db_session, name="Disabled", trigger_type="after_due",
        action="remind", enabled=False,
    )
    summary = await svc.process_escalation_rules(db_session, datetime.now(UTC))
    assert summary["total"] == 0
    await db_session.refresh(task)
    assert "escalation_rule_runs" not in (task.custom_data or {})


@pytest.mark.asyncio
async def test_scheduler_sla_check_applies_escalation_rules(db_session, db_engine):
    owner = await _make_user(db_session)
    task = await _make_task(db_session, owner, age_hours=10.0, ola_closure_target_hours=4)
    await svc.create_rule(
        db_session, name="Scheduler reminder", trigger_type="after_due",
        action="remind",
    )
    service = SchedulerService()
    service.db_session_factory = async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )
    await service._check_sla_breaches()
    await db_session.refresh(task)
    assert task.custom_data.get("escalation_rule_runs")
    rules = await svc.list_rules(db_session, None)
    assert any(r.name == "Scheduler reminder" for r in rules)


@pytest.mark.asyncio
async def test_due_task_reminder_appears_in_bell_and_inbox(db_session, db_engine):
    """A due-task reminder creates the same unread bell/inbox notification as failed runs."""
    owner = await _make_user(db_session)
    task = await _make_task(
        db_session, owner, age_hours=3.0, ola_closure_target_hours=4,
        title="Renew expiring certificate",
    )
    await svc.create_rule(
        db_session,
        name="Remind before task due",
        trigger_type="before_due",
        offset_minutes=120,
        action="remind",
        message="Due soon: finish this task.",
    )

    service = SchedulerService()
    service.db_session_factory = async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )
    await service._check_sla_breaches()

    bell = await notif_api.unread_notification_count(
        db=db_session, current_user=owner
    )
    assert bell["unread"] == 1

    inbox = await notif_api.list_notifications(
        page=1, page_size=10, unread=True, type=None,
        db=db_session, current_user=owner,
    )
    assert inbox["total"] == 1
    item = inbox["notifications"][0]
    assert item["type"] == "task_reminder"
    assert item["is_read"] is False
    assert item["related_entity_type"] == "task"
    assert item["related_entity_id"] == task.id
    assert "Renew expiring certificate" in item["title"]
    assert "Due soon: finish this task." in item["message"]

    # The bell count drops after the inbox item is marked read.
    read = await notif_api.mark_notification_read(
        notification_id=item["id"], db=db_session, current_user=owner
    )
    assert read["is_read"] is True
    assert (await notif_api.unread_notification_count(
        db=db_session, current_user=owner
    ))["unread"] == 0
