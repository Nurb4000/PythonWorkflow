"""T3.6 / N15 — workflow dry-run simulation.

Validates a workflow definition and walks its steps without creating a run,
touching the database, sending email/webhooks, calling external APIs, or
creating tasks. Each step gets a mocked output; condition steps are evaluated
against the sample input; structural problems are reported as errors and
non-fatal issues as warnings.
"""
import ast
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.schemas import Workflow, WorkflowStep
from app.services.interpolation import (
    ReferenceContext,
    context_has_templates,
    interpolate,
)
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)

# Step types that produce an externally visible effect. The dry run never calls
# these executors; it returns a mocked output instead.
SIDE_EFFECT_TYPES = {
    "email", "webhook", "api_call", "cmdb_update", "database_query", "ai_condition",
    "report", "custom_code", "form", "readonly_form", "human_task", "approval",
    "sub_workflow", "programmable_delay", "delay", "loop", "try_catch",
}

# Step types where the real engine creates a task and sets the run to waiting.
# The dry run never creates tasks; it reports these steps so a designer can see
# where the workflow would pause for a person.
HUMAN_PAUSE_TYPES = {"human_task", "approval"}


def _simulated_output(step: WorkflowStep, input_data: Dict[str, Any]) -> Dict[str, Any]:
    d = step.definition or {}
    t = step.step_type
    if t in ("human_task", "approval"):
        return {"simulated": True, "status": "pending_human_action"}
    if t == "email":
        return {"simulated": True, "email_sent": False, "to": d.get("to"), "subject": d.get("subject")}
    if t == "webhook":
        return {"simulated": True, "webhook_sent": False, "url": d.get("url")}
    if t == "api_call":
        return {"simulated": True, "called": False, "method": d.get("method", "GET"), "url": d.get("url")}
    if t == "cmdb_update":
        return {"simulated": True, "updated": False}
    if t in ("form", "readonly_form"):
        return {"simulated": True, "form_id": d.get("form_id")}
    if t == "sub_workflow":
        return {"simulated": True, "sub_workflow_id": d.get("workflow_id")}
    if t in ("delay", "programmable_delay"):
        return {"simulated": True, "delayed": True, "seconds": d.get("seconds", 0)}
    if t == "calculation":
        return {"simulated": True}
    if t == "transform":
        return {"simulated": True}
    if t == "join":
        return {"simulated": True}
    if t == "custom_code":
        return {"simulated": True, "code_executed": False}
    return {"simulated": True}


def _all_step_targets(step: WorkflowStep) -> List[int]:
    """Return every static successor id a step declares.

    Low finding: dry-run validation/walking only looked at next_step_id(s) and
    condition routes, so dangling or cyclic on_true/on_false/default and
    on_failure_target_step_id edges were ignored.
    """
    d = step.definition or {}
    ids: List[int] = []
    for t in d.get("next_step_ids") or []:
        if t is not None:
            ids.append(t)
    if d.get("next_step_id") is not None:
        ids.append(d["next_step_id"])
    if step.step_type in ("condition", "ai_condition"):
        for r in d.get("routes") or []:
            if isinstance(r, dict) and r.get("target_step_id") is not None:
                ids.append(r["target_step_id"])
        for key in ("on_true", "on_false", "default_target_step_id"):
            if d.get(key) is not None:
                ids.append(d[key])
    if d.get("on_failure_target_step_id") is not None:
        ids.append(d["on_failure_target_step_id"])
    # Preserve order, drop duplicates.
    seen = set()
    out = []
    for t in ids:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


async def dry_run_workflow(
    db: AsyncSession,
    workflow_id: int,
    input_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Simulate *workflow_id* with *input_data* and return a report dict."""
    wf = (await db.execute(
        select(Workflow)
        .options(selectinload(Workflow.steps))
        .where(Workflow.id == workflow_id)
    )).scalar_one_or_none()
    if not wf:
        raise ValueError(f"Workflow {workflow_id} not found")

    engine = WorkflowEngine()
    # human_task and approval are handled by the engine before executor lookup
    # (they create a task and set the run to waiting), so they have no executor
    # entry but are valid step types.
    known_types = set(engine.step_executors.keys()) | HUMAN_PAUSE_TYPES
    context: Dict[str, Any] = dict(input_data or {})
    errors: List[str] = []
    warnings: List[str] = []
    step_reports: List[Dict[str, Any]] = []
    pause_steps: List[Dict[str, Any]] = []

    steps = sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id))
    if not steps:
        return {
            "valid": False, "dry_run": True, "workflow_id": wf.id,
            "workflow_name": wf.name, "errors": ["Workflow has no steps"],
            "warnings": [], "steps": [], "pause_steps": [], "final_context": context,
        }
    step_by_id = {s.id: s for s in steps}

    # --- Static validation -------------------------------------------------
    def _check_nested_step(step_type, definition, label: str, depth: int = 0) -> None:
        """Validate one (possibly nested) step definition recursively."""
        if depth > 10:
            errors.append(f"{label}: nested steps are nested too deeply")
            return
        if step_type not in known_types:
            errors.append(f"{label}: unknown step type '{step_type}'")
            return
        defined = definition if isinstance(definition, dict) else {}
        if step_type == "custom_code":
            code = defined.get("code")
            if not isinstance(code, str) or not code.strip():
                errors.append(f"{label}: custom_code has no code")
            else:
                try:
                    ast.parse(code)
                except SyntaxError as e:
                    errors.append(
                        f"{label}: Python syntax error: {e.msg} (line {e.lineno})"
                    )
        elif step_type == "loop":
            inner = defined.get("inner_step")
            if not isinstance(inner, dict) or not inner.get("step_type"):
                errors.append(f"{label}: loop has no inner_step with a step_type")
            else:
                _check_nested_step(
                    inner.get("step_type"),
                    inner.get("definition") or {},
                    f"{label} inner_step",
                    depth + 1,
                )
        elif step_type == "try_catch":
            try_steps = defined.get("try_steps")
            catch_steps = defined.get("catch_steps")
            if not isinstance(try_steps, list) or not try_steps:
                errors.append(f"{label}: try_catch requires a non-empty 'try_steps' list")
            if catch_steps is not None and not isinstance(catch_steps, list):
                errors.append(f"{label}: try_catch 'catch_steps' must be a list")
            for key, subs in (("try_steps", try_steps), ("catch_steps", catch_steps)):
                if not isinstance(subs, list):
                    continue
                for i, item in enumerate(subs):
                    if not isinstance(item, dict) or not item.get("step_type"):
                        errors.append(f"{label} {key}[{i}]: nested step has no step_type")
                    else:
                        _check_nested_step(
                            item.get("step_type"),
                            item.get("definition") or {},
                            f"{label} {key}[{i}]",
                            depth + 1,
                        )
        elif step_type == "sub_workflow":
            wid = defined.get("workflow_id", defined.get("sub_workflow_id"))
            try:
                int(wid)
            except (TypeError, ValueError):
                errors.append(f"{label}: sub_workflow requires a numeric workflow_id")

    for s in steps:
        label = f"Step {s.id} ({s.title or s.step_type})"
        _check_nested_step(s.step_type, s.definition or {}, label)
        # Validate explicit next/route/failure targets exist.
        for tid in _all_step_targets(s):
            if tid not in step_by_id:
                errors.append(f"{label}: target step {tid} does not exist")

    # --- Cycle detection ---------------------------------------------------
    static_adj = {
        sid: [t for t in _all_step_targets(step_by_id[sid]) if t in step_by_id]
        for sid in step_by_id
    }
    color: Dict[int, int] = {}
    reported_cycles = set()

    def _dfs_cycles(node: int, path: List[int]) -> None:
        color[node] = 1  # visiting
        path.append(node)
        for nxt in static_adj.get(node, []):
            state = color.get(nxt, 0)
            if state == 1:
                cyc = path[path.index(nxt):] + [nxt]
                canon = tuple(sorted(set(cyc)))
                if canon not in reported_cycles:
                    reported_cycles.add(canon)
                    errors.append(
                        "Workflow graph contains a cycle: "
                        + " -> ".join(str(x) for x in cyc)
                    )
            elif state == 0:
                _dfs_cycles(nxt, path)
        path.pop()
        color[node] = 2

    for sid in step_by_id:
        if color.get(sid, 0) == 0:
            _dfs_cycles(sid, [])

    # --- Walk the graph ----------------------------------------------------
    config = wf.config or {}
    has_explicit_start = bool(config.get("start_step_ids"))
    has_connections = any(_all_step_targets(s) for s in steps)
    visited: set = set()
    order: List[int] = []

    if not (has_explicit_start or has_connections):
        # Linear workflow: steps run in position order.
        order = [s.id for s in steps]
    else:
        incoming = set()
        for s in steps:
            incoming.update(_all_step_targets(s))
        start_ids = [i for i in (config.get("start_step_ids") or []) if i in step_by_id]
        if not start_ids:
            start_ids = [s.id for s in steps if s.id not in incoming]
        if not start_ids:
            warnings.append("No start step found (the graph appears to have a cycle); starting from the first step")
            start_ids = [steps[0].id]
        queue = list(start_ids)
        while queue:
            sid = queue.pop(0)
            if sid in visited or sid not in step_by_id:
                continue
            # Mark visited while walking: the queue used to loop forever on a
            # cycle (A -> B -> A kept re-enqueueing A).
            visited.add(sid)
            order.append(sid)
            step = step_by_id[sid]
            if step.step_type == "condition":
                # Evaluate routes against the sample input; catch bad expressions.
                try:
                    route = engine._get_targets(step, context)
                except Exception as e:
                    errors.append(f"Step {sid} ({step.title or step.step_type}): {e}")
                    route = []
                for t in route:
                    if t not in visited and t not in queue:
                        queue.append(t)
            else:
                # Follow all declared successors, including the on-failure
                # handler branch, so it is validated/simulated too.
                for t in _all_step_targets(step):
                    if t not in visited and t not in queue:
                        queue.append(t)

    # --- Simulate each step in order --------------------------------------
    for sid in order:
        step = step_by_id.get(sid)
        if step is None:
            continue
        visited.add(sid)
        d = step.definition or {}
        report: Dict[str, Any] = {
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
        }
        if not step.is_enabled:
            report["status"] = "skipped"
            report["simulated_output"] = {"skipped_reason": "step_disabled"}
        else:
            if step.step_type in HUMAN_PAUSE_TYPES:
                report["pauses_for_human"] = True
                pause_steps.append({
                    "step_id": sid,
                    "title": step.title or step.step_type,
                    "step_type": step.step_type,
                })
            # Template sanity check (does not block simulation on unresolved step outputs).
            if context_has_templates(step.definition):
                try:
                    interpolate(step.definition, ReferenceContext(input_data=context, step_outputs={}))
                except Exception as e:
                    msg = f"Step {sid}: template reference could not be resolved in dry run ({e})"
                    report["warnings"].append(msg)
                    warnings.append(msg)
            out = _simulated_output(step, context)
            report["simulated_output"] = out
            if report["status"] != "skipped":
                context.update(out)
        # Record the route it would take.
        try:
            if step.step_type == "condition" and step.is_enabled:
                route = engine._get_targets(step, context)
            elif not step.is_enabled or not (has_explicit_start or has_connections):
                route = []
            else:
                route = list(d.get("next_step_ids") or [])
                if not route and d.get("next_step_id") is not None:
                    route = [d["next_step_id"]]
            report["route_taken"] = [int(t) for t in route if t in step_by_id]
        except Exception as e:
            report["errors"].append(str(e))
            errors.append(f"Step {sid}: {e}")
        step_reports.append(report)

    # Unreachable steps in graph mode.
    unreachable = [sid for sid in step_by_id if sid not in visited]
    if unreachable and (has_explicit_start or has_connections):
        for sid in unreachable:
            s = step_by_id[sid]
            warnings.append(f"Step {sid} ({s.title or s.step_type}) is unreachable from the start step")

    # Steps that would pause the real run for human action.
    if pause_steps:
        labels = ", ".join(
            f"{p['title']} (#{p['step_id']})" for p in pause_steps
        )
        warnings.append(
            "Dry run: the workflow would pause for human action at step(s): " + labels
        )

    # Side-effect note.
    side_effect_types = sorted({s.step_type for s in steps if s.step_type in SIDE_EFFECT_TYPES})
    if side_effect_types:
        warnings.append("Dry run only: no side effects were executed for step types: " + ", ".join(side_effect_types))

    return {
        "valid": len(errors) == 0,
        "dry_run": True,
        "workflow_id": wf.id,
        "workflow_name": wf.name,
        "steps": step_reports,
        "errors": errors,
        "warnings": warnings,
        "pause_steps": pause_steps,
        "step_count": len(step_reports),
        "final_context": context,
    }
