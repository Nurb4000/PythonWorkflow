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
from app.services.interpolation import ReferenceContext, interpolate, context_has_templates
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)

# Step types that produce an externally visible effect. The dry run never calls
# these executors; it returns a mocked output instead.
SIDE_EFFECT_TYPES = {
    "email", "webhook", "api_call", "cmdb_update", "database_query", "ai_condition",
    "report", "custom_code", "form", "readonly_form", "human_task", "approval",
    "sub_workflow", "programmable_delay", "delay", "loop", "try_catch",
}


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
    known_types = set(engine.step_executors.keys())
    context: Dict[str, Any] = dict(input_data or {})
    errors: List[str] = []
    warnings: List[str] = []
    step_reports: List[Dict[str, Any]] = []

    steps = sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id))
    if not steps:
        return {
            "valid": False, "dry_run": True, "workflow_id": wf.id,
            "workflow_name": wf.name, "errors": ["Workflow has no steps"],
            "warnings": [], "steps": [], "final_context": context,
        }
    step_by_id = {s.id: s for s in steps}

    # --- Static validation -------------------------------------------------
    for s in steps:
        d = s.definition or {}
        if s.step_type not in known_types:
            errors.append(f"Step {s.id} ({s.title or s.step_type}): unknown step type '{s.step_type}'")
        if s.step_type == "custom_code":
            code = d.get("code")
            if not isinstance(code, str) or not code.strip():
                errors.append(f"Step {s.id} ({s.title or s.step_type}): custom_code has no code")
            else:
                try:
                    ast.parse(code)
                except SyntaxError as e:
                    errors.append(f"Step {s.id} ({s.title or s.step_type}): Python syntax error: {e.msg} (line {e.lineno})")
        # Validate explicit next targets exist.
        targets = list(d.get("next_step_ids") or [])
        if d.get("next_step_id") is not None:
            targets.append(d["next_step_id"])
        if s.step_type == "condition":
            for r in d.get("routes") or []:
                if r.get("target_step_id") is not None:
                    targets.append(r["target_step_id"])
            if d.get("default_target_step_id") is not None:
                targets.append(d["default_target_step_id"])
        for tid in targets:
            if tid not in step_by_id:
                errors.append(f"Step {s.id} ({s.title or s.step_type}): target step {tid} does not exist")

    # --- Walk the graph ----------------------------------------------------
    config = wf.config or {}
    has_explicit_start = bool(config.get("start_step_ids"))
    has_connections = any(
        (s.definition or {}).get("next_step_id")
        or (s.definition or {}).get("next_step_ids")
        or any(r.get("target_step_id") for r in ((s.definition or {}).get("routes") or []))
        for s in steps
    )
    visited: set = set()
    order: List[int] = []

    if not (has_explicit_start or has_connections):
        # Linear workflow: steps run in position order.
        order = [s.id for s in steps]
    else:
        incoming = set()
        for s in steps:
            d = s.definition or {}
            for tid in list(d.get("next_step_ids") or []) + (
                [d["next_step_id"]] if d.get("next_step_id") is not None else []
            ):
                incoming.add(tid)
            if s.step_type == "condition":
                for r in d.get("routes") or []:
                    if r.get("target_step_id") is not None:
                        incoming.add(r["target_step_id"])
                if d.get("default_target_step_id") is not None:
                    incoming.add(d["default_target_step_id"])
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
                d = step.definition or {}
                nxt = list(d.get("next_step_ids") or [])
                if not nxt and d.get("next_step_id") is not None:
                    nxt = [d["next_step_id"]]
                for t in nxt:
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
            "warnings": [],
            "errors": [],
        }
        if not step.is_enabled:
            report["status"] = "skipped"
            report["simulated_output"] = {"skipped_reason": "step_disabled"}
        else:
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
        "step_count": len(step_reports),
        "final_context": context,
    }
