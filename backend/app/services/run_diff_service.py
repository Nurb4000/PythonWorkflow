"""Compare two workflow runs of the same workflow.

The diff covers run status/input/output/errors, step instance statuses,
durations, routes and step input/output changes. Pure helpers keep the logic
easy to test without a database.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

_MISSING = object()


def _json_safe(value: Any) -> Any:
    """Return a JSON-friendly copy of a value (dates become ISO strings)."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def diff_values(before: Any, after: Any, path: str = "") -> List[Dict[str, Any]]:
    """Return a list of changes between two JSON-like values.

    Each change is ``{path, kind, before, after}`` where kind is ``added``,
    ``removed`` or ``changed``. Dicts are compared key by key and nested dicts
    recurse with dotted paths; other values compare as a whole.
    """
    changes: List[Dict[str, Any]] = []
    if before is _MISSING and after is _MISSING:
        return changes
    if before is _MISSING:
        changes.append(
            {
                "path": path,
                "kind": "added",
                "before": None,
                "after": _json_safe(after),
            }
        )
        return changes
    if after is _MISSING:
        changes.append(
            {
                "path": path,
                "kind": "removed",
                "before": _json_safe(before),
                "after": None,
            }
        )
        return changes
    if isinstance(before, dict) and isinstance(after, dict):
        keys = sorted(set(before.keys()) | set(after.keys()), key=lambda k: str(k))
        for key in keys:
            child_path = f"{path}.{key}" if path else str(key)
            changes.extend(
                diff_values(
                    before.get(key, _MISSING),
                    after.get(key, _MISSING),
                    child_path,
                )
            )
        return changes
    if before != after:
        changes.append(
            {
                "path": path or "(root)",
                "kind": "changed",
                "before": _json_safe(before),
                "after": _json_safe(after),
            }
        )
    return changes


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def _run_summary(run: Any) -> Dict[str, Any]:
    return {
        "id": run.id,
        "workflow_id": run.workflow_id,
        "workflow_name": getattr(run, "workflow_name", "") or "",
        "status": run.status,
        "triggered_by": getattr(run, "triggered_by", "") or "",
        "created_at": _iso(getattr(run, "created_at", None)),
        "started_at": _iso(getattr(run, "started_at", None)),
        "completed_at": _iso(getattr(run, "completed_at", None)),
        "duration_seconds": _round(getattr(run, "duration_seconds", None)),
        "error_message": getattr(run, "error_message", "") or "",
        "output_data": _json_safe(getattr(run, "output_data", {}) or {}),
    }


def _round(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def _step_summary(inst: Any) -> Dict[str, Any]:
    return {
        "id": inst.id,
        "step_id": inst.step_id,
        "title": getattr(inst, "step_title", "") or getattr(inst, "title", "") or "",
        "step_type": getattr(inst, "step_type", "") or "",
        "position": getattr(inst, "position", 0) or 0,
        "status": getattr(inst, "status", "") or "",
        "duration_seconds": _round(getattr(inst, "duration_seconds", None)),
        "route_taken": list(getattr(inst, "custom_data", {}).get("route_taken") or [])
        if isinstance(getattr(inst, "custom_data", None), dict)
        else [],
        "error_message": getattr(inst, "error_message", "") or "",
        "input_data": _json_safe(getattr(inst, "input_data", {}) or {}),
        "output_data": _json_safe(getattr(inst, "output_data", {}) or {}),
    }


def _pair_key(inst: Any, seen: Dict[Any, int]) -> Tuple[Any, int]:
    """Pair steps by step_id (or position when step_id is missing)."""
    step_id = getattr(inst, "step_id", None)
    if step_id is not None:
        base: Any = ("step", step_id)
    else:
        base = ("pos", getattr(inst, "position", 0) or 0)
    index = seen.get(base, 0)
    seen[base] = index + 1
    return (base, index)


def build_run_diff(
    run_a: Any, steps_a: List[Any], run_b: Any, steps_b: List[Any]
) -> Dict[str, Any]:
    """Build the full diff payload for two runs and their step instances."""
    input_changes = diff_values(run_a.input_data or {}, run_b.input_data or {})
    output_changes = diff_values(run_a.output_data or {}, run_b.output_data or {})
    error_changed = (run_a.error_message or "") != (run_b.error_message or "")
    status_changed = run_a.status != run_b.status

    seen_a: Dict[Any, int] = {}
    seen_b: Dict[Any, int] = {}
    map_a = {_pair_key(inst, seen_a): inst for inst in steps_a}
    map_b = {_pair_key(inst, seen_b): inst for inst in steps_b}

    step_rows: List[Dict[str, Any]] = []
    order: List[Tuple[Any, int]] = list(map_a.keys()) + [
        k for k in map_b.keys() if k not in map_a
    ]
    for key in order:
        inst_a = map_a.get(key)
        inst_b = map_b.get(key)
        any_inst = inst_a if inst_a is not None else inst_b
        if inst_a is None and inst_b is not None:
            step_rows.append(
                {
                    "only_in": "b",
                    "step_id": inst_b.step_id,
                    "title": getattr(inst_b, "step_title", "")
                    or getattr(inst_b, "title", "")
                    or "",
                    "step_type": getattr(inst_b, "step_type", "") or "",
                    "position": getattr(inst_b, "position", 0) or 0,
                    "status_a": None,
                    "status_b": inst_b.status,
                    "duration_a": None,
                    "duration_b": _round(getattr(inst_b, "duration_seconds", None)),
                    "route_a": [],
                    "route_b": _step_summary(inst_b)["route_taken"],
                    "error_a": None,
                    "error_b": getattr(inst_b, "error_message", "") or "",
                    "input_changes": [],
                    "output_changes": [],
                    "changed": True,
                }
            )
            continue
        if inst_b is None and inst_a is not None:
            step_rows.append(
                {
                    "only_in": "a",
                    "step_id": inst_a.step_id,
                    "title": getattr(inst_a, "step_title", "")
                    or getattr(inst_a, "title", "")
                    or "",
                    "step_type": getattr(inst_a, "step_type", "") or "",
                    "position": getattr(inst_a, "position", 0) or 0,
                    "status_a": inst_a.status,
                    "status_b": None,
                    "duration_a": _round(getattr(inst_a, "duration_seconds", None)),
                    "duration_b": None,
                    "route_a": _step_summary(inst_a)["route_taken"],
                    "route_b": [],
                    "error_a": getattr(inst_a, "error_message", "") or "",
                    "error_b": None,
                    "input_changes": [],
                    "output_changes": [],
                    "changed": True,
                }
            )
            continue

        sum_a = _step_summary(inst_a)
        sum_b = _step_summary(inst_b)
        step_input_changes = diff_values(sum_a["input_data"], sum_b["input_data"])
        step_output_changes = diff_values(sum_a["output_data"], sum_b["output_data"])
        route_changed = sum_a["route_taken"] != sum_b["route_taken"]
        error_changed_step = sum_a["error_message"] != sum_b["error_message"]
        status_changed_step = sum_a["status"] != sum_b["status"]
        duration_changed = sum_a["duration_seconds"] != sum_b["duration_seconds"]
        changed = bool(
            step_input_changes
            or step_output_changes
            or route_changed
            or error_changed_step
            or status_changed_step
            or duration_changed
        )
        step_rows.append(
            {
                "only_in": None,
                "step_id": any_inst.step_id,
                "title": sum_a["title"] or sum_b["title"],
                "step_type": sum_a["step_type"] or sum_b["step_type"],
                "position": min(sum_a["position"], sum_b["position"]),
                "status_a": sum_a["status"],
                "status_b": sum_b["status"],
                "status_changed": status_changed_step,
                "duration_a": sum_a["duration_seconds"],
                "duration_b": sum_b["duration_seconds"],
                "duration_changed": duration_changed,
                "route_a": sum_a["route_taken"],
                "route_b": sum_b["route_taken"],
                "route_changed": route_changed,
                "error_a": sum_a["error_message"],
                "error_b": sum_b["error_message"],
                "error_changed": error_changed_step,
                "input_changes": step_input_changes,
                "output_changes": step_output_changes,
                "changed": changed,
            }
        )

    step_rows.sort(key=lambda row: (row["position"], row["step_id"] or 0))
    changed_steps = sum(1 for row in step_rows if row["changed"])
    summary = {
        "status_changed": status_changed,
        "input_changed": bool(input_changes),
        "output_changed": bool(output_changes),
        "error_changed": error_changed,
        "steps_total": len(step_rows),
        "steps_changed": changed_steps,
        "steps_unchanged": len(step_rows) - changed_steps,
        "steps_only_a": sum(1 for row in step_rows if row["only_in"] == "a"),
        "steps_only_b": sum(1 for row in step_rows if row["only_in"] == "b"),
        "identical": not (
            status_changed
            or input_changes
            or output_changes
            or error_changed
            or changed_steps > 0
        ),
    }

    return {
        "same_workflow": run_a.workflow_id == run_b.workflow_id,
        "run_a": _run_summary(run_a),
        "run_b": _run_summary(run_b),
        "input_changes": input_changes,
        "output_changes": output_changes,
        "error_changed": error_changed,
        "steps": step_rows,
        "summary": summary,
    }
