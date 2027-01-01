"""Automatic run-level retry policy.

A workflow can enable automatic retries through ``workflow.config["retry_policy"]``
(or a per-run ``retry_policy`` override on run creation). When a run reaches the
terminal ``failed`` or ``timeout`` state, the engine schedules one new pending
run with the same input. The retry run waits in the queue until ``available_at``
so the worker does not pick it up before the delay ends.

Policy fields:
- ``max_retries``: number of automatic retries after the first failed run
  (0 disables it, capped at 10);
- ``delay_seconds``: base delay before the first retry (0..86400);
- ``backoff_multiplier``: multiplier applied per retry (1.0..10.0, default 1.0);
- ``enabled``: set to false to disable a stored policy.

Retry metadata lives in ``run.custom_data``:
``retry_policy``, ``auto_retry_attempt`` (retries already scheduled),
``retry_of_run_id``, ``original_run_id`` and ``retry_scheduled_run_id``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schemas import StepInstance, Workflow, WorkflowRun

MAX_RUN_RETRIES = 10
MAX_RETRY_DELAY_SECONDS = 86400.0
MAX_BACKOFF_MULTIPLIER = 10.0


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_retry_policy(raw: Any) -> Optional[Dict[str, Any]]:
    """Validate and normalize a retry policy; return None when disabled."""
    if not isinstance(raw, dict):
        return None
    if raw.get("enabled") is False:
        return None

    max_retries = _to_int(raw.get("max_retries", raw.get("max_run_retries", 0)), 0)
    if max_retries <= 0:
        return None
    max_retries = min(max_retries, MAX_RUN_RETRIES)

    delay = _to_float(raw.get("delay_seconds", 0), 0.0)
    delay = max(0.0, min(delay, MAX_RETRY_DELAY_SECONDS))

    multiplier = _to_float(raw.get("backoff_multiplier", 1.0), 1.0)
    multiplier = max(1.0, min(multiplier, MAX_BACKOFF_MULTIPLIER))

    return {
        "max_retries": max_retries,
        "delay_seconds": delay,
        "backoff_multiplier": multiplier,
    }


def retry_delay_seconds(policy: Dict[str, Any], retry_number: int) -> float:
    """Delay before retry ``retry_number`` (1-based), with exponential backoff."""
    base = _to_float(policy.get("delay_seconds", 0), 0.0)
    multiplier = max(1.0, _to_float(policy.get("backoff_multiplier", 1.0), 1.0))
    exponent = max(0, retry_number - 1)
    delay = base * (multiplier**exponent)
    return max(0.0, min(delay, MAX_RETRY_DELAY_SECONDS))


async def schedule_run_retry(
    db: AsyncSession,
    run: WorkflowRun,
    *,
    now: Optional[datetime] = None,
) -> Optional[WorkflowRun]:
    """Create the next automatic retry run for a failed/timed-out run.

    Returns the new pending run, or None when no retry is configured, the retry
    budget is used up, a retry was already scheduled, or the workflow is gone
    or inactive. Commits the new run and the updated source run metadata.
    """
    if getattr(run, "status", None) not in ("failed", "timeout"):
        return None
    if run.workflow_id is None:
        return None

    custom = dict(run.custom_data or {})
    policy = normalize_retry_policy(custom.get("retry_policy"))
    if not policy:
        return None
    if custom.get("retry_scheduled_run_id"):
        return None

    attempt = _to_int(custom.get("auto_retry_attempt", 0), 0)
    if attempt >= policy["max_retries"]:
        return None

    workflow = await db.get(Workflow, run.workflow_id)
    if workflow is None or not workflow.is_active:
        return None

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    next_attempt = attempt + 1
    delay = retry_delay_seconds(policy, next_attempt)
    available_at = now + timedelta(seconds=delay)

    stored_original = custom.get("original_input_data")
    if isinstance(stored_original, dict):
        # Always reuse the first run's original input, not run.input_data which
        # accumulates outputs from steps that already ran in the failed attempt.
        clean_input = dict(stored_original)
    else:
        clean_input = {
            key: value
            for key, value in (run.input_data or {}).items()
            if not str(key).startswith("_")
        }

    retry_custom: Dict[str, Any] = {
        "retry_policy": policy,
        "auto_retry_attempt": next_attempt,
        "retry_of_run_id": custom.get("retry_of_run_id") or run.id,
        "original_run_id": custom.get("original_run_id") or run.id,
        "original_input_data": dict(clean_input),
    }
    if custom.get("triggered_by_user_id") is not None:
        retry_custom["triggered_by_user_id"] = custom["triggered_by_user_id"]

    retry_run = WorkflowRun(
        workflow_id=run.workflow_id,
        status="pending",
        triggered_by=f"auto_retry:{next_attempt}",
        workflow_name=run.workflow_name or workflow.name or "",
        input_data=clean_input,
        timeout_seconds=run.timeout_seconds or 0,
        max_retries=run.max_retries or 0,
        failure_hooks=list(run.failure_hooks or []),
        priority=run.priority,
        service_id=run.service_id,
        sla_response_target_hours=run.sla_response_target_hours,
        sla_resolution_target_hours=run.sla_resolution_target_hours,
        tenant_id=run.tenant_id if run.tenant_id is not None else workflow.tenant_id,
        custom_data=retry_custom,
        available_at=available_at,
    )
    db.add(retry_run)
    await db.flush()

    steps = (
        (
            await db.execute(
                select(StepInstance)
                .where(StepInstance.workflow_run_id == run.id)
                .order_by(StepInstance.position)
            )
        )
        .scalars()
        .all()
    )
    steps_by_step_id = {
        step.step_id: step for step in steps if step.step_id is not None
    }

    from app.models.schemas import WorkflowStep

    workflow_steps = (
        (
            await db.execute(
                select(WorkflowStep)
                .where(WorkflowStep.workflow_id == workflow.id)
                .order_by(WorkflowStep.position)
            )
        )
        .scalars()
        .all()
    )
    for step in workflow_steps:
        source = steps_by_step_id.get(step.id)
        db.add(
            StepInstance(
                workflow_run_id=retry_run.id,
                step_id=step.id,
                step_title=step.title or step.step_type or "",
                step_type=step.step_type,
                step_description=step.description or "",
                step_definition=dict(step.definition or {}),
                status="pending",
                input_data=dict(clean_input),
                position=step.position,
                max_retries=(source.max_retries if source is not None else 0)
                or step.max_retries
                or run.max_retries
                or 0,
                tenant_id=retry_run.tenant_id,
            )
        )

    custom["retry_scheduled_run_id"] = retry_run.id
    run.custom_data = custom
    await db.commit()
    await db.refresh(retry_run)
    return retry_run
