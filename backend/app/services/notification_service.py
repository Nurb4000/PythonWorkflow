"""Helpers for creating and querying in-app notifications (Feature-Plan §2.3).

A notification is a single-user, read/unread-tracked message about an event that
matters to that user (task assignment, SLA breach, workflow completion/failure,
...). Creation flushes rather than commits so the row is owned by the caller's
transaction -- e.g. a task-assignment notification commits alongside the task it
describes and rolls back with it.
"""
import json
import logging
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.schemas import Notification
from app.services.notification_channels import (
    DEFAULT_ROUTING,
    NotificationTarget,
    notification_dispatcher,
)

logger = logging.getLogger(__name__)

# system_settings key holding the JSON notification-type -> [channel types] routing.
ROUTING_SETTING_KEY = "notification_channel_routing"


async def create_notification(
    db: AsyncSession,
    user_id: int,
    title: str,
    message: str = "",
    type: str = "info",
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[int] = None,
    tenant_id: Optional[int] = None,
) -> Notification:
    """Create and flush a notification for ``user_id`` in the current transaction."""
    notification = Notification(
        user_id=user_id,
        tenant_id=tenant_id,
        title=title,
        message=message,
        type=type,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
    )
    db.add(notification)
    await db.flush()
    return notification


async def unread_count(db: AsyncSession, user_id: int) -> int:
    """Number of unread notifications owned by ``user_id`` (for the navbar badge)."""
    stmt = select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id,
        Notification.is_read.is_(False),
    )
    return (await db.execute(stmt)).scalar_one()


async def notify_run_failed(
    db: AsyncSession, run_id: int, message: Optional[str] = None
) -> list[Notification]:
    """Create in-app failed-run notifications for the actor, owner and admins.

    The row is flushed in the caller's transaction so it commits together with
    the failed run (or right after it). Recipients are the user who triggered
    the run, the workflow owner/creator and active admins of the run's tenant.
    External channels are not dispatched here (the engine already sends its own
    admin failure notice); this only feeds the in-app bell and inbox.
    """
    from app.models.auth import User
    from app.models.schemas import Workflow, WorkflowRun

    run = await db.get(WorkflowRun, run_id)
    if run is None:
        return []
    tenant_id = run.tenant_id
    recipient_ids: set[int] = set()

    triggered = (run.custom_data or {}).get("triggered_by_user_id")
    try:
        if triggered is not None:
            recipient_ids.add(int(triggered))
    except (TypeError, ValueError):
        pass

    if run.workflow_id is not None:
        workflow = await db.get(Workflow, run.workflow_id)
        if workflow is not None:
            for uid in (workflow.owner_user_id, workflow.created_by):
                if uid is not None:
                    recipient_ids.add(int(uid))

    admin_stmt = select(User.id).where(
        User.role == "admin", User.is_active.is_(True)
    )
    if tenant_id is not None:
        admin_stmt = admin_stmt.where(User.tenant_id == tenant_id)
    else:
        admin_stmt = admin_stmt.where(User.tenant_id.is_(None))
    recipient_ids.update((await db.execute(admin_stmt)).scalars().all())

    if not recipient_ids:
        return []
    active_rows = (
        await db.execute(
            select(User.id).where(
                User.id.in_(recipient_ids), User.is_active.is_(True)
            )
        )
    ).scalars().all()

    title = f"Workflow run #{run.id} failed"
    body = message or run.error_message or "The workflow run failed."
    workflow_name = run.workflow_name or ""
    if workflow_name:
        body = f'Workflow "{workflow_name}" failed: {body}'
    body = body[:2000]

    created: list[Notification] = []
    for user_id in sorted(set(active_rows)):
        created.append(
            await create_notification(
                db,
                user_id=int(user_id),
                title=title,
                message=body,
                type="workflow_failed",
                related_entity_type="workflow_run",
                related_entity_id=run.id,
                tenant_id=tenant_id,
            )
        )
    return created


# ---------------------------------------------------------------------------
# G4: external-channel configuration + routing
# ---------------------------------------------------------------------------


async def load_channel_overrides() -> None:
    """Apply DB-persisted channel overrides onto runtime settings (startup only).

    Mirrors ``email_service.load_smtp_overrides``: values live in
    ``system_settings`` so admins can configure channels from the UI and survive
    restarts. Missing keys fall back to whatever env/config already provided.
    """
    from app.core.database import async_session_factory
    from app.models.system_settings import SystemSetting

    keys = ("slack_webhook_url", "teams_webhook_url", "webhook_url", "webhook_secret")
    try:
        async with async_session_factory() as db:
            stmt = select(SystemSetting).where(SystemSetting.key.in_(keys))
            rows = {r.key: r.value for r in (await db.execute(stmt)).scalars().all()}
    except Exception as e:  # never block startup on config loading
        logger.error("Could not load notification channel overrides: %s", e)
        return

    def _db(key: str) -> str | None:
        return rows.get(key)

    if _db("slack_webhook_url") is not None:
        settings.slack_webhook_url = _db("slack_webhook_url")
    if _db("teams_webhook_url") is not None:
        settings.teams_webhook_url = _db("teams_webhook_url")
    if _db("webhook_url") is not None:
        settings.webhook_url = _db("webhook_url")
    from app.utils.secret_encryption import get_external_secret, resolve_secret

    if (_db("webhook_secret") or get_external_secret("webhook_secret") is not None):
        # Stored encrypted at rest (findings #34); decrypt for runtime use, or use
        # the external secret backend value when configured (N13). Previously this
        # assigned the raw stored value (ciphertext after a restart).
        settings.webhook_secret = resolve_secret("webhook_secret", _db("webhook_secret"))


async def load_routing(db: AsyncSession) -> dict[str, list[str]]:
    """Routing map from ``system_settings`` (or :data:`DEFAULT_ROUTING` if unset)."""
    from app.api.system_settings import get_setting

    raw = await get_setting(db, ROUTING_SETTING_KEY, "")
    if not raw:
        return dict(DEFAULT_ROUTING)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and all(
            isinstance(k, str) and isinstance(v, list) for k, v in parsed.items()
        ):
            return parsed
    except (json.JSONDecodeError, TypeError):
        logger.warning("Invalid %s JSON; falling back to default routing", ROUTING_SETTING_KEY)
    return dict(DEFAULT_ROUTING)


async def apply_routing(db: AsyncSession) -> None:
    """Load routing from the DB and install it on the process-wide dispatcher."""
    routing = await load_routing(db)
    notification_dispatcher.routing.clear()
    notification_dispatcher.routing.update(routing)


async def notify(
    db: AsyncSession,
    user,
    type: str,
    title: str,
    message: str = "",
    *,
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[int] = None,
    context: Optional[dict] = None,
    dispatch: bool = True,
) -> tuple:
    """Create an in-app notification for ``user`` and dispatch external channels.

    Returns ``(notification, results)`` where ``results`` maps channel name ->
    list of :class:`DeliveryResult`. External delivery is best-effort; a failure
    here never raises.
    """
    notification = await create_notification(
        db,
        user_id=user.id,
        title=title,
        message=message,
        type=type,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        tenant_id=getattr(user, "tenant_id", None),
    )
    results: dict = {}
    if dispatch:
        # M4: carry the tenant on the external delivery so its execution-log row
        # can be attributed to the same tenant as the in-app notification.
        log_context = dict(context or {})
        log_context.setdefault("tenant_id", getattr(user, "tenant_id", None))
        target = NotificationTarget(
            type=type,
            title=title,
            message=message,
            recipients=[user.email] if getattr(user, "email", None) else [],
            context=log_context,
            entity_type=related_entity_type,
            entity_id=related_entity_id,
        )
        results = await notification_dispatcher.dispatch(target)
    return notification, results



async def notify_user_id(
    db: AsyncSession,
    user_id: int,
    type: str,
    title: str,
    message: str = "",
    *,
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[int] = None,
    tenant_id: Optional[int] = None,
    context: Optional[dict] = None,
    dispatch: bool = True,
) -> tuple:
    """Create an in-app notification for a user id and dispatch external channels.

    Used by task paths that only carry the recipient id. The in-app row is
    flushed in the caller's transaction; external delivery is best-effort and
    includes the user's email when the user row exists.
    """
    from app.models.auth import User

    notification = await create_notification(
        db,
        user_id=user_id,
        title=title,
        message=message,
        type=type,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        tenant_id=tenant_id,
    )
    results: dict = {}
    if dispatch:
        user = await db.get(User, user_id)
        email = getattr(user, "email", None) if user else None
        log_context = dict(context or {})
        log_context.setdefault("tenant_id", tenant_id or getattr(user, "tenant_id", None))
        target = NotificationTarget(
            type=type,
            title=title,
            message=message,
            recipients=[email] if email else [],
            context=log_context,
            entity_type=related_entity_type,
            entity_id=related_entity_id,
        )
        results = await notification_dispatcher.dispatch(target)
    return notification, results


async def notify_admins(
    type: str,
    title: str,
    message: str = "",
    *,
    context: Optional[dict] = None,
) -> dict:
    """Push an admin-facing event through every configured external channel.

    Uses ``settings.admin_notify_email`` as the recipient. Best-effort; never
    raises. Returns the channel -> results map (empty when nothing is configured).
    """
    recipients = [settings.admin_notify_email] if settings.admin_notify_email else []
    target = NotificationTarget(
        type=type, title=title, message=message, recipients=recipients, context=context or {}
    )
    return await notification_dispatcher.dispatch(target)
