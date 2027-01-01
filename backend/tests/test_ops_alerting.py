"""Operational alerting tests: dead-letter webhooks and failed scheduled jobs."""

import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User
from app.models.schemas import Notification, Schedule, Workflow
from app.models.tenancy import Tenant
from app.services import ops_alert_service, scheduler, webhook_log_service


async def _seed_admin(session, *, tenant_id=None, role="admin", username=None):
    slug = f"alert-{uuid.uuid4().hex[:12]}"
    if tenant_id is None:
        tenant = Tenant(name="Alert Tenant", slug=slug)
        session.add(tenant)
        await session.flush()
        tenant_id = tenant.id
    admin = User(
        username=username or f"alert-admin-{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@test.local",
        password_hash="x",
        role=role,
        tenant_id=tenant_id,
        is_active=True,
    )
    session.add(admin)
    await session.commit()
    return tenant_id, admin


@pytest.mark.asyncio
async def test_final_failed_outgoing_webhook_alerts_once_per_idempotency_key(
    db_engine, monkeypatch
):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(webhook_log_service, "async_session_factory", factory)
    monkeypatch.setattr(ops_alert_service, "async_session_factory", factory)
    notify_mock = AsyncMock(return_value={"email": []})
    monkeypatch.setattr(ops_alert_service, "notify_admins", notify_mock)

    async with factory() as session:
        tenant_id, admin = await _seed_admin(session)
        _, _other_admin = await _seed_admin(session)

    # A retryable interim attempt must not alert.
    await webhook_log_service.log_webhook_event(
        direction="outgoing",
        event_type="notification_webhook",
        endpoint="https://example.test/hook",
        success=False,
        status="retry",
        will_retry=True,
        idempotency_key="idem-final-1",
        attempt=1,
        max_attempts=2,
        detail="HTTP 503",
        tenant_id=tenant_id,
    )
    assert notify_mock.await_count == 0

    # The final failed attempt dead-letters and alerts tenant admins.
    await webhook_log_service.log_webhook_event(
        direction="outgoing",
        event_type="notification_webhook",
        endpoint="https://example.test/hook",
        success=False,
        status="failed",
        will_retry=False,
        idempotency_key="idem-final-1",
        attempt=2,
        max_attempts=2,
        status_code=503,
        detail="HTTP 503: down",
        tenant_id=tenant_id,
    )
    assert notify_mock.await_count == 1
    args, kwargs = notify_mock.await_args
    assert args[0] == "webhook_dead_letter"
    assert "dead-letter" in args[1].lower()
    assert kwargs["context"]["_skip_dead_letter_alert"] is True
    assert kwargs["context"]["event_type"] == "notification_webhook"

    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(Notification).where(
                        Notification.type == "webhook_dead_letter"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].user_id == admin.id
        assert rows[0].tenant_id == tenant_id
        assert rows[0].related_entity_type == "webhook_log"

    # A second final failure for the same idempotency key does not alert again.
    await webhook_log_service.log_webhook_event(
        direction="outgoing",
        event_type="notification_webhook",
        endpoint="https://example.test/hook",
        success=False,
        status="failed",
        will_retry=False,
        idempotency_key="idem-final-1",
        attempt=3,
        max_attempts=3,
        status_code=503,
        detail="HTTP 503: still down",
        tenant_id=tenant_id,
    )
    assert notify_mock.await_count == 1
    async with factory() as session:
        count = len(
            (
                await session.execute(
                    select(Notification).where(
                        Notification.type == "webhook_dead_letter"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert count == 1


@pytest.mark.asyncio
async def test_dead_letter_alert_loop_guard_and_slack_skip(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(webhook_log_service, "async_session_factory", factory)
    monkeypatch.setattr(ops_alert_service, "async_session_factory", factory)
    notify_mock = AsyncMock(return_value={})
    monkeypatch.setattr(ops_alert_service, "notify_admins", notify_mock)

    async with factory() as session:
        tenant_id, _ = await _seed_admin(session)

    # Alert deliveries carry alert_on_dead_letter=False (loop guard).
    await webhook_log_service.log_webhook_event(
        direction="outgoing",
        event_type="notification_webhook",
        endpoint="https://example.test/alert-hook",
        success=False,
        will_retry=False,
        idempotency_key="idem-alert-delivery",
        detail="HTTP 500",
        tenant_id=tenant_id,
        alert_on_dead_letter=False,
    )
    # Slack/Teams delivery logs are skipped to avoid recursive chat alerts.
    await webhook_log_service.log_webhook_event(
        direction="outgoing",
        event_type=webhook_log_service.EVENT_NOTIFICATION_SLACK,
        endpoint="https://hooks.slack.test/services/x",
        success=False,
        will_retry=False,
        idempotency_key="idem-slack",
        detail="HTTP 500",
        tenant_id=tenant_id,
    )
    assert notify_mock.await_count == 0


@pytest.mark.asyncio
async def test_schedule_failed_alert_creates_in_app_and_external_alert(
    db_session, monkeypatch
):
    session = db_session
    notify_mock = AsyncMock(return_value={"email": []})
    monkeypatch.setattr(ops_alert_service, "notify_admins", notify_mock)
    tenant_id, admin = await _seed_admin(session)

    result = await ops_alert_service.alert_schedule_failed(
        session,
        schedule_id=42,
        message="Workflow 7 was not found or is inactive",
        workflow_id=7,
        tenant_id=tenant_id,
    )
    assert result["in_app"] == 1
    assert notify_mock.await_count == 1
    args, kwargs = notify_mock.await_args
    assert args[0] == "schedule_failed"
    assert "Scheduled job failed" in args[1]
    assert kwargs["context"]["schedule_id"] == 42
    assert kwargs["context"]["workflow_id"] == 7
    assert kwargs["context"]["_skip_dead_letter_alert"] is True

    row = (
        await session.execute(
            select(Notification).where(
                Notification.type == "schedule_failed", Notification.user_id == admin.id
            )
        )
    ).scalar_one()
    assert row.related_entity_type == "schedule"
    assert row.related_entity_id == 42
    assert row.tenant_id == tenant_id


@pytest.mark.asyncio
async def test_scheduled_workflow_job_alerts_on_missing_schedule_and_trigger_error(
    db_engine, monkeypatch
):
    from app.core import database

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_factory", factory)
    alert_mock = AsyncMock()
    monkeypatch.setattr(ops_alert_service, "alert_schedule_failed", alert_mock)

    await scheduler._run_scheduled_workflow(9999)
    assert alert_mock.await_count == 1
    kwargs = alert_mock.await_args.kwargs
    assert kwargs["schedule_id"] == 9999
    assert "not found" in kwargs["message"]

    async with factory() as session:
        tenant_id, _ = await _seed_admin(session)
        workflow = Workflow(name="Alert WF", tenant_id=tenant_id, is_active=True)
        session.add(workflow)
        await session.flush()
        schedule = Schedule(
            tenant_id=tenant_id,
            workflow_id=workflow.id,
            cron_expression="0 * * * *",
            is_enabled=True,
        )
        session.add(schedule)
        await session.commit()
        schedule_id = schedule.id
        workflow_id = workflow.id

    async def boom(*args, **kwargs):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(scheduler.WorkflowEngine, "trigger_workflow", boom)
    alert_mock.reset_mock()
    await scheduler._run_scheduled_workflow(schedule_id)
    assert alert_mock.await_count == 1
    kwargs = alert_mock.await_args.kwargs
    assert kwargs["schedule_id"] == schedule_id
    assert kwargs["workflow_id"] == workflow_id
    assert kwargs["tenant_id"] == tenant_id
    assert "engine exploded" in kwargs["message"]
