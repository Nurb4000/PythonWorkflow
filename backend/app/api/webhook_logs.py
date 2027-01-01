"""Admin API for the persistent webhook execution log (M4).

All endpoints are admin-only: log rows can contain internal endpoints, IP
addresses and redacted payloads, so they are not exposed to regular users.
Payloads are returned only by the detail endpoint to keep list queries small.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, page_envelope, paginate_sequence
from app.models.auth import User
from app.models.schemas import Workflow
from app.models.webhook_log import WebhookLog
from app.services import webhook_log_service as webhook_logs
from app.services import webhook_ops_service as webhook_ops
from app.services.tenant_scoping import get_active_tenant_id, resolve_tenant_id

router = APIRouter()


class RetryPolicyUpdate(BaseModel):
    """Per-endpoint retry/backoff policy. Omitted fields use the defaults."""

    endpoint: str
    max_retries: Optional[int] = None
    base_delay: Optional[float] = None
    max_delay: Optional[float] = None
    timeout: Optional[float] = None


class RedactionConfigUpdate(BaseModel):
    """Payload redaction controls. Only provided fields are changed."""

    redact_fields: Optional[object] = None  # comma-separated string or list of names
    payload_chars: Optional[object] = None
    store_payloads: Optional[object] = None


class InboundWebhookTestRequest(BaseModel):
    """Sample payload for an admin test delivery to an inbound webhook."""

    payload: dict = Field(default_factory=dict)


class InboundWebhookSecretUpdate(BaseModel):
    """Optional explicit per-workflow webhook secret. Omit to generate one."""

    secret: Optional[str] = Field(None, min_length=8, max_length=500)


def _effective_tenant_id(current_user: User) -> Optional[int]:
    """Active tenant for this request, falling back to the user's default tenant."""
    active = get_active_tenant_id()
    return active if active is not None else resolve_tenant_id(current_user)


def _scoped(stmt, tenant_id: Optional[int]):
    """Restrict logs to the caller's tenant plus platform-level (null-tenant) rows."""
    if tenant_id is None:
        return stmt
    return stmt.where(
        or_(WebhookLog.tenant_id == tenant_id, WebhookLog.tenant_id.is_(None))
    )


@router.get("/webhook-logs")
async def list_webhook_logs(
    direction: Optional[str] = Query(None, description="incoming | outgoing"),
    event_type: Optional[str] = None,
    status: Optional[str] = None,
    success: Optional[bool] = None,
    workflow_id: Optional[int] = None,
    run_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    q: Optional[str] = Query(None, description="Search endpoint, detail or idempotency key"),
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """List webhook events, newest first, with optional filters (admin only)."""
    stmt = _scoped(select(WebhookLog), _effective_tenant_id(current_user))
    if direction:
        stmt = stmt.where(WebhookLog.direction == direction)
    if event_type:
        stmt = stmt.where(WebhookLog.event_type == event_type)
    if status:
        stmt = stmt.where(WebhookLog.status == status)
    if success is not None:
        stmt = stmt.where(WebhookLog.success.is_(success))
    if workflow_id is not None:
        stmt = stmt.where(WebhookLog.workflow_id == workflow_id)
    if run_id is not None:
        stmt = stmt.where(WebhookLog.run_id == run_id)
    if idempotency_key:
        stmt = stmt.where(WebhookLog.idempotency_key == idempotency_key)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                WebhookLog.endpoint.ilike(term),
                WebhookLog.detail.ilike(term),
                WebhookLog.idempotency_key.ilike(term),
            )
        )
    if since:
        stmt = stmt.where(WebhookLog.created_at >= since)
    if until:
        stmt = stmt.where(WebhookLog.created_at <= until)

    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        await db.execute(
            stmt.order_by(WebhookLog.created_at.desc(), WebhookLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    return page_envelope(
        [webhook_logs.serialize_log(row) for row in rows],
        total,
        page,
        page_size,
    )


@router.get("/webhook-logs/stats")
async def webhook_log_stats(
    hours: int = Query(24, ge=1, le=720),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Summary counters for the dashboard over the last ``hours``."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    tenant_id = _effective_tenant_id(current_user)
    scoped = _scoped(
        select(WebhookLog).where(WebhookLog.created_at >= cutoff),
        tenant_id,
    ).subquery()
    grouped = (
        await db.execute(
            select(scoped.c.direction, scoped.c.success, func.count())
            .group_by(scoped.c.direction, scoped.c.success)
        )
    ).all()
    stats = {
        "window_hours": hours,
        "total": 0,
        "incoming": 0,
        "outgoing": 0,
        "success": 0,
        "failed": 0,
    }
    for direction, success, count in grouped:
        stats["total"] += count
        stats[direction] = stats.get(direction, 0) + count
        stats["success" if success else "failed"] += count

    stats["retries"] = (
        await db.execute(
            select(func.count())
            .select_from(scoped)
            .where(scoped.c.will_retry.is_(True))
        )
    ).scalar_one()
    avg_duration = (
        await db.execute(
            select(func.avg(scoped.c.duration_ms)).where(
                scoped.c.duration_ms.is_not(None)
            )
        )
    ).scalar()
    stats["avg_duration_ms"] = round(avg_duration) if avg_duration is not None else None
    # N14: current unresolved dead-letter count (all time, not just the window).
    stats["dead_letter"] = await webhook_ops.dead_letter_count(db, tenant_id)
    return stats


# ------------------------------------------------------------------
# N14: dead-letter view, retry policies and payload redaction controls.
# Static paths MUST be declared before /webhook-logs/{log_id} so FastAPI does
# not parse "dead-letter", "retry-policies" or "redaction" as an integer id.
# ------------------------------------------------------------------

@router.get("/webhook-logs/dead-letter")
async def list_dead_letter_webhooks(
    event_type: Optional[str] = None,
    q: Optional[str] = Query(None, description="Search endpoint, detail or idempotency key"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """List failed outgoing deliveries that are not retried, succeeded or discarded.

    One entry per delivery (the latest attempt for its idempotency key). An entry
    leaves the view after a successful replay or after it is discarded.
    """
    result = await webhook_ops.list_dead_letter(
        db,
        _effective_tenant_id(current_user),
        event_type=event_type,
        q=q,
        page=page,
        page_size=page_size,
    )
    return page_envelope(result.get("items", []), result.get("total", 0), page, page_size)


@router.get("/webhook-logs/retry-policies")
async def get_webhook_retry_policies(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """List per-endpoint retry/backoff policies and the defaults."""
    return await webhook_ops.list_retry_policies(db)


@router.put("/webhook-logs/retry-policies")
async def put_webhook_retry_policy(
    body: RetryPolicyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Create or replace the retry/backoff policy for one endpoint URL.

    The policy is stored under the sanitized endpoint URL (no query/tokens), so
    a Slack/webhook URL secret is never persisted in the policy list.
    """
    data = {k: v for k, v in body.model_dump().items() if k != "endpoint" and v is not None}
    try:
        saved = await webhook_ops.set_retry_policy(db, body.endpoint, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"message": "Webhook retry policy saved", **saved}


@router.delete("/webhook-logs/retry-policies")
async def delete_webhook_retry_policy(
    endpoint: str = Query(..., description="Endpoint URL (or its sanitized key)"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Delete the retry policy for one endpoint (falls back to defaults)."""
    deleted = await webhook_ops.delete_retry_policy(db, endpoint)
    if not deleted:
        raise HTTPException(status_code=404, detail="Retry policy not found")
    return {"deleted": True, "endpoint": webhook_ops.policy_key_for_url(endpoint) or endpoint}


@router.get("/webhook-logs/redaction")
async def get_webhook_redaction(
    current_user: User = Depends(get_current_admin),
):
    """Show effective payload redaction settings plus the environment defaults."""
    return webhook_ops.get_redaction_settings()


@router.put("/webhook-logs/redaction")
async def put_webhook_redaction(
    body: RedactionConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Update payload redaction controls (extra sensitive fields, size cap,
    whether payloads are stored at all)."""
    data = body.model_dump(exclude_none=True)
    try:
        effective = await webhook_ops.set_redaction_config(db, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"message": "Webhook redaction settings updated", "effective": effective}


@router.get("/inbound-webhooks")
async def list_inbound_webhooks(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """List active workflows in the caller tenant with their inbound webhook URL."""
    tenant_id = _effective_tenant_id(current_user)
    stmt = select(Workflow).where(Workflow.is_active.is_(True)).order_by(Workflow.name)
    if tenant_id is not None:
        stmt = stmt.where(
            or_(Workflow.tenant_id == tenant_id, Workflow.tenant_id.is_(None))
        )
    result = await db.execute(stmt)
    workflows = result.scalars().all()
    items = [
        {
            "id": workflow.id,
            "name": workflow.name,
            "description": workflow.description or "",
            "endpoint": f"/api/webhook/{workflow.id}",
            "has_workflow_secret": bool(workflow.webhook_secret),
            "secret_source": (
                "workflow" if workflow.webhook_secret
                else ("shared" if settings.webhook_secret else "none")
            ),
        }
        for workflow in workflows
    ]
    result = paginate_sequence(items, page, page_size)
    result["webhook_secret_configured"] = bool(settings.webhook_secret)
    return result


def _inbound_workflow_query(workflow_id: int, tenant_id: Optional[int]):
    """Tenant-scoped lookup of one workflow for inbound webhook admin actions."""
    stmt = select(Workflow).where(Workflow.id == workflow_id)
    if tenant_id is not None:
        stmt = stmt.where(
            or_(Workflow.tenant_id == tenant_id, Workflow.tenant_id.is_(None))
        )
    return stmt


@router.post("/inbound-webhooks/{workflow_id}/secret")
async def set_inbound_webhook_secret(
    workflow_id: int,
    data: InboundWebhookSecretUpdate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Set or rotate the per-workflow inbound webhook secret (admin only).

    The plaintext secret is returned once. When ``secret`` is omitted a random
    value is generated. Inbound calls for this workflow must then send this
    value in ``X-Webhook-Secret`` instead of the shared secret.
    """
    import secrets as _secrets

    from app.utils.secret_encryption import encrypt_secret

    tenant_id = _effective_tenant_id(current_user)
    workflow = (
        await db.execute(_inbound_workflow_query(workflow_id, tenant_id))
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    plaintext = (data.secret or "").strip() or _secrets.token_urlsafe(32)
    workflow.webhook_secret = encrypt_secret(plaintext)
    await db.commit()
    await db.refresh(workflow)
    return {
        "message": "Workflow webhook secret saved",
        "workflow_id": workflow.id,
        "secret": plaintext,
        "source": "workflow",
    }


@router.delete("/inbound-webhooks/{workflow_id}/secret")
async def clear_inbound_webhook_secret(
    workflow_id: int,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Remove the per-workflow secret so the shared secret applies again."""
    tenant_id = _effective_tenant_id(current_user)
    workflow = (
        await db.execute(_inbound_workflow_query(workflow_id, tenant_id))
    ).scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    workflow.webhook_secret = None
    await db.commit()
    return {
        "message": "Workflow webhook secret cleared",
        "workflow_id": workflow.id,
        "source": "shared" if settings.webhook_secret else "none",
    }


@router.post("/inbound-webhooks/{workflow_id}/test")
async def test_inbound_webhook(
    workflow_id: int,
    data: InboundWebhookTestRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Send a sample payload through the real inbound webhook trigger path.

    The caller must be an admin of the workflow's tenant. The configured shared
    webhook secret is used for this internal test only and is never returned.
    """
    tenant_id = _effective_tenant_id(current_user)
    stmt = select(Workflow).where(Workflow.id == workflow_id)
    if tenant_id is not None:
        stmt = stmt.where(
            or_(Workflow.tenant_id == tenant_id, Workflow.tenant_id.is_(None))
        )
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not workflow.is_active:
        raise HTTPException(status_code=400, detail="Workflow is inactive")
    from app.api.webhooks import webhook_trigger, workflow_webhook_secret

    effective_secret = workflow_webhook_secret(workflow) or settings.webhook_secret
    if not effective_secret:
        raise HTTPException(
            status_code=400,
            detail=(
                "Webhook secret not configured; set WEBHOOK_SECRET, set a workflow "
                "secret, or rotate the signing secret first"
            ),
        )

    trigger_result = await webhook_trigger(
        workflow_id=workflow_id,
        payload=data.payload,
        x_webhook_secret=effective_secret,
        x_forwarded_for="admin-test",
        x_idempotency_key=None,
        request=None,
        db=db,
    )
    return {"message": "Test webhook delivered", **trigger_result}


@router.get("/webhook-logs/{log_id}")
async def get_webhook_log(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Full detail for one webhook event, including its redacted payload."""
    stmt = _scoped(select(WebhookLog), _effective_tenant_id(current_user)).where(
        WebhookLog.id == log_id
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook log not found")
    return webhook_logs.serialize_log(row, include_payload=True)


@router.post("/webhook-logs/{log_id}/retry")
async def retry_webhook_log(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Re-deliver one stored *failed* outgoing webhook (admin only, tenant-scoped).

    Replays the delivery from the row's stored payload + idempotency key (so a
    receiver that already processed it but lost the ack is not double-charged) and
    writes a fresh log row continuing the attempt chain. Incoming events, already
    successful deliveries, and rows with no stored URL are rejected with 400.
    """
    tenant_id = _effective_tenant_id(current_user)
    row = (
        await db.execute(
            _scoped(select(WebhookLog), tenant_id).where(WebhookLog.id == log_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook log not found")
    if row.direction != webhook_logs.DIRECTION_OUTGOING:
        raise HTTPException(
            status_code=400, detail="Only outgoing deliveries can be retried"
        )
    if row.success:
        raise HTTPException(status_code=400, detail="Delivery already succeeded")
    if not row.retry_url:
        raise HTTPException(status_code=400, detail="No stored URL to replay")
    if row.request_payload is None:
        raise HTTPException(
            status_code=400,
            detail="No stored payload to replay (payload storage is disabled)",
        )

    result = await webhook_logs.retry_outgoing_delivery(row)
    return {
        "retried_log_id": log_id,
        "success": result["success"],
        "status_code": result["status_code"],
        "attempt": result["attempt"],
        "idempotency_key": result["idempotency_key"],
        "new_log_ids": result["new_log_ids"],
        "detail": result["detail"],
    }


@router.post("/webhook-logs/{log_id}/discard")
async def discard_webhook_log(
    log_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Acknowledge a dead-letter entry so it leaves the dead-letter view.

    The audit row is kept (no history is deleted). A later successful replay or
    a new manual retry still creates new rows as usual.
    """
    tenant_id = _effective_tenant_id(current_user)
    row = (
        await db.execute(
            _scoped(select(WebhookLog), tenant_id).where(WebhookLog.id == log_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook log not found")
    if row.direction != webhook_logs.DIRECTION_OUTGOING:
        raise HTTPException(status_code=400, detail="Only outgoing deliveries can be discarded")
    if row.success:
        raise HTTPException(status_code=400, detail="Delivery already succeeded")
    row.discarded = True
    await db.commit()
    return {"id": log_id, "discarded": True}


@router.delete("/webhook-logs")
async def cleanup_webhook_logs(
    older_than_days: int = Query(30, ge=0, le=3650),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin),
):
    """Delete log rows older than ``older_than_days`` (admin only)."""
    deleted = await webhook_logs.prune_webhook_logs(
        older_than_days, tenant_id=_effective_tenant_id(current_user)
    )
    return {"deleted": deleted, "older_than_days": older_than_days}
