"""Tests for T5.4: manual retry/replay of a failed outbound webhook delivery.

Covers the full path:

* ``log_webhook_event`` records the full, un-redacted ``retry_url`` for outgoing
  events (so a delivery can be replayed faithfully even though the display
  ``endpoint`` is sanitized);
* ``retry_outgoing_delivery`` re-delivers the stored payload with the shared
  ``OutgoingWebhookSender`` -- reusing the stored idempotency key and re-signing --
  and writes a fresh log row continuing the attempt chain;
* ``POST /webhook-logs/{id}/retry`` is admin-only, tenant-scoped, and rejects
  incoming events, already-succeeded deliveries, and rows with no stored URL.

No test hits the network: the sender uses an injected fake ``httpx.AsyncClient``
that captures the exact request (url, body, headers) so we can assert on signing
and idempotency-key reuse. All persistence uses the fresh-schema PostgreSQL
``db_engine`` fixture.
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.outgoing_webhook as ow
from app.api import webhook_logs as api
from app.models.auth import User
from app.models.tenancy import Tenant
from app.models.webhook_log import WebhookLog
from app.services import webhook_log_service as logs_service
from app.services.outgoing_webhook import sign_payload


# --------------------------------------------------------------------------- #
# Fixtures / helpers (mirror test_webhook_logs.py)
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest.fixture
def patch_log_session(monkeypatch, db_engine):
    """Point the log service's private sessions at the test database."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(logs_service, "async_session_factory", factory)
    monkeypatch.setattr(logs_service, "_last_prune", datetime.now(timezone.utc).timestamp())
    return factory


async def _make_tenant(session, tenant_id, slug):
    tenant = Tenant(id=tenant_id, name=f"Tenant {tenant_id}", slug=slug, is_active=True)
    session.add(tenant)
    await session.flush()
    return tenant


async def _make_admin(session, user_id, tenant_id):
    admin = User(
        id=user_id,
        username=f"admin{user_id}",
        email=f"admin{user_id}@test.local",
        password_hash="x",
        role="admin",
        tenant_id=tenant_id,
    )
    session.add(admin)
    await session.flush()
    return admin


async def _seed_outgoing(
    session,
    *,
    log_id_tenant=1,
    success=False,
    status="failed",
    status_code=503,
    attempt=3,
    idempotency_key="idem-abc",
    retry_url="https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz?sig=secret",
    payload=None,
):
    """Seed one outgoing WebhookLog row (retry_url set to the *full* URL)."""
    if payload is None:
        payload = {"type": "task_assigned", "title": "Hi", "note": "plain"}
    row = WebhookLog(
        direction="outgoing",
        event_type=logs_service.EVENT_NOTIFICATION_WEBHOOK,
        status=status,
        success=success,
        tenant_id=log_id_tenant,
        endpoint=logs_service.safe_endpoint(retry_url),  # sanitized display URL
        retry_url=retry_url,  # full URL, kept separate for replay
        idempotency_key=idempotency_key,
        attempt=attempt,
        max_attempts=3,
        status_code=status_code,
        detail=f"HTTP {status_code}: busy",
        request_payload=payload,
    )
    session.add(row)
    await session.flush()
    return row


class FakeResponse:
    def __init__(self, status_code, text="ok"):
        self.status_code = status_code
        self.text = text


class CapturingFakeClient:
    """Records every POST (url, body, headers) and replays queued responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, content=None, headers=None, timeout=None):
        self.requests.append((url, content, headers))
        if not self.responses:
            raise AssertionError("CapturingFakeClient ran out of queued responses")
        return self.responses.pop(0)


def _patch_sender_with(fake_client, monkeypatch):
    """Make retry_outgoing_delivery's sender use *fake_client* (no network).

    ``retry_outgoing_delivery`` does a local ``from ...outgoing_webhook import
    OutgoingWebhookSender``, so patching the module attribute is picked up at call
    time and the REAL deliver() logic (signing, idempotency, backoff) still runs.
    """
    real = ow.OutgoingWebhookSender

    def patched(*args, **kwargs):
        kwargs.setdefault("client", fake_client)
        return real(*args, **kwargs)

    monkeypatch.setattr(ow, "OutgoingWebhookSender", patched)
    return fake_client


# --------------------------------------------------------------------------- #
# retry_url population on write
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_log_webhook_event_stores_full_retry_url_for_outgoing(session, patch_log_session):
    await _make_tenant(session, 1, "default")
    await session.commit()

    row_id = await logs_service.log_webhook_event(
        direction=logs_service.DIRECTION_OUTGOING,
        event_type=logs_service.EVENT_NOTIFICATION_WEBHOOK,
        # full URL with query string + long opaque token (both get masked in endpoint)
        endpoint="https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz?sig=secret",
        success=False,
        status=logs_service.STATUS_FAILED,
        tenant_id=1,
        idempotency_key="idem-1",
        status_code=503,
        request_payload={"hello": "world"},
    )
    row = (await session.execute(select(WebhookLog).where(WebhookLog.id == row_id))).scalar_one()
    # retry_url is the FULL url (query string + token preserved) ...
    assert row.retry_url == "https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz?sig=secret"
    # ... while the display endpoint is sanitized.
    assert "?sig=secret" not in row.endpoint
    assert "abcdefghijklmnopqrstuvwxyz" not in row.endpoint


@pytest.mark.asyncio
async def test_log_webhook_event_leaves_retry_url_null_for_incoming(session, patch_log_session):
    await _make_tenant(session, 1, "default")
    await session.commit()

    row_id = await logs_service.log_webhook_event(
        direction=logs_service.DIRECTION_INCOMING,
        event_type=logs_service.EVENT_WEBHOOK,
        endpoint="/webhook/42",
        success=True,
        tenant_id=1,
    )
    row = (await session.execute(select(WebhookLog).where(WebhookLog.id == row_id))).scalar_one()
    assert row.retry_url is None


# --------------------------------------------------------------------------- #
# retry_outgoing_delivery: faithful replay
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_retry_reuses_payload_signing_and_idempotency_key(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    row = await _seed_outgoing(
        session,
        idempotency_key="idem-REPLAY",
        retry_url="https://hooks.example.com/services/T1/B2/longopaquepathtokenxyz?sig=secret",
        payload={"type": "task_assigned", "title": "Hi"},
    )
    await session.commit()

    fake = _patch_sender_with(CapturingFakeClient([FakeResponse(200)]), monkeypatch)
    # Sign with a known secret so we can recompute the expected X-Signature.
    secret = "operator-secret"

    result = await logs_service.retry_outgoing_delivery(row, secret=secret)

    assert result["success"] is True
    assert len(fake.requests) == 1
    url, body, headers = fake.requests[0]

    # Reaches the FULL stored URL (query string + opaque token intact).
    assert url == "https://hooks.example.com/services/T1/B2/longopaquepathtokenxyz?sig=secret"
    # Same payload.
    assert json.loads(body) == {"type": "task_assigned", "title": "Hi"}
    # Same idempotency key as the original delivery (at-least-once replay).
    assert headers["X-Idempotency-Key"] == "idem-REPLAY"
    # Re-signed with the configured secret.
    expected = sign_payload(body, secret)
    assert headers["X-Signature"] == expected


@pytest.mark.asyncio
async def test_retry_continues_attempt_chain_and_writes_new_row(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, attempt=3, status="failed", success=False)
    await session.commit()

    _patch_sender_with(CapturingFakeClient([FakeResponse(200)]), monkeypatch)
    result = await logs_service.retry_outgoing_delivery(row)

    # First replayed attempt continues the chain: 3 (original) + 1 (sender) = 4.
    assert result["attempt"] == 1  # sender-local attempt number
    assert result["new_log_ids"]
    new_id = result["new_log_ids"][0]
    new_row = (await session.execute(select(WebhookLog).where(WebhookLog.id == new_id))).scalar_one()
    assert new_row.attempt == 4
    assert new_row.success is True
    assert new_row.status == logs_service.STATUS_SUCCESS
    assert new_row.event_type == row.event_type
    assert new_row.retry_url == row.retry_url


@pytest.mark.asyncio
async def test_retry_reuses_stored_idempotency_key_when_present(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, idempotency_key="idem-KEEP-ME")
    await session.commit()

    fake = _patch_sender_with(CapturingFakeClient([FakeResponse(200)]), monkeypatch)
    await logs_service.retry_outgoing_delivery(row)
    assert fake.requests[0][2]["X-Idempotency-Key"] == "idem-KEEP-ME"


@pytest.mark.asyncio
async def test_retry_mints_fresh_idempotency_key_when_absent(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, idempotency_key="")
    await session.commit()

    fake = _patch_sender_with(CapturingFakeClient([FakeResponse(200)]), monkeypatch)
    await logs_service.retry_outgoing_delivery(row)
    key = fake.requests[0][2]["X-Idempotency-Key"]
    assert key and len(key) >= 8  # minted UUID hex, not empty


# --------------------------------------------------------------------------- #
# POST /webhook-logs/{id}/retry: API behaviour
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_api_retry_returns_result_shape(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, attempt=2)
    await session.commit()

    _patch_sender_with(CapturingFakeClient([FakeResponse(200)]), monkeypatch)
    resp = await api.retry_webhook_log(row.id, db=session, current_user=admin)

    assert resp["retried_log_id"] == row.id
    assert resp["success"] is True
    assert resp["new_log_ids"]
    assert set(resp.keys()) >= {
        "retried_log_id", "success", "status_code", "attempt", "idempotency_key",
        "new_log_ids", "detail",
    }


@pytest.mark.asyncio
async def test_api_retry_rejects_incoming(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    incoming = WebhookLog(
        direction="incoming", event_type=logs_service.EVENT_WEBHOOK, status="success",
        success=True, tenant_id=1, endpoint="/webhook/1", idempotency_key="x",
    )
    session.add(incoming)
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(incoming.id, db=session, current_user=admin)
    assert exc.value.status_code == 400
    assert "outgoing" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_api_retry_rejects_already_succeeded(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, success=True, status="success", status_code=200)
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(row.id, db=session, current_user=admin)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_api_retry_rejects_missing_url(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    row = await _seed_outgoing(session, retry_url=None)
    await session.commit()

    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(row.id, db=session, current_user=admin)
    assert exc.value.status_code == 400
    assert "url" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_api_retry_404_when_not_found(session, patch_log_session):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(99999, db=session, current_user=admin)
    assert exc.value.status_code == 404


# --------------------------------------------------------------------------- #
# Tenant scoping of the retry endpoint
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_retry_scopes_to_caller_tenant(session, patch_log_session, monkeypatch):
    await _make_tenant(session, 1, "default")
    await _make_tenant(session, 2, "other")
    admin1 = await _make_admin(session, 1, 1)
    admin2 = await _make_admin(session, 2, 2)

    own = await _seed_outgoing(session, log_id_tenant=1, idempotency_key="own")
    other = await _seed_outgoing(session, log_id_tenant=2, idempotency_key="other")
    system = await _seed_outgoing(session, log_id_tenant=None, idempotency_key="system")
    await session.commit()

    _patch_sender_with(CapturingFakeClient([FakeResponse(200)] * 3), monkeypatch)

    # Tenant-1 admin can retry its own row ...
    r1 = await api.retry_webhook_log(own.id, db=session, current_user=admin1)
    assert r1["success"] is True
    # ... and a platform-level (null-tenant) row ...
    r2 = await api.retry_webhook_log(system.id, db=session, current_user=admin1)
    assert r2["success"] is True
    # ... but NOT another tenant's row.
    with pytest.raises(HTTPException) as exc:
        await api.retry_webhook_log(other.id, db=session, current_user=admin1)
    assert exc.value.status_code == 404

    # Tenant-2 admin can retry its own row.
    r3 = await api.retry_webhook_log(other.id, db=session, current_user=admin2)
    assert r3["success"] is True


# --------------------------------------------------------------------------- #
# retry_url stays out of API responses (credential safety)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_retry_url_not_exposed_in_detail_or_list(session, patch_log_session):
    await _make_tenant(session, 1, "default")
    admin = await _make_admin(session, 1, 1)
    secret_url = "https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz?sig=secret"
    row = await _seed_outgoing(session, retry_url=secret_url)
    await session.commit()

    detail = await api.get_webhook_log(row.id, db=session, current_user=admin)
    assert "retry_url" not in detail
    assert "sig=secret" not in detail["endpoint"]  # endpoint sanitized too

    listing = await api.list_webhook_logs(
        db=session, current_user=admin,
        direction="outgoing", event_type=logs_service.EVENT_NOTIFICATION_WEBHOOK,
        q=None, page=1, page_size=50,
    )
    assert "retry_url" not in listing["items"][0]


@pytest.mark.asyncio
async def test_serialize_log_omits_retry_url(session, patch_log_session):
    await _make_tenant(session, 1, "default")
    row = await _seed_outgoing(session, retry_url="https://secret.example.com/x")
    serialized = logs_service.serialize_log(row)
    assert "retry_url" not in serialized
    # include_payload adds only request_payload, still no retry_url.
    serialized_full = logs_service.serialize_log(row, include_payload=True)
    assert "retry_url" not in serialized_full
