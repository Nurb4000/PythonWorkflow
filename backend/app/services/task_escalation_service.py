"""Task escalation rules service and scheduler check.

Rules are evaluated against active tasks (status open/review/owned) by the
scheduler. Each rule fires at most once per task; fired rule ids are stored in
``task.custom_data["escalation_rule_runs"]``. The task deadline is the OLA
closure target (created_at + ola_closure_target_hours), then
``custom_data["expires_at"]`` / ``custom_data["due_at"]``, then the rule's
``fallback_hours`` when set. Actions:

- ``remind``: notify the assignee (or active group members) before the deadline.
- ``reassign``: move the task to ``target_user_id`` and/or ``target_group_id``.
- ``escalate_manager``: notify a manager and raise the escalation level. The
  manager is ``target_user_id``, else the assignee's
  ``custom_data["manager_id"]``, else the assigned group's
  ``custom_data["manager_user_id"]``, else active admins.
- ``auto_approve`` / ``auto_deny``: complete the task with an approval decision
  in ``result_data`` and resume its workflow run.
"""
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import Group, User, user_groups
from app.models.schemas import Task, Workflow, WorkflowRun
from app.models.task_escalation import TaskEscalationRule
from app.services.notification_service import create_notification

logger = logging.getLogger(__name__)

VALID_TRIGGERS = ("before_due", "on_due", "after_due")
VALID_ACTIONS = ("remind", "reassign", "escalate_manager", "auto_approve", "auto_deny")
ACTIVE_TASK_STATUSES = ("open", "review", "owned")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def rule_response(rule: TaskEscalationRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "tenant_id": rule.tenant_id,
        "workflow_id": rule.workflow_id,
        "name": rule.name,
        "description": rule.description or "",
        "enabled": bool(rule.enabled),
        "trigger_type": rule.trigger_type,
        "offset_minutes": int(rule.offset_minutes or 0),
        "fallback_hours": rule.fallback_hours,
        "action": rule.action,
        "target_user_id": rule.target_user_id,
        "target_group_id": rule.target_group_id,
        "message": rule.message or "",
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
        "updated_at": rule.updated_at.isoformat() if rule.updated_at else None,
    }


def _validate(
    *,
    name: str | None,
    trigger_type: str | None,
    offset_minutes: int | None,
    fallback_hours: int | None,
    action: str | None,
    target_user_id: int | None,
    target_group_id: int | None,
) -> None:
    if name is not None and not name.strip():
        raise ValueError("Escalation rule name cannot be empty")
    if trigger_type is not None and trigger_type not in VALID_TRIGGERS:
        raise ValueError(f"trigger_type must be one of: {', '.join(VALID_TRIGGERS)}")
    if action is not None and action not in VALID_ACTIONS:
        raise ValueError(f"action must be one of: {', '.join(VALID_ACTIONS)}")
    if offset_minutes is not None and int(offset_minutes) < 0:
        raise ValueError("offset_minutes cannot be negative")
    if fallback_hours is not None and int(fallback_hours) <= 0:
        raise ValueError("fallback_hours must be a positive integer")
    if action == "reassign" and not target_user_id and not target_group_id:
        raise ValueError("reassign action requires target_user_id or target_group_id")


async def _validate_references(
    db: AsyncSession,
    *,
    tenant_id: int | None,
    workflow_id: int | None,
    target_user_id: int | None,
    target_group_id: int | None,
) -> None:
    if workflow_id is not None:
        wf = await db.get(Workflow, workflow_id)
        if wf is None:
            raise ValueError("Workflow not found")
        if tenant_id is not None and wf.tenant_id is not None and wf.tenant_id != tenant_id:
            raise ValueError("Workflow belongs to another tenant")
    if target_user_id is not None:
        user = await db.get(User, target_user_id)
        if user is None or not user.is_active:
            raise ValueError("Target user not found or inactive")
    if target_group_id is not None:
        group = await db.get(Group, target_group_id)
        if group is None or not group.is_active:
            raise ValueError("Target group not found or inactive")


async def list_rules(
    db: AsyncSession, tenant_id: int | None = None
) -> list[TaskEscalationRule]:
    stmt = select(TaskEscalationRule)
    if tenant_id is not None:
        stmt = stmt.where(TaskEscalationRule.tenant_id == tenant_id)
    else:
        stmt = stmt.where(TaskEscalationRule.tenant_id.is_(None))
    stmt = stmt.order_by(TaskEscalationRule.id.asc())
    return list((await db.execute(stmt)).scalars().all())


async def get_rule(
    db: AsyncSession, rule_id: int, tenant_id: int | None = None
) -> TaskEscalationRule:
    rule = await db.get(TaskEscalationRule, rule_id)
    if rule is None or (tenant_id is not None and rule.tenant_id != tenant_id):
        raise ValueError("Escalation rule not found")
    if tenant_id is None and rule is not None and rule.tenant_id is not None:
        raise ValueError("Escalation rule not found")
    return rule


async def create_rule(
    db: AsyncSession,
    *,
    tenant_id: int | None = None,
    name: str,
    description: str = "",
    enabled: bool = True,
    workflow_id: int | None = None,
    trigger_type: str = "before_due",
    offset_minutes: int = 0,
    fallback_hours: int | None = None,
    action: str = "remind",
    target_user_id: int | None = None,
    target_group_id: int | None = None,
    message: str = "",
) -> TaskEscalationRule:
    _validate(
        name=name,
        trigger_type=trigger_type,
        offset_minutes=offset_minutes,
        fallback_hours=fallback_hours,
        action=action,
        target_user_id=target_user_id,
        target_group_id=target_group_id,
    )
    await _validate_references(
        db,
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        target_user_id=target_user_id,
        target_group_id=target_group_id,
    )
    rule = TaskEscalationRule(
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        name=name.strip(),
        description=description or "",
        enabled=bool(enabled),
        trigger_type=trigger_type,
        offset_minutes=int(offset_minutes or 0),
        fallback_hours=fallback_hours,
        action=action,
        target_user_id=target_user_id,
        target_group_id=target_group_id,
        message=message or "",
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return rule


async def update_rule(
    db: AsyncSession,
    rule_id: int,
    tenant_id: int | None = None,
    **changes: Any,
) -> TaskEscalationRule:
    rule = await get_rule(db, rule_id, tenant_id)
    merged = {
        "name": changes.get("name", rule.name),
        "trigger_type": changes.get("trigger_type", rule.trigger_type),
        "offset_minutes": changes.get("offset_minutes", rule.offset_minutes),
        "fallback_hours": changes.get("fallback_hours", rule.fallback_hours),
        "action": changes.get("action", rule.action),
        "target_user_id": changes.get("target_user_id", rule.target_user_id),
        "target_group_id": changes.get("target_group_id", rule.target_group_id),
    }
    _validate(**merged)
    workflow_id = changes.get("workflow_id", rule.workflow_id)
    await _validate_references(
        db,
        tenant_id=tenant_id if tenant_id is not None else rule.tenant_id,
        workflow_id=workflow_id,
        target_user_id=merged["target_user_id"],
        target_group_id=merged["target_group_id"],
    )
    if changes.get("name") is not None:
        rule.name = changes["name"].strip()
    if "description" in changes and changes["description"] is not None:
        rule.description = changes["description"]
    if changes.get("enabled") is not None:
        rule.enabled = bool(changes["enabled"])
    if "workflow_id" in changes:
        rule.workflow_id = changes["workflow_id"]
    rule.trigger_type = merged["trigger_type"]
    rule.offset_minutes = int(merged["offset_minutes"] or 0)
    rule.fallback_hours = merged["fallback_hours"]
    rule.action = merged["action"]
    rule.target_user_id = merged["target_user_id"]
    rule.target_group_id = merged["target_group_id"]
    if "message" in changes and changes["message"] is not None:
        rule.message = changes["message"]
    await db.commit()
    await db.refresh(rule)
    return rule


async def delete_rule(
    db: AsyncSession, rule_id: int, tenant_id: int | None = None
) -> None:
    rule = await get_rule(db, rule_id, tenant_id)
    await db.delete(rule)
    await db.commit()


def _task_deadline(task: Task, rule: TaskEscalationRule) -> datetime | None:
    custom = task.custom_data or {}
    created = _aware(task.created_at)
    due = None
    if task.ola_closure_target_hours is not None and created is not None:
        due = created + timedelta(hours=task.ola_closure_target_hours)
    else:
        raw = custom.get("expires_at") or custom.get("due_at")
        if isinstance(raw, str) and raw.strip():
            try:
                due = _aware(datetime.fromisoformat(raw.strip()))
            except ValueError:
                due = None
    if due is None and rule.fallback_hours and created is not None:
        due = created + timedelta(hours=int(rule.fallback_hours))
    return due


def _trigger_time(due: datetime, rule: TaskEscalationRule) -> datetime:
    offset = timedelta(minutes=max(0, int(rule.offset_minutes or 0)))
    if rule.trigger_type == "before_due":
        return due - offset
    if rule.trigger_type == "after_due":
        return due + offset
    return due + offset


async def _notify(
    db: AsyncSession,
    task: Task,
    user_id: int,
    *,
    type: str,
    title: str,
    message: str,
) -> None:
    if not user_id:
        return
    try:
        await create_notification(
            db,
            user_id=user_id,
            title=title,
            message=message,
            type=type,
            related_entity_type="task",
            related_entity_id=task.id,
            tenant_id=task.tenant_id,
        )
    except Exception:
        logger.exception("Failed to notify user %s about task %s rule", user_id, task.id)


async def _active_group_member_ids(db: AsyncSession, group_id: int) -> list[int]:
    rows = (
        await db.execute(
            select(User.id)
            .join(user_groups, User.id == user_groups.c.user_id)
            .where(user_groups.c.group_id == group_id, User.is_active.is_(True))
        )
    ).scalars().all()
    return list(rows)


async def _manager_ids(db: AsyncSession, task: Task, rule: TaskEscalationRule) -> list[int]:
    if rule.target_user_id:
        user = await db.get(User, rule.target_user_id)
        if user is not None and user.is_active:
            return [rule.target_user_id]
    if task.assigned_to_user_id:
        assignee = await db.get(User, task.assigned_to_user_id)
        manager_id = ((assignee.custom_data or {}) if assignee else {}).get("manager_id")
        if isinstance(manager_id, int):
            manager = await db.get(User, manager_id)
            if manager is not None and manager.is_active:
                return [manager_id]
    if task.assigned_group_id:
        group = await db.get(Group, task.assigned_group_id)
        manager_id = ((group.custom_data or {}) if group else {}).get("manager_user_id")
        if isinstance(manager_id, int):
            manager = await db.get(User, manager_id)
            if manager is not None and manager.is_active:
                return [manager_id]
    admin_ids = (
        await db.execute(
            select(User.id).where(User.role == "admin", User.is_active.is_(True))
        )
    ).scalars().all()
    return list(admin_ids)


async def _apply_action(
    db: AsyncSession,
    task: Task,
    rule: TaskEscalationRule,
    now: datetime,
) -> int | None:
    """Apply one rule action to a task. Returns a run id to resume, if any."""
    custom = dict(task.custom_data or {})
    note = rule.message or f"Escalation rule '{rule.name}' fired"
    if rule.action == "remind":
        recipients: set[int] = set()
        if task.assigned_to_user_id:
            recipients.add(task.assigned_to_user_id)
        elif task.assigned_group_id:
            recipients.update(await _active_group_member_ids(db, task.assigned_group_id))
        for uid in recipients:
            await _notify(
                db,
                task,
                uid,
                type="task_reminder",
                title=f"Task reminder: {task.title}",
                message=note,
            )
        return None

    if rule.action == "reassign":
        old_user = task.assigned_to_user_id
        old_group = task.assigned_group_id
        if rule.target_user_id:
            task.assigned_to_user_id = rule.target_user_id
        if rule.target_group_id:
            task.assigned_group_id = rule.target_group_id
        task.escalation_level = (task.escalation_level or 0) + 1
        task.escalated_at = task.escalated_at or now
        history = list(custom.get("reassignments") or [])
        history.append({
            "rule_id": rule.id,
            "at": now.isoformat(),
            "from_user_id": old_user,
            "from_group_id": old_group,
            "to_user_id": task.assigned_to_user_id,
            "to_group_id": task.assigned_group_id,
        })
        custom["reassignments"] = history[-20:]
        task.custom_data = custom
        if task.assigned_to_user_id and task.assigned_to_user_id != old_user:
            await _notify(
                db,
                task,
                task.assigned_to_user_id,
                type="task_assigned",
                title=f"Task reassigned: {task.title}",
                message=note,
            )
        return None

    if rule.action == "escalate_manager":
        for uid in await _manager_ids(db, task, rule):
            await _notify(
                db,
                task,
                uid,
                type="task_escalated",
                title=f"Task escalated: {task.title}",
                message=note,
            )
        task.escalation_level = (task.escalation_level or 0) + 1
        task.escalated_at = task.escalated_at or now
        return None

    # auto_approve / auto_deny: complete the task with a decision and resume.
    approved = rule.action == "auto_approve"
    task.status = "completed"
    task.completed_at = now
    task.result_data = {
        **(task.result_data or {}),
        "approved": approved,
        "decision": "approved" if approved else "denied",
        "auto_action": rule.action,
        "rule_id": rule.id,
        "rule_name": rule.name,
    }
    task.escalation_level = (task.escalation_level or 0) + 1
    task.escalated_at = task.escalated_at or now
    if task.assigned_to_user_id:
        await _notify(
            db,
            task,
            task.assigned_to_user_id,
            type="task_escalated",
            title=f"Task auto-{ 'approved' if approved else 'denied' }: {task.title}",
            message=note,
        )
    return task.workflow_run_id


async def process_escalation_rules(
    db: AsyncSession, now: datetime | None = None
) -> dict[str, int]:
    """Evaluate all enabled rules against active tasks. Returns action counts."""
    current = _aware(now) or datetime.now(UTC)
    summary = {
        "reminded": 0,
        "reassigned": 0,
        "escalated": 0,
        "approved": 0,
        "denied": 0,
        "total": 0,
    }
    rules = list(
        (
            await db.execute(
                select(TaskEscalationRule)
                .where(TaskEscalationRule.enabled.is_(True))
                .order_by(TaskEscalationRule.id.asc())
            )
        ).scalars().all()
    )
    if not rules:
        return summary
    tasks = list(
        (
            await db.execute(
                select(Task).where(
                    Task.is_active.is_(True),
                    Task.status.in_(ACTIVE_TASK_STATUSES),
                )
            )
        ).scalars().all()
    )
    if not tasks:
        return summary
    run_ids = {t.workflow_run_id for t in tasks if t.workflow_run_id}
    run_workflows: dict[int, int | None] = {}
    if run_ids:
        rows = (
            await db.execute(
                select(WorkflowRun.id, WorkflowRun.workflow_id).where(
                    WorkflowRun.id.in_(run_ids)
                )
            )
        ).all()
        run_workflows = {row[0]: row[1] for row in rows}
    resume_run_ids: list[int] = []
    changed = False
    for task in tasks:
        custom = dict(task.custom_data or {})
        fired = dict(custom.get("escalation_rule_runs") or {})
        wf_id = run_workflows.get(task.workflow_run_id) if task.workflow_run_id else None
        task_changed = False
        for rule in rules:
            if str(rule.id) in fired:
                continue
            if rule.tenant_id is not None and rule.tenant_id != task.tenant_id:
                continue
            if rule.workflow_id is not None and rule.workflow_id != wf_id:
                continue
            due = _task_deadline(task, rule)
            if due is None or current < _trigger_time(due, rule):
                continue
            resume_id = await _apply_action(db, task, rule, current)
            # Re-read custom_data: actions such as reassign write their own log.
            custom = dict(task.custom_data or {})
            fired = dict(custom.get("escalation_rule_runs") or fired)
            fired[str(rule.id)] = current.isoformat()
            custom["escalation_rule_runs"] = fired
            if rule.action == "remind":
                summary["reminded"] += 1
            elif rule.action == "reassign":
                summary["reassigned"] += 1
            elif rule.action == "escalate_manager":
                summary["escalated"] += 1
            elif rule.action == "auto_approve":
                summary["approved"] += 1
            elif rule.action == "auto_deny":
                summary["denied"] += 1
            summary["total"] += 1
            task_changed = True
            if resume_id:
                resume_run_ids.append(resume_id)
            if task.status == "completed":
                break
        if task_changed:
            custom["escalation_rule_runs"] = fired
            task.custom_data = custom
            task.updated_at = current
            changed = True
    if changed:
        await db.commit()
    if resume_run_ids:
        from app.services.workflow_engine import workflow_engine

        for run_id in dict.fromkeys(resume_run_ids):
            try:
                await workflow_engine.resume_workflow(run_id)
            except Exception:
                logger.exception("Failed to resume workflow run %s after auto decision", run_id)
    if summary["total"]:
        logger.info(
            "Task escalation rules: %s reminded, %s reassigned, %s escalated, "
            "%s approved, %s denied",
            summary["reminded"],
            summary["reassigned"],
            summary["escalated"],
            summary["approved"],
            summary["denied"],
        )
    return summary
