"""Operational alerts for dead-letter webhooks and failed scheduled jobs.

Alerts create in-app notifications for active tenant admins and dispatch an
external notification through every configured channel (email, Slack, Teams,
signed webhook). External delivery is best-effort and never raises.

The external alert context carries ``_skip_dead_letter_alert`` so a failure of
the alert webhook itself does not trigger another dead-letter alert (loop guard).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.models.auth import User
from app.services.notification_channels import NotificationType
from app.services.notification_service import create_notification, notify_admins

logger = logging.getLogger(__name__)

SKIP_DEAD_LETTER_ALERT_KEY = "_skip_dead_letter_alert"


async def _active_admin_ids(db: AsyncSession, tenant_id: Optional[int]) -> list[int]:
    stmt = select(User.id).where(User.role == "admin", User.is_active.is_(True))
    if tenant_id is not None:
        stmt = stmt.where(User.tenant_id == tenant_id)
    else:
        stmt = stmt.where(User.tenant_id.is_(None))
    return [int(uid) for uid in (await db.execute(stmt)).scalars().all()]


async def _notify_admins_in_app(
    db: AsyncSession,
    *,
    tenant_id: Optional[int],
    type: str,
    title: str,
    message: str,
    related_entity_type: str,
    related_entity_id: int,
) -> list[int]:
    created: list[int] = []
    for user_id in sorted(await _active_admin_ids(db, tenant_id)):
        await create_notification(
            db,
            user_id=user_id,
            title=title[:255],
            message=message[:2000],
            type=type,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            tenant_id=tenant_id,
        )
        created.append(user_id)
    return created


async def alert_webhook_dead_letter(row_id: int) -> Dict[str, Any]:
    """Alert admins when an outgoing webhook delivery reaches dead-letter.

    Alerts once per idempotency key: a later final failure for the same key
    (for example a failed manual replay) does not create another alert.
    Returns a summary dict; never raises to the caller.
    """
    from app.models.webhook_log import WebhookLog

    try:
        async with async_session_factory() as db:
            row = await db.get(WebhookLog, row_id)
            if row is None:
                return {"skipped": "missing"}
            if (
                row.direction != "outgoing"
                or row.success
                or row.will_retry
                or getattr(row, "discarded", False)
                or not row.idempotency_key
            ):
                return {"skipped": "not-dead-letter"}
            earlier = (
                await db.execute(
                    select(WebhookLog.id)
                    .where(
                        WebhookLog.id < row.id,
                        WebhookLog.direction == "outgoing",
                        WebhookLog.idempotency_key == row.idempotency_key,
                        WebhookLog.success.is_(False),
                        WebhookLog.will_retry.is_(False),
                    )
                    .limit(1)
                )
            ).first()
            if earlier is not None:
                return {"skipped": "duplicate"}

            title = f"Webhook delivery dead-letter: {row.event_type or 'webhook'}"
            message = (
                f"Delivery to {row.endpoint or 'unknown endpoint'} failed after "
                f"{row.max_attempts} attempt(s). {row.detail or ''}".strip()
            )
            recipients = await _notify_admins_in_app(
                db,
                tenant_id=row.tenant_id,
                type=NotificationType.WEBHOOK_DEAD_LETTER.value,
                title=title,
                message=message,
                related_entity_type="webhook_log",
                related_entity_id=row.id,
            )
            await db.commit()
            results = await notify_admins(
                NotificationType.WEBHOOK_DEAD_LETTER.value,
                title,
                message,
                context={
                    "webhook_log_id": row.id,
                    "event_type": row.event_type,
                    "endpoint": row.endpoint,
                    "tenant_id": row.tenant_id,
                    SKIP_DEAD_LETTER_ALERT_KEY: True,
                },
            )
            return {"in_app": len(recipients), "channels": results}
    except Exception:
        logger.exception("Could not send dead-letter webhook alert for log %s", row_id)
        return {"error": "alert-failed"}


async def alert_schedule_failed(
    db: AsyncSession,
    *,
    schedule_id: int,
    message: str,
    schedule_name: Optional[str] = None,
    workflow_id: Optional[int] = None,
    tenant_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Alert admins when a scheduled job fails before it can start a run."""
    title = f"Scheduled job failed: {schedule_name or f'Schedule #{schedule_id}'}"
    body = message or "The scheduled job failed."
    recipients = await _notify_admins_in_app(
        db,
        tenant_id=tenant_id,
        type=NotificationType.SCHEDULE_FAILED.value,
        title=title,
        message=body,
        related_entity_type="schedule",
        related_entity_id=schedule_id,
    )
    await db.commit()
    results = await notify_admins(
        NotificationType.SCHEDULE_FAILED.value,
        title,
        body,
        context={
            "schedule_id": schedule_id,
            "workflow_id": workflow_id,
            "tenant_id": tenant_id,
            "error": body,
            SKIP_DEAD_LETTER_ALERT_KEY: True,
        },
    )
    return {"in_app": len(recipients), "channels": results}
