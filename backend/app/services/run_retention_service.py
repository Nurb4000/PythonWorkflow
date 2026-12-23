"""Scheduled pruning of old workflow run history (T3.2).

Workflow runs accumulate forever: every execution writes a ``workflow_runs`` row,
its ``step_instances``, any approval ``tasks``, email-trigger processing logs and
form submissions tied to that run. Left unbounded the run-history tables grow
without limit and slow down the audit/reporting queries that read them.

This module prunes rows whose *retention timestamp* is older than a configurable
window (``settings.run_history_retention_days``, default 90). It is intentionally
a plain, dependency-free async function so it can be called both from the daily
scheduler job and directly from tests.

FK-safety
---------
``workflow_runs`` is referenced (strict NO-ACTION foreign keys -- none declare
``ondelete``) by four tables:

* ``step_instances.workflow_run_id``   (NOT NULL)
* ``tasks.workflow_run_id``            (nullable)
* ``email_processing_log.run_id``      (nullable)
* ``form_submissions.workflow_run_id`` (nullable)

(``webhook_logs.run_id`` declares ``ondelete SET NULL`` and is left untouched.)

So a bulk ``DELETE`` of old runs would violate those constraints unless the
referencing rows are removed first. We therefore prune in dependency order --
dependents of the aging runs, then the runs themselves -- inside a single
transaction so the whole unit (run + steps + tasks + related logs/submissions)
is removed atomically. Standalone tasks (no owning run) are pruned on their own
last-activity timestamp afterwards.

Best effort
-----------
Like ``prune_webhook_logs``, pruning must never break the platform: any error is
logged and swallowed, returning whatever counts were gathered so far.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select

from app.core.database import async_session_factory
from app.models.email_trigger import EmailProcessingLog
from app.models.forms import FormSubmission
from app.models.schemas import StepInstance, Task, WorkflowRun

logger = logging.getLogger(__name__)


def _retention_cutoff(older_than_days: int) -> datetime:
    """UTC timestamp marking the boundary of the retention window."""
    return datetime.now(timezone.utc) - timedelta(days=max(0, int(older_than_days)))


# Retention predicate shared by workflow_runs and every table that references them.
# ``completed_at`` is NULL while a run is in flight, so fall back to ``created_at``
# -- a run created longer ago than the window (even if still "running") is stale.
def _run_old_expr(cutoff: datetime):
    return func.coalesce(WorkflowRun.completed_at, WorkflowRun.created_at) < cutoff


# Last-activity timestamp for standalone tasks (no owning run). Tasks carry
# closed_at / completed_at / updated_at / created_at; use the latest available so
# a task still being worked is never pruned.
def _task_old_expr(cutoff: datetime):
    return func.coalesce(
        Task.closed_at, Task.completed_at, Task.updated_at, Task.created_at
    ) < cutoff


async def _delete_where(db: Any, model: Any, condition: Any) -> int:
    """Delete rows matching *condition* within *db*'s transaction.

    Returns the number removed via ``rowcount`` (asyncpg reports it), mirroring
    ``prune_webhook_logs``. All deletes share one transaction so dependent rows are
    gone before their parent runs are deleted and the whole unit commits atomically.
    """
    result = await db.execute(delete(model).where(condition))
    return int(result.rowcount or 0)


async def prune_run_history(older_than_days: int) -> dict[str, int]:
    """Prune workflow run history older than ``older_than_days``.

    Returns a dict of per-table deleted counts. Safe to call repeatedly (idempotent
    -- a second run finds nothing old to delete). Never raises; on error it logs and
    returns whatever was counted so far, leaving the DB in its pre-call state (the
    deletes run in one transaction that is rolled back on failure).
    """
    cutoff = _retention_cutoff(older_than_days)
    counts = {
        "workflow_runs": 0,
        "step_instances": 0,
        "tasks": 0,
        "email_logs": 0,
        "form_submissions": 0,
    }

    try:
        async with async_session_factory() as db:
            old_runs = _run_old_expr(cutoff)
            run_id_subq = select(WorkflowRun.id).where(old_runs)

            # 1. Dependents of the aging runs first (FK-safe: children before parent).
            counts["step_instances"] = await _delete_where(
                db, StepInstance, StepInstance.workflow_run_id.in_(run_id_subq)
            )
            counts["tasks"] += await _delete_where(
                db, Task, Task.workflow_run_id.in_(run_id_subq)
            )
            counts["email_logs"] = await _delete_where(
                db, EmailProcessingLog, EmailProcessingLog.run_id.in_(run_id_subq)
            )
            counts["form_submissions"] = await _delete_where(
                db, FormSubmission, FormSubmission.workflow_run_id.in_(run_id_subq)
            )

            # 2. The runs themselves.
            counts["workflow_runs"] = await _delete_where(db, WorkflowRun, old_runs)

            # 3. Standalone tasks (no owning run) pruned on their own age.
            counts["tasks"] += await _delete_where(
                db, Task, Task.workflow_run_id.is_(None) & _task_old_expr(cutoff)
            )

            await db.commit()
            logger.info(
                "Run-history retention pruned %s row(s) older than %s days: %s",
                sum(counts.values()),
                older_than_days,
                counts,
            )
            return counts
    except Exception as exc:  # best-effort: pruning must never break the platform
        logger.warning("Run-history retention prune failed: %s", exc)
        return counts
