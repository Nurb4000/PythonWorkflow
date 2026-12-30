"""
API endpoints for webhooks and external triggers (P2.5)
"""
import hmac
import time
from collections import OrderedDict, defaultdict
from fastapi import APIRouter, HTTPException, Header, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.core.database import get_db
from app.core.config import settings
from app.services.scheduler import scheduler_service
from app.services.auth_service import auth_service, api_token_has_permission
from app.services import webhook_log_service as webhook_logs
from app.services.tenant_scoping import member_tenant_ids
from app.models.schemas import Workflow
from app.models.auth import User
from app.api.auth import get_current_developer

router = APIRouter()


def _idempotency_cache_key(workflow_id: int, key: str) -> str:
    """Scope an idempotency key to its workflow (second review security item).

    The cache was keyed on the client-supplied header alone, so reusing a key on
    workflow B replayed workflow A's run_id without executing B.
    """
    return f"{workflow_id}:{key}"

# Simple in-memory rate limiter: max requests per source IP per window
_RATE_LIMIT_WINDOW = 60  # seconds
_RATE_LIMIT_MAX = 120    # requests per window
_rate_buckets: dict[str, list[float]] = defaultdict(list)

# FG5: Idempotency — track idempotency keys for 15 minutes
_IDEMPOTENCY_WINDOW = 900  # seconds
# Hard cap on distinct idempotency keys held at once (findings #37). The cache is keyed
# on a client-controlled header, so an attacker flooding unique X-Idempotency-Key values
# can no longer grow it without limit. 10k comfortably exceeds any single source's
# 120 req/min * 15 min budget while bounding memory and the per-request scan cost.
_IDEMPOTENCY_MAX_ENTRIES = 10_000
# OrderedDict keeps insertion order, so the oldest key is always at the front — enabling
# O(1) oldest-first eviction. Bounded size bounds both memory and the per-request scan
# cost (findings #37): a flood of attacker-controlled X-Idempotency-Key headers can no
# longer grow the cache without limit.
_idempotency_cache: "OrderedDict[str, tuple[float, int]]" = OrderedDict()


def _prune_idempotency_entries(now: float) -> None:
    """Drop expired entries, then evict oldest beyond the hard cap (findings #37).

    The cache is keyed on a client-controlled header and was only lazily pruned (and
    never evicted on overflow), so a flood of unique keys grew it without bound and
    made each scan O(N). Pruning on every access + a hard LRU cap keeps N bounded
    regardless of request pattern. Entries are inserted in monotonic-time order, so the
    front is always the oldest.
    """
    cutoff = now - _IDEMPOTENCY_WINDOW
    while _idempotency_cache and next(iter(_idempotency_cache.values()))[0] < cutoff:
        _idempotency_cache.popitem(last=False)
    while len(_idempotency_cache) > _IDEMPOTENCY_MAX_ENTRIES:
        _idempotency_cache.popitem(last=False)


def _record_idempotency(key: str, run_id: int) -> None:
    """Store a (now, run_id) entry and evict oldest beyond the hard cap (#37)."""
    _idempotency_cache[key] = (time.monotonic(), run_id)
    _idempotency_cache.move_to_end(key)  # most-recently-used goes to the back
    while len(_idempotency_cache) > _IDEMPOTENCY_MAX_ENTRIES:
        _idempotency_cache.popitem(last=False)


def _check_rate_limit(key: str) -> None:
    """Raise 429 if rate limit exceeded for the given key."""
    now = time.monotonic()
    bucket = _rate_buckets[key]
    # Prune old entries
    cutoff = now - _RATE_LIMIT_WINDOW
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    if len(bucket) >= _RATE_LIMIT_MAX:
        raise HTTPException(status_code=429, detail="Rate limit exceeded (120 req/min)")
    bucket.append(now)


async def _log_incoming(
    event_type: str,
    endpoint: str,
    *,
    source_ip: str,
    success: bool,
    status: str,
    status_code: Optional[int] = None,
    workflow_id: Optional[int] = None,
    run_id: Optional[int] = None,
    tenant_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    detail: str = "",
    payload: Optional[dict] = None,
) -> None:
    """Write one inbound invocation row (M4). Never raises to the caller."""
    await webhook_logs.log_webhook_event(
        direction=webhook_logs.DIRECTION_INCOMING,
        event_type=event_type,
        endpoint=endpoint,
        method="POST",
        source_ip=source_ip,
        success=success,
        status=status,
        status_code=status_code,
        workflow_id=workflow_id,
        run_id=run_id,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key or "",
        attempt=1,
        max_attempts=1,
        detail=detail,
        request_payload=payload,
    )


def verify_webhook_secret(x_webhook_secret: Optional[str]) -> None:
    """Verify the webhook secret.

    Fail closed (findings #30): if no secret is configured, reject the trigger
    instead of silently allowing unauthenticated workflow triggering. Previously
    an empty ``WEBHOOK_SECRET`` meant anyone who knew a ``workflow_id`` could run
    any active workflow anonymously — including ``custom_code`` steps (finding #1,
    OS command execution) or network/DB steps (exfiltration, SSRF, DoS).
    """
    if not settings.webhook_secret:
        raise HTTPException(
            status_code=401,
            detail="Webhook secret not configured; set WEBHOOK_SECRET to enable webhooks",
        )

    if not x_webhook_secret:
        raise HTTPException(status_code=401, detail="Missing webhook secret")

    if not hmac.compare_digest(x_webhook_secret, settings.webhook_secret):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")


@router.post("/webhook/{workflow_id}")
async def webhook_trigger(
    workflow_id: int,
    payload: dict,
    x_webhook_secret: Optional[str] = Header(None),
    x_forwarded_for: Optional[str] = Header(None),
    x_idempotency_key: Optional[str] = Header(None),
    request: Request = None,
    db: AsyncSession = Depends(get_db)
):
    """Trigger a workflow via webhook"""

    # M6 fix: key rate-limit on transport socket IP (proxy allowlist) or
    # authenticated principal, not the spoofable X-Forwarded-For header.
    if request and request.client:
        client_ip = request.client.host
    else:
        client_ip = (x_forwarded_for or "unknown").split(",")[0].strip()
    endpoint = f"/webhook/{workflow_id}"

    # M4: record every invocation outcome, including rejections and duplicates.
    # Rejected requests deliberately do not log the caller-supplied payload.
    try:
        _check_rate_limit(f"webhook:{client_ip}")
    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_REJECTED,
            status_code=e.status_code, detail=str(e.detail),
        )
        raise

    # Verify webhook secret if configured. Must run before the idempotency check so an
    # attacker with a bad/missing secret cannot drive cache writes / O(N) scans
    # (findings #37).
    try:
        verify_webhook_secret(x_webhook_secret)
    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_REJECTED,
            status_code=e.status_code, detail=str(e.detail),
        )
        raise

    # FG5: Idempotency check — after auth (#37): prune expired + evict-overflow, then
    # replay a previously seen key.
    if x_idempotency_key:
        _prune_idempotency_entries(time.monotonic())
        cached = _idempotency_cache.get(_idempotency_cache_key(workflow_id, x_idempotency_key))
        if cached is not None:
            await _log_incoming(
                webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
                success=True, status=webhook_logs.STATUS_DUPLICATE,
                run_id=cached[1], workflow_id=workflow_id,
                idempotency_key=x_idempotency_key,
                detail="Duplicate request (idempotent replay)", payload=payload,
            )
            return {
                "success": True,
                "run_id": cached[1],
                "workflow_id": workflow_id,
                "message": "Duplicate request (idempotent replay)",
                "idempotent": True,
            }

    try:
        # Verify workflow exists and is active
        stmt = select(Workflow).where(Workflow.id == workflow_id, Workflow.is_active == True)
        result = await db.execute(stmt)
        workflow = result.scalar_one_or_none()

        if not workflow:
            raise HTTPException(status_code=404, detail="Workflow not found or inactive")

        # Trigger the workflow via scheduler (which uses engine.trigger_workflow)
        run = await scheduler_service.trigger_webhook(workflow_id, payload)

        # Store idempotency key (bounded, oldest-first eviction — findings #37),
        # scoped to this workflow so the same key on another workflow still runs.
        if x_idempotency_key:
            _record_idempotency(_idempotency_cache_key(workflow_id, x_idempotency_key), run.id)

        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=True, status=webhook_logs.STATUS_SUCCESS,
            workflow_id=workflow_id, run_id=run.id,
            tenant_id=getattr(workflow, "tenant_id", None),
            idempotency_key=x_idempotency_key,
            detail="Workflow triggered successfully", payload=payload,
        )
        return {
            "success": True,
            "run_id": run.id,
            "workflow_id": workflow_id,
            "message": "Workflow triggered successfully"
        }

    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=e.status_code, workflow_id=workflow_id,
            idempotency_key=x_idempotency_key, detail=str(e.detail), payload=payload,
        )
        raise
    except ValueError as e:
        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=400, workflow_id=workflow_id,
            idempotency_key=x_idempotency_key, detail=str(e), payload=payload,
        )
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await _log_incoming(
            webhook_logs.EVENT_WEBHOOK, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=500, workflow_id=workflow_id,
            idempotency_key=x_idempotency_key, detail=str(e), payload=payload,
        )
        raise HTTPException(status_code=500, detail=f"Webhook trigger failed: {str(e)}")


@router.post("/api/trigger/{workflow_id}")
async def external_trigger(
    workflow_id: int,
    input_data: dict,
    x_api_key: Optional[str] = Header(None),
    x_forwarded_for: Optional[str] = Header(None),
    request: Request = None,
    db: AsyncSession = Depends(get_db)
):
    """Trigger a workflow via external API"""

    # M6 fix: key rate-limit on transport socket IP, not spoofable X-Forwarded-For
    if request and request.client:
        client_ip = request.client.host
    else:
        client_ip = (x_forwarded_for or "unknown").split(",")[0].strip()
    endpoint = f"/api/trigger/{workflow_id}"

    try:
        _check_rate_limit(f"api_trigger:{client_ip}")
    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_REJECTED,
            status_code=e.status_code, detail=str(e.detail),
        )
        raise

    # Validate API key against stored tokens if provided.
    # Findings #31 fix: verify with bcrypt via the shared indexed lookup
    # (auth_service.verify_api_token_record) instead of comparing an unsalted SHA-256
    # hash against the bcrypt-stored token_hash — the two can never match, which
    # made this endpoint return 401 for every request (valid or not). The lookup
    # also handles expiry (tz-aware) and rejects tokens of inactive users.
    # Second review H1: the token must carry the 'workflow_trigger' permission.
    # Previously any valid token could trigger any active workflow in any tenant.
    # Never log the key itself.
    try:
        if x_api_key:
            record = await auth_service.verify_api_token_record(db, x_api_key)
            if record is None:
                raise HTTPException(status_code=401, detail="Invalid API key")
            user, api_token = record
            if not api_token_has_permission(api_token, "workflow_trigger"):
                raise HTTPException(
                    status_code=403,
                    detail="API token lacks 'workflow_trigger' permission",
                )
        else:
            raise HTTPException(status_code=401, detail="Missing X-Api-Key header")
    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_REJECTED,
            status_code=e.status_code, detail=str(e.detail),
        )
        raise

    try:
        # Verify workflow exists and is active
        stmt = select(Workflow).where(Workflow.id == workflow_id, Workflow.is_active == True)
        result = await db.execute(stmt)
        workflow = result.scalar_one_or_none()

        if not workflow:
            raise HTTPException(status_code=404, detail="Workflow not found or inactive")

        # Second review H1: tenant isolation. The workflow must belong to a tenant
        # the token owner is a member of. Cross-tenant attempts return the same 404
        # as an unknown workflow so workflow ids in other tenants are not revealed.
        if workflow.tenant_id is not None:
            allowed_tenants = await member_tenant_ids(db, user)
            if workflow.tenant_id not in allowed_tenants:
                raise HTTPException(status_code=404, detail="Workflow not found or inactive")

        # Trigger the workflow via scheduler
        run = await scheduler_service.trigger_external_api(workflow_id, input_data, x_api_key)

        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=True, status=webhook_logs.STATUS_SUCCESS,
            workflow_id=workflow_id, run_id=run.id,
            tenant_id=getattr(workflow, "tenant_id", None),
            detail="Workflow triggered successfully", payload=input_data,
        )
        return {
            "success": True,
            "run_id": run.id,
            "workflow_id": workflow_id,
            "message": "Workflow triggered successfully"
        }

    except HTTPException as e:
        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=e.status_code, workflow_id=workflow_id,
            detail=str(e.detail), payload=input_data,
        )
        raise
    except ValueError as e:
        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=400, workflow_id=workflow_id,
            detail=str(e), payload=input_data,
        )
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        await _log_incoming(
            webhook_logs.EVENT_API_TRIGGER, endpoint, source_ip=client_ip,
            success=False, status=webhook_logs.STATUS_FAILED,
            status_code=500, workflow_id=workflow_id,
            detail=str(e), payload=input_data,
        )
        raise HTTPException(status_code=500, detail=f"API trigger failed: {str(e)}")


@router.get("/schedules/status")
async def get_schedule_status(
    current_user: User = Depends(get_current_developer),
):
    """Get status of all active schedules (developer/admin only).

    Second review security item: this endpoint had no auth dependency and exposed
    active schedule IDs and next-run times to anonymous callers.
    """
    schedules = scheduler_service.get_active_schedules()
    return {
        "active_schedules": len(schedules),
        "schedules": schedules
    }


