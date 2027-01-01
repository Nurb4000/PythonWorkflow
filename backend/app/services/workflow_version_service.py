"""Workflow version snapshots (Feature-Plan §2.4).

Each successful create/save captures a point-in-time snapshot of a workflow's
definition so versions can be listed, inspected, and restored. The full
definition (name/description/config/tags + serialized steps) is stored as JSON;
step *connections* live inside each step's ``definition`` JSON, so serializing the
steps preserves the graph.

Design notes:
- Snapshots are tagged with ``Workflow.version`` at capture time, so every version
  (including the latest) has an inspectable/restore-able definition.
- Serialization is intentionally defensive (``or {}`` / ``or []``) so a snapshot
  is always valid JSON even if a field was later changed on the model.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schemas import Workflow, WorkflowStep, WorkflowVersion
from app.services.run_diff_service import diff_values


def _serialize_steps(steps) -> List[Dict[str, Any]]:
    return [
        {
            "step_type": s.step_type,
            "title": s.title,
            "definition": s.definition or {},
            "position": s.position,
            "condition_expr": s.condition_expr,
            "is_enabled": s.is_enabled,
            "description": s.description,
            "max_retries": s.max_retries,
            "retry_delay_seconds": s.retry_delay_seconds,
            "failure_hook_url": s.failure_hook_url,
        }
        for s in steps
    ]


def build_snapshot(workflow: Workflow, steps) -> Dict[str, Any]:
    """Build the JSON snapshot stored on a WorkflowVersion row."""
    return {
        "name": workflow.name,
        "description": workflow.description or "",
        "config": workflow.config or {},
        "tags": workflow.tags or [],
        "entry_form_id": workflow.entry_form_id,
        "service_id": workflow.service_id,
        "environment": workflow.environment,
        "steps": _serialize_steps(steps),
    }


async def _steps_for(db: AsyncSession, workflow_id: int):
    stmt = select(WorkflowStep).where(
        WorkflowStep.workflow_id == workflow_id
    ).order_by(WorkflowStep.position)
    return (await db.execute(stmt)).scalars().all()


async def snapshot_workflow(
    db: AsyncSession,
    workflow: Workflow,
    version_number: int,
    label: str = "",
    created_by: Optional[int] = None,
) -> WorkflowVersion:
    """Persist a snapshot of ``workflow``'s current definition as ``version_number``."""
    steps = await _steps_for(db, workflow.id)
    row = WorkflowVersion(
        workflow_id=workflow.id,
        version_number=version_number,
        label=label or "",
        snapshot=build_snapshot(workflow, steps),
        created_by=created_by,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    return row


async def list_versions(db: AsyncSession, workflow_id: int) -> List[Dict[str, Any]]:
    """Version metadata (newest first) -- no payload, for the history list UI."""
    rows = (
        await db.execute(
            select(WorkflowVersion).where(
                WorkflowVersion.workflow_id == workflow_id
            ).order_by(WorkflowVersion.version_number.desc())
        )
    ).scalars().all()
    out = []
    for r in rows:
        steps = (r.snapshot or {}).get("steps", [])
        out.append({
            "id": r.id,
            "version_number": r.version_number,
            "label": r.label,
            "step_count": len(steps),
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })
    return out


async def get_version(db: AsyncSession, version_id: int) -> Optional[WorkflowVersion]:
    return await db.get(WorkflowVersion, version_id)


def _version_summary(row: WorkflowVersion) -> Dict[str, Any]:
    return {
        "id": row.id,
        "version_number": row.version_number,
        "label": row.label or "",
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def compare_snapshots(snapshot_a: Dict[str, Any], snapshot_b: Dict[str, Any]) -> Dict[str, Any]:
    """Compare two workflow snapshots field by field and step by step."""
    top_a = {k: v for k, v in (snapshot_a or {}).items() if k != "steps"}
    top_b = {k: v for k, v in (snapshot_b or {}).items() if k != "steps"}
    field_changes = diff_values(top_a, top_b)

    steps_a = (snapshot_a or {}).get("steps") or []
    steps_b = (snapshot_b or {}).get("steps") or []
    step_rows: List[Dict[str, Any]] = []
    for index in range(max(len(steps_a), len(steps_b))):
        step_a = steps_a[index] if index < len(steps_a) else None
        step_b = steps_b[index] if index < len(steps_b) else None
        if step_a is None:
            step_rows.append({
                "index": index,
                "status": "added",
                "title": (step_b or {}).get("title", "") or "",
                "step_type": (step_b or {}).get("step_type", "") or "",
                "changes": [],
            })
        elif step_b is None:
            step_rows.append({
                "index": index,
                "status": "removed",
                "title": (step_a or {}).get("title", "") or "",
                "step_type": (step_a or {}).get("step_type", "") or "",
                "changes": [],
            })
        else:
            changes = diff_values(step_a, step_b)
            step_rows.append({
                "index": index,
                "status": "changed" if changes else "unchanged",
                "title": step_b.get("title", "") or step_a.get("title", "") or "",
                "step_type": step_b.get("step_type", "") or step_a.get("step_type", "") or "",
                "changes": changes,
            })

    summary = {
        "identical": not field_changes and all(row["status"] == "unchanged" for row in step_rows),
        "fields_changed": len(field_changes),
        "steps_added": sum(1 for row in step_rows if row["status"] == "added"),
        "steps_removed": sum(1 for row in step_rows if row["status"] == "removed"),
        "steps_changed": sum(1 for row in step_rows if row["status"] == "changed"),
        "steps_unchanged": sum(1 for row in step_rows if row["status"] == "unchanged"),
        "steps_total": len(step_rows),
    }
    return {
        "field_changes": field_changes,
        "steps": step_rows,
        "summary": summary,
    }


async def compare_versions(
    db: AsyncSession,
    workflow_id: int,
    from_version_id: int,
    to_version_id: int,
) -> Optional[Dict[str, Any]]:
    """Compare two versions of the same workflow; None if either is missing."""
    row_a = await db.get(WorkflowVersion, from_version_id)
    row_b = await db.get(WorkflowVersion, to_version_id)
    if (
        row_a is None or row_b is None
        or row_a.workflow_id != workflow_id or row_b.workflow_id != workflow_id
    ):
        return None
    snap_a = row_a.snapshot if isinstance(row_a.snapshot, dict) else {}
    snap_b = row_b.snapshot if isinstance(row_b.snapshot, dict) else {}
    result = compare_snapshots(snap_a, snap_b)
    result["workflow_id"] = workflow_id
    result["from_version"] = _version_summary(row_a)
    result["to_version"] = _version_summary(row_b)
    return result


async def restore_version(
    db: AsyncSession,
    workflow_id: int,
    version_id: int,
    created_by: Optional[int] = None,
) -> Optional[Workflow]:
    """Revert a workflow to an earlier snapshot, capturing the result as a new version.

    Returns the updated ``Workflow`` (with steps reloaded), or ``None`` if the
    version/workflow does not exist or belongs to a different workflow.
    """
    row = await db.get(WorkflowVersion, version_id)
    if row is None or row.workflow_id != workflow_id:
        return None
    if not isinstance(row.snapshot, dict):
        return None

    workflow = await db.get(Workflow, workflow_id)
    if workflow is None:
        return None

    snap = row.snapshot
    workflow.name = snap.get("name", workflow.name)
    workflow.description = snap.get("description", workflow.description)
    workflow.config = snap.get("config", workflow.config)
    workflow.tags = snap.get("tags", workflow.tags)
    workflow.entry_form_id = snap.get("entry_form_id", workflow.entry_form_id)
    workflow.service_id = snap.get("service_id", workflow.service_id)

    # Replace steps with the snapshot's steps (connections are inside each definition).
    existing = await _steps_for(db, workflow_id)
    for step in existing:
        await db.delete(step)
    for i, sd in enumerate(snap.get("steps", [])):
        db.add(WorkflowStep(
            workflow_id=workflow_id,
            step_type=sd["step_type"],
            definition=sd.get("definition", {}),
            position=i,
            condition_expr=sd.get("condition_expr", ""),
            is_enabled=sd.get("is_enabled", True),
            title=sd.get("title", ""),
            description=sd.get("description", ""),
            max_retries=sd.get("max_retries", 0),
            retry_delay_seconds=sd.get("retry_delay_seconds", 0),
            failure_hook_url=sd.get("failure_hook_url", ""),
            tenant_id=workflow.tenant_id,
        ))

    workflow.version += 1
    await db.commit()
    await snapshot_workflow(
        db, workflow, workflow.version,
        label=f"Restored from v{row.version_number}", created_by=created_by,
    )
    await db.refresh(workflow, attribute_names=["steps"])
    return workflow
