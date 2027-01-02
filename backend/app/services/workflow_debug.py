"""Step-by-step workflow debug mode.

A debug session simulates one workflow step at a time, starting from a
selected step with pinned input. It uses the same simulated step outputs as the
dry run, so it never sends email, calls APIs, writes database rows or creates
tasks. Each call returns the context and step report so a designer can inspect
the data after every step. Breakpoints can pause a ``continue`` call before or
after chosen steps. Session state is stored in the database so any API worker
can serve the next step.
"""
import logging
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.schemas import Workflow, WorkflowStep
from app.models.workflow_testing import WorkflowDebugSession
from app.services.workflow_dry_run import (
    HUMAN_PAUSE_TYPES,
    _all_step_targets,
    _simulated_output,
)
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)

ACTIVE_STATUS = "paused"
SIDE_EFFECT_NOTE = "Debug mode only: steps are simulated; no side effects are executed."


async def _load_workflow(db: AsyncSession, workflow_id: int) -> Workflow:
    wf = (
        await db.execute(
            select(Workflow)
            .options(selectinload(Workflow.steps))
            .where(Workflow.id == workflow_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise ValueError(f"Workflow {workflow_id} not found")
    return wf


def _build_order(
    wf: Workflow,
    steps: list[WorkflowStep],
    start_step_id: int | None,
    input_data: dict[str, Any],
    engine: WorkflowEngine,
) -> list[int]:
    """Return the step id order from the selected start step."""
    step_by_id = {s.id: s for s in steps}
    if start_step_id is not None and start_step_id not in step_by_id:
        raise ValueError(f"Start step {start_step_id} is not part of this workflow")
    config = wf.config or {}
    has_explicit_start = bool(config.get("start_step_ids"))
    has_connections = any(_all_step_targets(s) for s in steps)
    if not (has_explicit_start or has_connections):
        order = [s.id for s in steps]
        if start_step_id is not None:
            order = order[order.index(start_step_id):]
        return order

    incoming = set()
    for s in steps:
        incoming.update(_all_step_targets(s))
    if start_step_id is not None:
        start_ids = [start_step_id]
    else:
        start_ids = [i for i in (config.get("start_step_ids") or []) if i in step_by_id]
        if not start_ids:
            start_ids = [s.id for s in steps if s.id not in incoming]
        if not start_ids:
            start_ids = [steps[0].id]
    order: list[int] = []
    visited: set[int] = set()
    queue = list(start_ids)
    context = dict(input_data or {})
    while queue:
        sid = queue.pop(0)
        if sid in visited or sid not in step_by_id:
            continue
        visited.add(sid)
        order.append(sid)
        step = step_by_id[sid]
        if step.step_type == "condition":
            try:
                targets = engine._get_targets(step, context)
            except Exception:  # noqa: BLE001 - bad condition route yields no targets in debug plan
                targets = []
        else:
            targets = _all_step_targets(step)
        for target in targets:
            if target not in visited and target not in queue and target in step_by_id:
                queue.append(target)
    return order


def _next_step_title(steps: list[WorkflowStep], step_id: int | None) -> str | None:
    if step_id is None:
        return None
    for step in steps:
        if step.id == step_id:
            return step.title or step.step_type
    return None


def _pause_steps(steps: list[WorkflowStep] | None, order: list[int] | None = None) -> list[dict[str, Any]]:
    """Return enabled human_task/approval steps in walk order (or step order)."""
    if not steps:
        return []
    by_id = {s.id: s for s in steps}
    if order:
        selected = [by_id[sid] for sid in order if sid in by_id]
    else:
        selected = sorted(steps, key=lambda s: (s.position or 0, s.id))
    return [
        {"step_id": s.id, "title": s.title or s.step_type, "step_type": s.step_type}
        for s in selected
        if s.is_enabled and s.step_type in HUMAN_PAUSE_TYPES
    ]


def session_response(session: WorkflowDebugSession, steps: list[WorkflowStep] | None = None) -> dict[str, Any]:
    state = session.state or {}
    next_id = state.get("next_step_id")
    return {
        "id": session.id,
        "workflow_id": session.workflow_id,
        "status": session.status,
        "start_step_id": session.start_step_id,
        "input_data": session.input_data or {},
        "context": state.get("context", {}),
        "steps": state.get("steps", []),
        "last_step": state.get("last_step"),
        "next_step_id": next_id,
        "next_step_title": (
            _next_step_title(steps, next_id) if steps is not None else state.get("next_step_title")
        ),
        "breakpoints_before": state.get("breakpoints_before", []),
        "breakpoints_after": state.get("breakpoints_after", []),
        "completed_steps": len(state.get("steps", [])),
        "total_steps": len(state.get("order", [])),
        "errors": state.get("errors", []),
        "warnings": state.get("warnings", []),
        "pause_steps": _pause_steps(steps, state.get("order")),
    }


async def start_debug_session(
    db: AsyncSession,
    workflow_id: int,
    input_data: dict[str, Any] | None = None,
    *,
    start_step_id: int | None = None,
    breakpoints_before: list[int] | None = None,
    breakpoints_after: list[int] | None = None,
    user_id: int | None = None,
) -> WorkflowDebugSession:
    wf = await _load_workflow(db, workflow_id)
    steps = sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id))
    if not steps:
        raise ValueError("Workflow has no steps")
    engine = WorkflowEngine()
    pinned = dict(input_data or {})
    order = _build_order(wf, steps, start_step_id, pinned, engine)
    next_id = order[0] if order else None
    state = {
        "order": order,
        "index": 0,
        "context": pinned,
        "steps": [],
        "last_step": None,
        "next_step_id": next_id,
        "next_step_title": _next_step_title(steps, next_id),
        "breakpoints_before": sorted({int(x) for x in (breakpoints_before or [])}),
        "breakpoints_after": sorted({int(x) for x in (breakpoints_after or [])}),
        "errors": [],
        "warnings": [SIDE_EFFECT_NOTE],
    }
    session = WorkflowDebugSession(
        workflow_id=wf.id,
        tenant_id=wf.tenant_id,
        user_id=user_id,
        status=ACTIVE_STATUS if next_id is not None else "completed",
        start_step_id=start_step_id,
        input_data=pinned,
        state=state,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


async def _get_session(db: AsyncSession, workflow_id: int, session_id: int) -> WorkflowDebugSession:
    session = (
        await db.execute(
            select(WorkflowDebugSession).where(
                WorkflowDebugSession.id == session_id,
                WorkflowDebugSession.workflow_id == workflow_id,
            )
        )
    ).scalar_one_or_none()
    if session is None:
        raise ValueError("Debug session not found")
    return session


async def get_debug_session(db: AsyncSession, workflow_id: int, session_id: int) -> WorkflowDebugSession:
    return await _get_session(db, workflow_id, session_id)


async def _execute_next_step(
    state: dict[str, Any],
    steps: list[WorkflowStep],
    engine: WorkflowEngine,
) -> None:
    step_by_id = {s.id: s for s in steps}
    order = state.get("order") or []
    index = int(state.get("index", 0))
    if index >= len(order):
        state["next_step_id"] = None
        state["next_step_title"] = None
        return
    sid = order[index]
    step = step_by_id.get(sid)
    if step is None:
        state["index"] = index + 1
        state["next_step_id"] = order[index + 1] if index + 1 < len(order) else None
        state["next_step_title"] = _next_step_title(steps, state["next_step_id"])
        return
    context = state.setdefault("context", {})
    report: dict[str, Any] = {
        "step_id": sid,
        "title": step.title or step.step_type,
        "step_type": step.step_type,
        "position": step.position,
        "status": "simulated",
        "route_taken": [],
        "simulated_output": {},
        "pauses_for_human": False,
        "warnings": [],
        "errors": [],
        "context_snapshot": {},
    }
    if not step.is_enabled:
        report["status"] = "skipped"
        report["simulated_output"] = {"skipped_reason": "step_disabled"}
    else:
        report["pauses_for_human"] = step.step_type in HUMAN_PAUSE_TYPES
        try:
            out = _simulated_output(step, context)
        except Exception as exc:  # noqa: BLE001 - report step error and keep debugging
            out = {}
            report["errors"].append(str(exc))
            state.setdefault("errors", []).append(f"Step {sid}: {exc}")
        report["simulated_output"] = out
        context.update(out or {})
    try:
        d = step.definition or {}
        if step.step_type == "condition" and step.is_enabled:
            route = engine._get_targets(step, context)
        elif not step.is_enabled:
            route = []
        else:
            route = list(d.get("next_step_ids") or [])
            if not route and d.get("next_step_id") is not None:
                route = [d["next_step_id"]]
        report["route_taken"] = [int(t) for t in route if int(t) in step_by_id]
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(str(exc))
        state.setdefault("errors", []).append(f"Step {sid}: {exc}")
    report["context_snapshot"] = deepcopy(context)
    state.setdefault("steps", []).append(report)
    state["last_step"] = report
    state["index"] = index + 1
    next_id = order[index + 1] if index + 1 < len(order) else None
    state["next_step_id"] = next_id
    state["next_step_title"] = _next_step_title(steps, next_id)


async def _commit_state(
    db: AsyncSession,
    session: WorkflowDebugSession,
    state: dict[str, Any],
) -> WorkflowDebugSession:
    session.state = deepcopy(state)
    session.status = ACTIVE_STATUS if state.get("next_step_id") is not None else "completed"
    session.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(session)
    return session


async def step_debug_session(
    db: AsyncSession,
    workflow_id: int,
    session_id: int,
    context_patch: dict[str, Any] | None = None,
) -> WorkflowDebugSession:
    session = await _get_session(db, workflow_id, session_id)
    if session.status != ACTIVE_STATUS:
        raise ValueError(f"Debug session is not active (status: {session.status})")
    wf = await _load_workflow(db, workflow_id)
    steps = sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id))
    state = deepcopy(session.state or {})
    if context_patch:
        context = dict(state.get("context") or {})
        context.update(context_patch)
        state["context"] = context
    await _execute_next_step(state, steps, WorkflowEngine())
    return await _commit_state(db, session, state)


async def continue_debug_session(
    db: AsyncSession,
    workflow_id: int,
    session_id: int,
    max_steps: int = 1000,
) -> WorkflowDebugSession:
    session = await _get_session(db, workflow_id, session_id)
    if session.status != ACTIVE_STATUS:
        raise ValueError(f"Debug session is not active (status: {session.status})")
    wf = await _load_workflow(db, workflow_id)
    steps = sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id))
    state = deepcopy(session.state or {})
    engine = WorkflowEngine()
    before = set(state.get("breakpoints_before") or [])
    after = set(state.get("breakpoints_after") or [])
    executed = 0
    while state.get("next_step_id") is not None and executed < max_steps:
        if executed > 0 and state["next_step_id"] in before:
            break
        await _execute_next_step(state, steps, engine)
        executed += 1
        last = state.get("last_step") or {}
        if last.get("step_id") in after:
            break
        if state.get("next_step_id") is not None and state["next_step_id"] in before:
            break
    return await _commit_state(db, session, state)


async def stop_debug_session(
    db: AsyncSession,
    workflow_id: int,
    session_id: int,
) -> WorkflowDebugSession:
    session = await _get_session(db, workflow_id, session_id)
    if session.status == "completed":
        return session
    session.status = "stopped"
    session.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(session)
    return session
