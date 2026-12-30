"""N14: webhook dead-letter view, per-endpoint retry policy, redaction controls.

Covers:
  * Retry policy validation, persistence keyed by sanitized endpoint URL, and
    application by OutgoingWebhookSender (max_retries, timeout, backoff).
  * Dead-letter view: latest failed outgoing attempt per idempotency key, not
    listed after a later success, after discard, for incoming rows, or for
    another tenant; stats include the dead_letter count.
  * Payload redaction controls: extra field names, payload size cap, disable
    storing payloads (also blocks replay).
  * Static admin routes are declared before /webhook-logs/{log_id}.
  * Migration adds the discarded column as the single Alembic head.
"""
import json
import re
import time
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import webhook_logs as api
from app.models.auth import User
from app.models.webhook_log import WebhookLog
from app.models.tenancy import Tenant
from app.services import webhook_log_service as logs_service
from app.services import webhook_ops_service as ops
from app.services.outgoing_webhook import OutgoingWebhookSender, WebhookRequest


@pytest.fixture(autouse=True)
def _reset_ops_cache():
    ops.reset_webhook_ops_cache()
    yield
    ops.reset_webhook_ops_cache()


@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest.fixture
def patch_log_session(monkeypatch, db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(logs_service, "async_session_factory", factory)
    monkeypatch.setattr(logs_service, "_last_prune", time.monotonic())
    return factory


async def _seed_tenant_admin(session, tenant_id=1, user_id=1):
    tenant = Tenant(id=tenant_id, name=f"Tenant {tenant_id}", slug=f"t{tenant_id}", is_active=True)
    admin = User(
        id=user_id,
        username=f"admin{user_id}",
        email=f"admin{user_id}@test.local",
        password_hash="x",
        role="admin",
        tenant_id=tenant_id,
    )
    session.add_all([tenant, admin])
    await session.flush()
    return admin


def _log(
    *,
    tenant_id=1,
    direction="outgoing",
    event_type="notification_webhook",
    success=False,
    status="failed",
    will_retry=False,
    attempt=1,
    idempotency_key="",
    endpoint="https://example.com/hook",
    status_code=500,
    request_payload=None,
    retry_url="https://example.com/hook",
):
    return WebhookLog(
        direction=direction,
        event_type=event_type,
        status=status,
        success=success,
        tenant_id=tenant_id,
        endpoint=endpoint,
        status_code=status_code,
        attempt=attempt,
        max_attempts=3,
        will_retry=will_retry,
        idempotency_key=idempotency_key,
        request_payload=request_payload,
        retry_url=retry_url if direction == "outgoing" else None,
        detail="delivery failed",
    )


# ------------------------------------------------------------------ #
# Retry/backoff policy
# ------------------------------------------------------------------ #

def test_policy_normalization_and_validation():
    normalized = ops.normalize_policy({"max_retries": 5, "base_delay": 1, "max_delay": 20, "timeout": 4})
    assert normalized == {"max_retries": 5, "base_delay": 1.0, "max_delay": 20.0, "timeout": 4.0}
    assert ops.normalize_policy({}) == ops.DEFAULT_RETRY_POLICY

    for bad in (
        {"max_retries": 0},
        {"max_retries": 11},
        {"max_retries": 1.5},
        {"base_delay": -1},
        {"max_delay": 700},
        {"base_delay": 10, "max_delay": 5},
        {"timeout": 0},
        {"timeout": "fast"},
        {"max_retries": True},
    ):
        with pytest.raises(ValueError):
            ops.normalize_policy(bad)


@pytest.mark.asyncio
async def test_retry_policy_persists_under_sanitized_endpoint(session):
    url = "https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz?token=secret"
    saved = await ops.set_retry_policy(
        session, url, {"max_retries": 5, "base_delay": 0, "max_delay": 0, "timeout": 2}
    )
    key = saved["endpoint"]
    assert key == logs_service.safe_endpoint(url)
    assert "token=secret" not in key
    assert "abcdefghijklmnopqrstuvwxyz" not in key
    assert saved["policy"]["max_retries"] == 5

    # Cached lookup matches the URL and the sanitized key variation.
    policy = ops.get_retry_policy_for_url(url)
    assert policy and policy["max_retries"] == 5
    assert ops.get_retry_policy_for_url(url + "&extra=1") == policy
    assert ops.get_retry_policy_for_url("https://other.example.com/hook") is None

    listing = await ops.list_retry_policies(session)
    assert listing["defaults"]["max_retries"] == 3
    assert key in listing["policies"]

    assert await ops.delete_retry_policy(session, url) is True
    assert await ops.delete_retry_policy(session, url) is False
    assert ops.get_retry_policy_for_url(url) is None


class _Always500:
    def __init__(self):
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, content=None, headers=None, timeout=None):
        self.requests.append({"url": url, "timeout": timeout, "headers": headers})
        return type("Resp", (), {"status_code": 500, "text": "boom"})()


@pytest.mark.asyncio
async def test_sender_applies_per_endpoint_retry_policy(session):
    url = "https://hooks.example.com/hook"
    await ops.set_retry_policy(
        session, url, {"max_retries": 2, "base_delay": 0, "max_delay": 0, "timeout": 3}
    )
    client = _Always500()
    # Sender defaults would allow 6 attempts; the endpoint policy caps at 2.
    sender = OutgoingWebhookSender(client=client, max_retries=6, base_delay=0.0, max_delay=0.0)
    result = await sender.deliver(WebhookRequest(url=url, payload={"a": 1}, secret="s"))
    assert result.success is False
    assert result.attempt == 2
    assert len(client.requests) == 2
    assert all(req["timeout"] == 3.0 for req in client.requests)

    # Per-request override still wins.
    client2 = _Always500()
    sender2 = OutgoingWebhookSender(client=client2, base_delay=0.0)
    result2 = await sender2.deliver(WebhookRequest(url=url, payload={}, max_retries=1))
    assert result2.attempt == 1
    assert len(client2.requests) == 1


# ------------------------------------------------------------------ #
# Dead-letter view
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_dead_letter_view_and_discard(session):
    admin = await _seed_tenant_admin(session, 1, 1)
    # Another tenant + admin for isolation checks.
    other_admin = await _seed_tenant_admin(session, 2, 2)
    await session.flush()

    a1 = _log(idempotency_key="key-a", attempt=1, will_retry=True, status="retry")
    a2 = _log(idempotency_key="key-a", attempt=2, will_retry=False, request_payload={"x": 1})
    b1 = _log(idempotency_key="key-b", attempt=1)
    b2 = _log(idempotency_key="key-b", attempt=2, success=True, status="success", status_code=200)
    c1 = _log(idempotency_key="key-c", attempt=1, event_type="notification_slack")
    incoming = _log(direction="incoming", event_type="webhook", idempotency_key="key-in")
    other_tenant = _log(tenant_id=2, idempotency_key="key-other")
    session.add_all([a1, a2, b1, b2, c1, incoming, other_tenant])
    await session.commit()

    listing = await api.list_dead_letter_webhooks(
        event_type=None, q=None, page=1, page_size=50, db=session, current_user=admin
    )
    assert listing["total"] == 2
    ids = {item["id"] for item in listing["items"]}
    assert ids == {a2.id, c1.id}
    assert all(item["dead_letter"] is True for item in listing["items"])
    assert all(item["discarded"] is False for item in listing["items"])

    # Filter by event type.
    slack_only = await api.list_dead_letter_webhooks(
        event_type="notification_slack", q=None, page=1, page_size=50,
        db=session, current_user=admin,
    )
    assert {item["id"] for item in slack_only["items"]} == {c1.id}

    # Search by detail / idempotency key.
    search = await api.list_dead_letter_webhooks(
        event_type=None, q="key-a", page=1, page_size=50, db=session, current_user=admin
    )
    assert {item["id"] for item in search["items"]} == {a2.id}

    stats = await api.webhook_log_stats(hours=24, db=session, current_user=admin)
    assert stats["dead_letter"] == 2

    # Discard removes the entry from the view without deleting the row.
    result = await api.discard_webhook_log(c1.id, db=session, current_user=admin)
    assert result["discarded"] is True
    listing2 = await api.list_dead_letter_webhooks(
        event_type=None, q=None, page=1, page_size=50, db=session, current_user=admin
    )
    assert {item["id"] for item in listing2["items"]} == {a2.id}
    row = await session.get(WebhookLog, c1.id)
    await session.refresh(row)
    assert row.discarded is True

    # Discard guards: incoming, successful, other tenant.
    with pytest.raises(HTTPException) as exc:
        await api.discard_webhook_log(incoming.id, db=session, current_user=admin)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        await api.discard_webhook_log(b2.id, db=session, current_user=admin)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        await api.discard_webhook_log(other_tenant.id, db=session, current_user=admin)
    assert exc.value.status_code == 404
    # The owning tenant's admin can discard it.
    other_result = await api.discard_webhook_log(other_tenant.id, db=session, current_user=other_admin)
    assert other_result["discarded"] is True


# ------------------------------------------------------------------ #
# Redaction controls
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_redaction_config_masks_extra_fields_and_caps_payload(session):
    settings = await ops.set_redaction_config(
        session,
        {"redact_fields": "ssn, Employee_ID , ssn", "payload_chars": 512, "store_payloads": True},
    )
    assert settings["redact_fields"] == ["ssn", "employee_id"]
    assert settings["payload_chars"] == 512
    assert settings["store_payloads"] is True

    clean = logs_service.redact_payload(
        {"ssn": "123-45", "nested": {"employee_id": "E1", "ok": "visible"}}
    )
    assert clean["ssn"] == "<redacted>"
    assert clean["nested"]["employee_id"] == "<redacted>"
    assert clean["nested"]["ok"] == "visible"

    big = logs_service.redact_payload({"blob": "x" * 5000})
    assert big["_truncated"] is True
    assert len(big["preview"]) == 512

    current = ops.get_redaction_settings()
    assert current["effective"]["payload_chars"] == 512
    assert "ssn" in current["effective"]["redact_fields"]


@pytest.mark.asyncio
async def test_redaction_config_validation(session):
    for bad in (
        {"payload_chars": 10},
        {"payload_chars": "many"},
        {"store_payloads": "yes"},
        {"redact_fields": {"a": 1}},
        {"redact_fields": "x" * 65},
    ):
        with pytest.raises(ValueError):
            await ops.set_redaction_config(session, bad)


@pytest.mark.asyncio
async def test_store_payloads_off_and_replay_blocked(session, patch_log_session):
    admin = await _seed_tenant_admin(session, 1, 1)
    await session.commit()
    await ops.set_redaction_config(session, {"store_payloads": False})

    row_id = await logs_service.log_webhook_event(
        direction="outgoing",
        event_type="notification_webhook",
        endpoint="https://example.com/hook",
        success=False,
        status="failed",
        tenant_id=1,
        status_code=500,
        request_payload={"secret": "value", "safe": "x"},
        retry_url="https://example.com/hook",
    )
    async with patch_log_session() as s2:
        row = await s2.get(WebhookLog, row_id)
        assert row is not None
        assert row.request_payload is None

    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(row_id, db=session, current_user=admin)
    assert exc.value.status_code == 400
    assert "payload" in exc.value.detail.lower()


# ------------------------------------------------------------------ #
# API validation + route ordering + migration + docs
# ------------------------------------------------------------------ #

def test_static_webhook_routes_are_before_log_id_route():
    source = (Path(__file__).resolve().parents[1] / "app" / "api" / "webhook_logs.py").read_text()
    log_id_pos = source.index('@router.get("/webhook-logs/{log_id}")')
    for path in (
        '@router.get("/webhook-logs/dead-letter")',
        '@router.get("/webhook-logs/retry-policies")',
        '@router.get("/webhook-logs/redaction")',
    ):
        assert source.index(path) < log_id_pos, f"{path} must be declared before /webhook-logs/{{log_id}}"


@pytest.mark.asyncio
async def test_policy_and_redaction_endpoints_validate_input(session):
    admin = await _seed_tenant_admin(session, 1, 1)
    await session.flush()

    with pytest.raises(HTTPException) as exc:
        await api.put_webhook_retry_policy(
            api.RetryPolicyUpdate(endpoint="https://example.com/hook", max_retries=99),
            db=session, current_user=admin,
        )
    assert exc.value.status_code == 400

    saved = await api.put_webhook_retry_policy(
        api.RetryPolicyUpdate(endpoint="https://example.com/hook", max_retries=4, base_delay=0,
                              max_delay=1, timeout=2),
        db=session, current_user=admin,
    )
    assert saved["policy"]["max_retries"] == 4
    listed = await api.get_webhook_retry_policies(db=session, current_user=admin)
    assert "https://example.com/hook" in listed["policies"]

    with pytest.raises(HTTPException) as exc:
        await api.delete_webhook_retry_policy(
            endpoint="https://missing.example.com/hook", db=session, current_user=admin
        )
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        await api.put_webhook_redaction(
            api.RedactionConfigUpdate(payload_chars=5), db=session, current_user=admin
        )
    assert exc.value.status_code == 400

    updated = await api.put_webhook_redaction(
        api.RedactionConfigUpdate(redact_fields="iban", payload_chars=1024),
        db=session, current_user=admin,
    )
    assert updated["effective"]["redact_fields"] == ["iban"]
    assert updated["effective"]["payload_chars"] == 1024
    redaction = await api.get_webhook_redaction(current_user=admin)
    assert redaction["effective"]["payload_chars"] == 1024


def test_discard_migration_is_single_head():
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    migration = versions_dir / "y5z6a7b8c9d0_add_webhook_log_discarded.py"
    assert migration.exists()
    text = migration.read_text()
    assert 'revision: str = "y5z6a7b8c9d0"' in text
    assert 'down_revision: Union[str, Sequence[str], None] = "x4y5z6a7b8c9"' in text
    assert "discarded" in text

    revisions = {}
    for path in versions_dir.glob("*.py"):
        src = path.read_text()
        rev = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", src, re.M)
        down = re.search(r"^down_revision(?::[^=]+)?\s*=\s*(.+)$", src, re.M)
        if rev:
            revisions[rev.group(1)] = down.group(1).strip() if down else None
    children = set()
    for down in revisions.values():
        if down:
            for parent in re.findall(r"['\"]([^'\"]+)['\"]", down):
                children.add(parent)
    heads = [r for r in revisions if r not in children]
    # Later migrations extend the chain past the webhook discard migration, so
    # do not pin the newest revision here. Check this migration is still in the
    # chain with its parent link, and the chain has exactly one head (linear).
    assert "y5z6a7b8c9d0" in revisions
    assert "x4y5z6a7b8c9" in (revisions["y5z6a7b8c9d0"] or "")
    assert len(heads) == 1, f"expected a single migration head, got {heads}"


def test_webhook_operations_doc_exists_and_covers_controls():
    doc_path = Path(__file__).resolve().parents[2] / "docs" / "administration" / "webhook-operations.md"
    # In the flat container layout docs/ is mounted at /docs.
    if not doc_path.is_file():
        doc_path = Path("/docs/administration/webhook-operations.md")
    assert doc_path.is_file()
    doc = doc_path.read_text()
    for expected in (
        "dead-letter",
        "/webhook-logs/dead-letter",
        "/webhook-logs/retry-policies",
        "max_retries",
        "base_delay",
        "/webhook-logs/redaction",
        "store_payloads",
        "redact_fields",
        "rotate",
    ):
        assert expected in doc, f"webhook-operations.md must mention {expected!r}"
