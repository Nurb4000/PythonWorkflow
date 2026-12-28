"""N14: webhook operations helpers.

Three pieces:
  * Per-endpoint retry/backoff policy stored in ``system_settings`` and applied
    by ``OutgoingWebhookSender`` (max_retries, base_delay, max_delay, timeout).
    Policies are keyed by the sanitized endpoint URL (no tokens/secrets).
  * Payload redaction controls (extra sensitive field names, payload size cap,
    option to disable storing payloads). Applied by ``webhook_log_service``.
  * Dead-letter view query helpers for failed outgoing deliveries whose latest
    attempt failed and is not waiting for a retry and not discarded.

Config is cached in-process and reloaded at startup and after each admin update
(same pattern as notification routing/AI settings).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.webhook_log import WebhookLog

logger = logging.getLogger(__name__)

RETRY_POLICIES_KEY = "webhook_retry_policies"
REDACTION_CONFIG_KEY = "webhook_redaction_config"

DEFAULT_RETRY_POLICY: dict[str, Any] = {
    "max_retries": 3,
    "base_delay": 0.5,
    "max_delay": 30.0,
    "timeout": 10.0,
}
RETRY_POLICY_LIMITS = {
    "max_retries": (1, 10),
    "base_delay": (0.0, 60.0),
    "max_delay": (0.0, 600.0),
    "timeout": (0.1, 120.0),
}

_retry_policies_cache: Optional[dict[str, dict]] = None
_redaction_override_cache: Optional[dict] = None


def reset_webhook_ops_cache() -> None:
    """Clear the in-process caches (tests / explicit reloads)."""
    global _retry_policies_cache, _redaction_override_cache
    _retry_policies_cache = None
    _redaction_override_cache = None


def _parse_json_obj(raw: Optional[str]) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


async def _read_setting(db: AsyncSession, key: str, default: str = "") -> str:
    from app.api.system_settings import get_setting
    return await get_setting(db, key, default)


async def _write_setting(db: AsyncSession, key: str, value: str) -> None:
    from app.api.system_settings import set_setting
    await set_setting(db, key, value)


# ------------------------------------------------------------------ #
# Per-endpoint retry/backoff policy
# ------------------------------------------------------------------ #

def policy_key_for_url(url: str) -> str:
    """Stable, secret-free policy key for an endpoint URL."""
    if not url:
        return ""
    from app.services.webhook_log_service import safe_endpoint
    return safe_endpoint(url)


def normalize_policy(policy: Optional[dict]) -> dict:
    """Validate and normalize a retry policy dict. Raises ValueError."""
    data = policy or {}
    result: dict[str, Any] = {}
    for key, (low, high) in RETRY_POLICY_LIMITS.items():
        raw = data.get(key, DEFAULT_RETRY_POLICY[key])
        if isinstance(raw, bool):
            raise ValueError(f"{key} must be a number")
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number")
        if key == "max_retries":
            if number != int(number):
                raise ValueError("max_retries must be a whole number")
            number = int(number)
        if not (low <= number <= high):
            if key == "max_retries":
                raise ValueError(f"max_retries must be between {int(low)} and {int(high)}")
            raise ValueError(f"{key} must be between {low} and {high}")
        result[key] = number
    result["base_delay"] = round(float(result["base_delay"]), 3)
    result["max_delay"] = round(float(result["max_delay"]), 3)
    result["timeout"] = round(float(result["timeout"]), 3)
    if result["max_delay"] < result["base_delay"]:
        raise ValueError("max_delay must be greater than or equal to base_delay")
    return result


async def _load_policies(db: AsyncSession) -> dict[str, dict]:
    raw = await _read_setting(db, RETRY_POLICIES_KEY, "")
    policies = _parse_json_obj(raw)
    normalized: dict[str, dict] = {}
    for endpoint, policy in policies.items():
        try:
            normalized[str(endpoint)] = normalize_policy(policy if isinstance(policy, dict) else {})
        except ValueError:
            logger.warning("Ignoring invalid stored webhook retry policy for %s", endpoint)
    return normalized


async def load_webhook_ops_config() -> None:
    """Load persisted retry policies + redaction config into the process cache."""
    global _retry_policies_cache, _redaction_override_cache
    try:
        from app.core.database import async_session_factory
        from app.models.system_settings import SystemSetting

        async with async_session_factory() as db:
            rows = {
                row.key: row.value
                for row in (
                    await db.execute(
                        select(SystemSetting).where(
                            SystemSetting.key.in_([RETRY_POLICIES_KEY, REDACTION_CONFIG_KEY])
                        )
                    )
                ).scalars().all()
            }
        policies = _parse_json_obj(rows.get(RETRY_POLICIES_KEY))
        normalized: dict[str, dict] = {}
        for endpoint, policy in policies.items():
            try:
                normalized[str(endpoint)] = normalize_policy(policy if isinstance(policy, dict) else {})
            except ValueError:
                continue
        _retry_policies_cache = normalized
        _redaction_override_cache = _parse_json_obj(rows.get(REDACTION_CONFIG_KEY))
    except Exception as exc:  # never block startup on config loading
        logger.warning("Could not load webhook ops config: %s", exc)


def get_retry_policy_for_url(url: str) -> Optional[dict]:
    """Return the cached policy for *url* (sanitized key), or None."""
    key = policy_key_for_url(url)
    if not key:
        return None
    policies = _retry_policies_cache or {}
    policy = policies.get(key)
    return dict(policy) if policy else None


async def list_retry_policies(db: AsyncSession) -> dict:
    return {"defaults": dict(DEFAULT_RETRY_POLICY), "policies": await _load_policies(db)}


async def set_retry_policy(db: AsyncSession, endpoint: str, policy: Optional[dict]) -> dict:
    """Store a retry policy for *endpoint* (keyed by its sanitized URL)."""
    key = policy_key_for_url(endpoint)
    if not key:
        raise ValueError("endpoint is required")
    normalized = normalize_policy(policy)
    policies = await _load_policies(db)
    policies[key] = normalized
    await _write_setting(db, RETRY_POLICIES_KEY, json.dumps(policies))
    global _retry_policies_cache
    _retry_policies_cache = dict(policies)
    return {"endpoint": key, "policy": normalized}


async def delete_retry_policy(db: AsyncSession, endpoint: str) -> bool:
    key = policy_key_for_url(endpoint) or (endpoint or "").strip()
    if not key:
        return False
    policies = await _load_policies(db)
    if key not in policies:
        return False
    policies.pop(key, None)
    await _write_setting(db, RETRY_POLICIES_KEY, json.dumps(policies))
    global _retry_policies_cache
    _retry_policies_cache = dict(policies)
    return True


# ------------------------------------------------------------------ #
# Payload redaction controls
# ------------------------------------------------------------------ #

def _default_redaction() -> dict:
    raw_fields = getattr(settings, "webhook_log_redact_fields", "") or ""
    fields: list[str] = []
    for part in raw_fields.replace("\n", ",").split(","):
        cleaned = part.strip().lower()
        if cleaned and cleaned not in fields:
            fields.append(cleaned)
    try:
        chars = int(getattr(settings, "webhook_log_payload_chars", 4000) or 4000)
    except (TypeError, ValueError):
        chars = 4000
    return {
        "redact_fields": fields,
        "payload_chars": max(256, min(50000, chars)),
        "store_payloads": bool(getattr(settings, "webhook_log_store_payloads", True)),
    }


def get_redaction_config() -> dict:
    """Effective redaction config: env defaults plus persisted overrides."""
    config = _default_redaction()
    override = _redaction_override_cache or {}
    if isinstance(override.get("redact_fields"), list):
        config["redact_fields"] = [str(f).lower() for f in override["redact_fields"]]
    if isinstance(override.get("payload_chars"), (int, float)) and not isinstance(override.get("payload_chars"), bool):
        config["payload_chars"] = max(256, min(50000, int(override["payload_chars"])))
    if isinstance(override.get("store_payloads"), bool):
        config["store_payloads"] = override["store_payloads"]
    return config


def normalize_redaction(data: Optional[dict], current: Optional[dict] = None) -> dict:
    """Validate a redaction config update. Raises ValueError."""
    base = dict(current or get_redaction_config())
    data = data or {}

    if "redact_fields" in data and data["redact_fields"] is not None:
        raw = data["redact_fields"]
        if isinstance(raw, str):
            items = [p.strip() for p in raw.replace("\n", ",").split(",")]
        elif isinstance(raw, (list, tuple)):
            items = [str(p).strip() for p in raw]
        else:
            raise ValueError("redact_fields must be a comma-separated string or a list")
        cleaned: list[str] = []
        for item in items:
            if not item:
                continue
            if len(item) > 64:
                raise ValueError("each redact field name must be 64 characters or less")
            lowered = item.lower()
            if lowered not in cleaned:
                cleaned.append(lowered)
        if len(cleaned) > 100:
            raise ValueError("redact_fields can contain at most 100 entries")
        base["redact_fields"] = cleaned

    if "payload_chars" in data and data["payload_chars"] is not None:
        raw_chars = data["payload_chars"]
        if isinstance(raw_chars, bool):
            raise ValueError("payload_chars must be a whole number between 256 and 50000")
        try:
            chars = int(raw_chars)
        except (TypeError, ValueError):
            raise ValueError("payload_chars must be a whole number between 256 and 50000")
        if str(chars) != str(raw_chars).strip() and not isinstance(raw_chars, (int, float)):
            raise ValueError("payload_chars must be a whole number between 256 and 50000")
        if not (256 <= chars <= 50000):
            raise ValueError("payload_chars must be between 256 and 50000")
        base["payload_chars"] = chars

    if "store_payloads" in data and data["store_payloads"] is not None:
        if not isinstance(data["store_payloads"], bool):
            raise ValueError("store_payloads must be a boolean")
        base["store_payloads"] = data["store_payloads"]

    return {
        "redact_fields": list(base.get("redact_fields", [])),
        "payload_chars": int(base.get("payload_chars", 4000)),
        "store_payloads": bool(base.get("store_payloads", True)),
    }


def get_redaction_settings() -> dict:
    return {"defaults": _default_redaction(), "effective": get_redaction_config()}


async def set_redaction_config(db: AsyncSession, data: Optional[dict]) -> dict:
    merged = normalize_redaction(data, get_redaction_config())
    await _write_setting(db, REDACTION_CONFIG_KEY, json.dumps(merged))
    global _redaction_override_cache
    _redaction_override_cache = dict(merged)
    return merged


# ------------------------------------------------------------------ #
# Dead-letter view
# ------------------------------------------------------------------ #

def _tenant_filter(stmt, tenant_id: Optional[int]):
    if tenant_id is None:
        return stmt
    return stmt.where(
        or_(WebhookLog.tenant_id == tenant_id, WebhookLog.tenant_id.is_(None))
    )


def _latest_dead_letter_stmt(tenant_id: Optional[int]):
    """Latest attempt per outgoing idempotency key whose final state is failed.

    A delivery drops out of dead-letter when a later attempt succeeds, is still
    marked will_retry, or is manually discarded. Rows without an idempotency
    key are ignored (outgoing deliveries always carry one).
    """
    latest = (
        _tenant_filter(
            select(func.max(WebhookLog.id).label("max_id")).where(
                WebhookLog.direction == "outgoing",
                WebhookLog.idempotency_key != "",
            ),
            tenant_id,
        )
        .group_by(WebhookLog.idempotency_key)
        .subquery()
    )
    return (
        _tenant_filter(select(WebhookLog), tenant_id)
        .join(latest, WebhookLog.id == latest.c.max_id)
        .where(
            WebhookLog.success.is_(False),
            WebhookLog.will_retry.is_(False),
            WebhookLog.discarded.is_(False),
        )
    )


async def dead_letter_count(db: AsyncSession, tenant_id: Optional[int]) -> int:
    subq = _latest_dead_letter_stmt(tenant_id).subquery()
    return int((await db.execute(select(func.count()).select_from(subq))).scalar_one())


async def list_dead_letter(
    db: AsyncSession,
    tenant_id: Optional[int],
    *,
    event_type: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    from app.services.webhook_log_service import serialize_log

    stmt = _latest_dead_letter_stmt(tenant_id)
    if event_type:
        stmt = stmt.where(WebhookLog.event_type == event_type)
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                WebhookLog.endpoint.ilike(term),
                WebhookLog.detail.ilike(term),
                WebhookLog.idempotency_key.ilike(term),
            )
        )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        await db.execute(
            stmt.order_by(WebhookLog.created_at.desc(), WebhookLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    items = []
    for row in rows:
        item = serialize_log(row)
        item["dead_letter"] = True
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}
