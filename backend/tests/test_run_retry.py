"""Automatic run-level retry policy tests."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import StepInstance, Workflow, WorkflowRun, WorkflowStep
from app.models.tenancy import Tenant
from app.schemas.workflow import WorkflowRunCreate
from app.services import workflow_engine as we_module
from app.services.run_retry_service import (
    normalize_retry_policy,
    retry_delay_seconds,
    schedule_run_retry,
)
from app.services.run_worker import RunWorker
from app.services.workflow_engine import WorkflowEngine


def test_normalize_retry_policy_clamps_and_disables():
    assert normalize_retry_policy(None) is None
    assert normalize_retry_policy({"max_retries": 0}) is None
    assert normalize_retry_policy({"enabled": False, "max_retries": 3}) is None

    policy = normalize_retry_policy(
        {"max_retries": 99, "delay_seconds": -5, "backoff_multiplier": 100}
    )
    assert policy == {
        "max_retries": 10,
        "delay_seconds": 0.0,
        "backoff_multiplier": 10.0,
    }
    policy = normalize_retry_policy(
        {"max_retries": "2", "delay_seconds": "30", "backoff_multiplier": "2"}
    )
    assert policy == {
        "max_retries": 2,
        "delay_seconds": 30.0,
        "backoff_multiplier": 2.0,
    }
    assert (
        normalize_retry_policy({"max_retries": 2, "delay_seconds": 999999})[
            "delay_seconds"
        ]
        == 86400.0
    )


def test_retry_delay_seconds_uses_exponential_backoff_with_cap():
    policy = {"delay_seconds": 10.0, "backoff_multiplier": 2.0}
    assert retry_delay_seconds(policy, 1) == 10.0
    assert retry_delay_seconds(policy, 2) == 20.0
    assert retry_delay_seconds(policy, 3) == 40.0
    assert retry_delay_seconds({"delay_seconds": 0.0}, 1) == 0.0
    assert (
        retry_delay_seconds({"delay_seconds": 50000.0, "backoff_multiplier": 2.0}, 2)
        == 86400.0
    )


async def _seed_failed_run(
    session,
    *,
    policy=None,
    attempt=0,
    status="failed",
    input_data=None,
    original_input=None,
):
    tenant = Tenant(name="Retry Tenant", slug=f"retry-{uuid.uuid4().hex[:12]}")
    session.add(tenant)
    await session.flush()
    workflow = Workflow(name="Retry Workflow", tenant_id=tenant.id, config={})
    session.add(workflow)
    await session.flush()
    step = WorkflowStep(
        workflow_id=workflow.id,
        step_type="delay",
        title="Wait",
        definition={"seconds": 1},
        position=0,
        is_enabled=True,
    )
    session.add(step)
    await session.flush()
    custom = {}
    if policy is not None:
        custom["retry_policy"] = policy
    if attempt:
        custom["auto_retry_attempt"] = attempt
    if original_input is not None:
        custom["original_input_data"] = original_input
    run = WorkflowRun(
        workflow_id=workflow.id,
        status=status,
        workflow_name=workflow.name,
        input_data=input_data
        if input_data is not None
        else {"order": 1, "_engine_key": "strip-me"},
        output_data={},
        max_retries=0,
        timeout_seconds=0,
        tenant_id=tenant.id,
        custom_data=custom,
    )
    session.add(run)
    await session.flush()
    session.add(
        StepInstance(
            workflow_run_id=run.id,
            step_id=step.id,
            step_title="Wait",
            step_type="delay",
            step_definition={"seconds": 1},
            status=status,
            input_data={"order": 1},
            position=0,
            tenant_id=tenant.id,
        )
    )
    await session.commit()
    return workflow, run


@pytest.mark.asyncio
async def test_schedule_run_retry_creates_pending_run_once(db_session):
    session = db_session
    cwd = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    workflow, run = await _seed_failed_run(
        session,
        policy={"max_retries": 2, "delay_seconds": 30, "backoff_multiplier": 2},
    )

    retry = await schedule_run_retry(session, run, now=cwd)
    assert retry is not None
    assert retry.status == "pending"
    assert retry.workflow_id == workflow.id
    assert retry.triggered_by == "auto_retry:1"
    assert retry.input_data == {"order": 1}
    assert retry.custom_data["auto_retry_attempt"] == 1
    assert retry.custom_data["retry_of_run_id"] == run.id
    assert retry.custom_data["original_run_id"] == run.id
    assert retry.custom_data["retry_policy"]["max_retries"] == 2
    assert retry.available_at.replace(tzinfo=UTC) == cwd + timedelta(seconds=30)

    steps = (
        await session.execute(
            StepInstance.__table__.select().where(
                StepInstance.workflow_run_id == retry.id
            )
        )
    ).all()
    assert len(steps) == 1
    assert steps[0].status == "pending"

    await session.refresh(run)
    assert run.custom_data["retry_scheduled_run_id"] == retry.id
    assert await schedule_run_retry(session, run, now=cwd) is None


@pytest.mark.asyncio
async def test_retry_uses_original_input_not_step_outputs_from_failed_attempt(
    db_session,
):
    session = db_session
    original = {"order": 1, "note": "original"}
    workflow, run = await _seed_failed_run(
        session,
        policy={"max_retries": 2, "delay_seconds": 0},
        # A failed step already merged its output into run.input_data.
        input_data={
            "order": 1,
            "note": "original",
            "step_a_output": "do-not-copy",
            "_workflow_run_id": 5,
        },
        original_input=original,
    )

    retry = await schedule_run_retry(session, run)
    assert retry is not None
    assert retry.input_data == original
    assert "step_a_output" not in retry.input_data
    assert retry.custom_data["original_input_data"] == original
    retry_steps = (
        await session.execute(
            StepInstance.__table__.select().where(
                StepInstance.workflow_run_id == retry.id
            )
        )
    ).all()
    assert retry_steps[0].input_data == original

    # First retry fails and also merges a step output; the next retry must use
    # the first run's original input, not the retry attempt's mixed input.
    retry.status = "failed"
    retry.input_data = {
        "order": 1,
        "note": "original",
        "step_b_output": "do-not-copy-either",
    }
    await session.commit()
    second_retry = await schedule_run_retry(session, retry)
    assert second_retry is not None
    assert second_retry.input_data == original
    assert second_retry.custom_data["auto_retry_attempt"] == 2
    assert second_retry.custom_data["original_run_id"] == run.id
    assert second_retry.workflow_id == workflow.id


@pytest.mark.asyncio
async def test_schedule_run_retry_stops_when_budget_used_or_disabled(db_session):
    session = db_session
    _, run = await _seed_failed_run(
        session,
        policy={"max_retries": 2, "delay_seconds": 5},
        attempt=2,
    )
    assert await schedule_run_retry(session, run) is None

    _, no_policy_run = await _seed_failed_run(session, status="failed")
    assert await schedule_run_retry(session, no_policy_run) is None

    _, completed_run = await _seed_failed_run(
        session, policy={"max_retries": 2}, status="completed"
    )
    assert await schedule_run_retry(session, completed_run) is None


@pytest.mark.asyncio
async def test_worker_waits_for_retry_available_at(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        tenant = Tenant(name="Worker Tenant", slug=f"worker-{uuid.uuid4().hex[:12]}")
        session.add(tenant)
        await session.flush()
        workflow = Workflow(name="Worker Workflow", tenant_id=tenant.id, config={})
        session.add(workflow)
        await session.flush()
        future = WorkflowRun(
            workflow_id=workflow.id,
            status="pending",
            workflow_name=workflow.name,
            tenant_id=tenant.id,
            available_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        session.add(future)
        await session.commit()
        run_id = future.id

    worker = RunWorker(session_factory=factory, worker_id="test-worker")
    assert await worker.claim_next_run() is None

    async with factory() as session:
        run = await session.get(WorkflowRun, run_id)
        run.available_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    assert await worker.claim_next_run() == run_id


@pytest.mark.asyncio
async def test_trigger_workflow_snapshots_retry_policy(db_session, monkeypatch):
    session = db_session
    tenant = Tenant(name="Trigger Tenant", slug=f"trigger-{uuid.uuid4().hex[:12]}")
    session.add(tenant)
    await session.flush()
    workflow = Workflow(
        name="Trigger Workflow",
        tenant_id=tenant.id,
        config={"retry_policy": {"max_retries": 3, "delay_seconds": 60}},
    )
    session.add(workflow)
    await session.flush()
    session.add(
        WorkflowStep(
            workflow_id=workflow.id,
            step_type="delay",
            title="Wait",
            definition={"seconds": 1},
            position=0,
            is_enabled=True,
        )
    )
    await session.commit()

    engine = WorkflowEngine()
    monkeypatch.setattr(engine, "_spawn_run", lambda run_id: None)
    run = await engine.trigger_workflow(
        session,
        workflow.id,
        WorkflowRunCreate(input_data={"a": 1}, triggered_by="manual"),
    )
    assert run.custom_data["retry_policy"] == {
        "max_retries": 3,
        "delay_seconds": 60.0,
        "backoff_multiplier": 1.0,
    }
    assert run.custom_data["original_input_data"] == {"a": 1}

    override = await engine.trigger_workflow(
        session,
        workflow.id,
        WorkflowRunCreate(
            input_data={"a": 2},
            triggered_by="manual",
            retry_policy={"max_retries": 1, "delay_seconds": 0},
        ),
    )
    assert override.custom_data["retry_policy"]["max_retries"] == 1


@pytest.mark.asyncio
async def test_engine_helper_schedules_retry_for_failed_run(db_session):
    session = db_session
    _, run = await _seed_failed_run(
        session, policy={"max_retries": 1, "delay_seconds": 0}
    )
    engine = WorkflowEngine()
    await engine._maybe_schedule_run_retry(session, run)

    await session.refresh(run)
    retry_id = run.custom_data.get("retry_scheduled_run_id")
    assert retry_id is not None
    retry = await session.get(WorkflowRun, retry_id)
    assert retry is not None
    assert retry.status == "pending"
    assert retry.triggered_by == "auto_retry:1"

    # Calling the helper again is idempotent and never raises for None.
    await engine._maybe_schedule_run_retry(session, run)
    await engine._maybe_schedule_run_retry(session, None)
