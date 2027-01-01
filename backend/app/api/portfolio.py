"""Project portfolio rollup API.

Builds a portfolio view from project workflow runs. A run is treated as a
project when its accumulated ``input_data`` contains a non-empty
``project_title``. This keeps the view generic: any workflow that collects a
project request (for example the Project Intake and Management package) appears
in the portfolio without a separate project table.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db
from app.core.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    page_envelope,
    resolve_query_default,
)
from app.models.auth import User
from app.models.date_targets import DateTarget
from app.models.schemas import Task, Workflow, WorkflowRun
from app.services.tenant_scoping import scope_current_tenant

router = APIRouter()

PROJECT_OPEN_TASK_STATUSES = ("open", "review", "owned")


def _as_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _currency(data: dict) -> str:
    raw = (
        data.get("currency")
        or data.get("estimated_budget_currency")
        or data.get("budget_currency")
        or "USD"
    )
    return str(raw).upper()[:12] if raw else "USD"


def _iso(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _portfolio_item(run: WorkflowRun, workflow_name: str, task_title: Optional[str], targets: list[DateTarget]) -> dict:
    data = run.input_data or {}
    currency = _currency(data)
    target_payload = [
        {
            "id": t.id,
            "target_key": t.target_key,
            "target_datetime": _iso(t.target_datetime),
            "status": t.status,
        }
        for t in targets
    ]
    return {
        "run_id": run.id,
        "workflow_id": run.workflow_id,
        "workflow_name": workflow_name,
        "project_title": data.get("project_title", ""),
        "status": run.status,
        "requester_name": data.get("requester_name") or data.get("requester") or "",
        "department": data.get("department") or "",
        "sponsor_name": data.get("sponsor_name") or "",
        "project_type": data.get("project_type") or "",
        "project_tier": data.get("project_tier") or "Unassigned",
        "business_priority": data.get("business_priority") or data.get("priority") or "",
        "estimated_budget": _as_number(data.get("estimated_budget")),
        "approved_budget": _as_number(data.get("approved_budget")),
        "budget_spent": _as_number(data.get("budget_spent")),
        "actual_cost": _as_number(data.get("actual_cost")),
        "currency": currency,
        "percent_complete": _as_number(data.get("percent_complete")),
        "target_start_date": data.get("target_start_date") or data.get("planned_start_date"),
        "target_end_date": data.get("target_end_date") or data.get("planned_end_date"),
        "actual_end_date": data.get("actual_end_date"),
        "current_task": task_title,
        "date_targets": target_payload,
        "created_at": _iso(run.created_at),
        "completed_at": _iso(run.completed_at),
    }


def _build_summary(items: list[dict]) -> dict:
    by_status: dict[str, int] = {}
    by_tier: dict[str, int] = {}
    budgets: dict[str, dict[str, float]] = {}

    for item in items:
        status = item.get("status") or "unknown"
        by_status[status] = by_status.get(status, 0) + 1
        tier = item.get("project_tier") or "Unassigned"
        by_tier[tier] = by_tier.get(tier, 0) + 1

        currency = item.get("currency") or "USD"
        bucket = budgets.setdefault(
            currency,
            {
                "estimated_budget": 0.0,
                "approved_budget": 0.0,
                "budget_spent": 0.0,
                "actual_cost": 0.0,
            },
        )
        for field in ("estimated_budget", "approved_budget", "budget_spent", "actual_cost"):
            value = item.get(field)
            if value is not None:
                bucket[field] += value

    for bucket in budgets.values():
        actual = bucket["actual_cost"]
        bucket["actual_vs_estimated"] = round(actual - bucket["estimated_budget"], 2)
        bucket["actual_vs_approved"] = round(actual - bucket["approved_budget"], 2)
        for field in ("estimated_budget", "approved_budget", "budget_spent", "actual_cost"):
            bucket[field] = round(bucket[field], 2)

    return {
        "project_count": len(items),
        "by_status": by_status,
        "by_tier": by_tier,
        "budgets": budgets,
    }


@router.get("/projects")
async def list_portfolio_projects(
    workflow_id: Optional[int] = Query(None, description="Filter by workflow ID"),
    status: Optional[str] = Query(None, description="Filter by workflow run status"),
    search: Optional[str] = Query(None, description="Search project title, requester, department, or sponsor"),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List project-like workflow runs with portfolio summary and budget rollup."""
    workflow_id = resolve_query_default(workflow_id)
    status = resolve_query_default(status)
    search = resolve_query_default(search)

    stmt = scope_current_tenant(db, select(WorkflowRun), current_user)
    if workflow_id is not None:
        stmt = stmt.where(WorkflowRun.workflow_id == workflow_id)
    if status:
        stmt = stmt.where(WorkflowRun.status == status)
    runs = (await db.execute(stmt.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()))).scalars().all()

    project_runs = [
        run for run in runs
        if isinstance(run.input_data, dict) and str(run.input_data.get("project_title") or "").strip()
    ]

    needle = str(search or "").strip().lower()
    if needle:
        def _matches(run: WorkflowRun) -> bool:
            data = run.input_data or {}
            haystack = " ".join(
                str(data.get(k) or "")
                for k in ("project_title", "requester_name", "requester", "department", "sponsor_name")
            ).lower()
            return needle in haystack

        project_runs = [run for run in project_runs if _matches(run)]

    run_ids = [run.id for run in project_runs]
    workflow_ids = {run.workflow_id for run in project_runs if run.workflow_id is not None}

    workflow_names: dict[int, str] = {}
    if workflow_ids:
        rows = (
            await db.execute(select(Workflow.id, Workflow.name).where(Workflow.id.in_(workflow_ids)))
        ).all()
        workflow_names = {wid: name for wid, name in rows}

    latest_open_task: dict[int, str] = {}
    targets_by_run: dict[int, list[DateTarget]] = {}
    if run_ids:
        task_rows = (
            await db.execute(
                select(Task.workflow_run_id, Task.title, Task.id)
                .where(
                    Task.workflow_run_id.in_(run_ids),
                    Task.status.in_(PROJECT_OPEN_TASK_STATUSES),
                    Task.is_active == True,  # noqa: E712
                )
                .order_by(Task.id.desc())
            )
        ).all()
        for run_id, title, _task_id in task_rows:
            latest_open_task.setdefault(run_id, title)

        target_rows = (
            await db.execute(
                select(DateTarget)
                .where(
                    DateTarget.workflow_run_id.in_(run_ids),
                    DateTarget.is_active == True,  # noqa: E712
                )
                .order_by(DateTarget.target_datetime.asc())
            )
        ).scalars().all()
        for target in target_rows:
            targets_by_run.setdefault(target.workflow_run_id, []).append(target)

    items = [
        _portfolio_item(
            run,
            workflow_names.get(run.workflow_id) or run.workflow_name or "",
            latest_open_task.get(run.id),
            targets_by_run.get(run.id, []),
        )
        for run in project_runs
    ]
    summary = _build_summary(items)

    page_num = int(resolve_query_default(page))
    size = int(resolve_query_default(page_size))
    start = (page_num - 1) * size
    envelope = page_envelope(items[start : start + size], len(items), page_num, size)
    envelope["summary"] = summary
    return envelope
