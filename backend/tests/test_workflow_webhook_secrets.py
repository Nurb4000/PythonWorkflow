"""Per-workflow inbound webhook secrets."""
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import webhook_logs as api
from app.api import webhooks
from app.models.auth import User
from app.models.schemas import Workflow
from app.models.tenancy import Tenant
from app.services import webhook_log_service as logs_service
from app.utils.secret_encryption import encrypt_secret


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
    monkeypatch.setattr(api.settings, "webhook_secret", "shared-secret")
    monkeypatch.setattr(webhooks, "settings", api.settings)
    return factory


async def _seed(s):
    s.add_all([
        Tenant(id=1, name="Acme", slug="acme", is_active=True),
        Tenant(id=2, name="Globex", slug="globex", is_active=True),
    ])
    await s.flush()
    s.add_all([
        User(
            id=1, username="acme-admin", email="admin@acme.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=1,
        ),
        User(
            id=2, username="globex-admin", email="admin@globex.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=2,
        ),
    ])
    await s.flush()
    s.add_all([
        Workflow(id=5, tenant_id=1, name="Order Sync", description="", is_active=True),
        Workflow(id=7, tenant_id=2, name="Other Flow", description="", is_active=True),
    ])
    await s.commit()
    admin = await s.get(User, 1)
    other_admin = await s.get(User, 2)
    return admin, other_admin


def test_verify_webhook_secret_prefers_workflow_secret(monkeypatch):
    monkeypatch.setattr(webhooks.settings, "webhook_secret", "shared-secret")
    webhooks.verify_webhook_secret("wf-secret", "wf-secret")
    with pytest.raises(HTTPException) as exc:
        webhooks.verify_webhook_secret("shared-secret", "wf-secret")
    assert exc.value.status_code == 403

    # A workflow secret works even when no shared secret is configured.
    monkeypatch.setattr(webhooks.settings, "webhook_secret", "")
    webhooks.verify_webhook_secret("wf-secret", "wf-secret")


@pytest.mark.asyncio
async def test_scoped_secret_overrides_shared_secret_on_trigger(session, patch_log_session, monkeypatch):
    admin, _other = await _seed(session)
    monkeypatch.setattr(webhooks, "_check_rate_limit", lambda key: None)
    wf = await session.get(Workflow, 5)
    wf.webhook_secret = encrypt_secret("wf-secret-123")
    await session.commit()

    async def fake_trigger(workflow_id, payload):
        return SimpleNamespace(id=77)

    monkeypatch.setattr(webhooks.scheduler_service, "trigger_webhook", fake_trigger)

    # The shared secret no longer works for this workflow.
    with pytest.raises(HTTPException) as exc:
        await webhooks.webhook_trigger(
            workflow_id=5, payload={"x": 1}, x_webhook_secret="shared-secret",
            x_forwarded_for="1.2.3.4", x_idempotency_key=None, request=None, db=session,
        )
    assert exc.value.status_code == 403

    # The per-workflow secret works.
    result = await webhooks.webhook_trigger(
        workflow_id=5, payload={"x": 1}, x_webhook_secret="wf-secret-123",
        x_forwarded_for="1.2.3.4", x_idempotency_key=None, request=None, db=session,
    )
    assert result["success"] is True
    assert result["run_id"] == 77


def test_workflow_webhook_secret_helper_decrypts_and_handles_empty():
    wf = SimpleNamespace(webhook_secret=None)
    assert webhooks.workflow_webhook_secret(wf) is None
    wf = SimpleNamespace(webhook_secret=encrypt_secret("abc12345"))
    assert webhooks.workflow_webhook_secret(wf) == "abc12345"
    assert webhooks.workflow_webhook_secret(None) is None


@pytest.mark.asyncio
async def test_admin_set_and_clear_workflow_secret(session, patch_log_session):
    admin, other_admin = await _seed(session)

    saved = await api.set_inbound_webhook_secret(
        5, api.InboundWebhookSecretUpdate(secret="my-secret-123"),
        current_user=admin, db=session,
    )
    assert saved["secret"] == "my-secret-123"
    assert saved["source"] == "workflow"
    wf = await session.get(Workflow, 5)
    assert wf.webhook_secret
    assert wf.webhook_secret != "my-secret-123"  # encrypted at rest

    listing = await api.list_inbound_webhooks(current_user=admin, db=session)
    item = next(i for i in listing["items"] if i["id"] == 5)
    assert item["has_workflow_secret"] is True
    assert item["secret_source"] == "workflow"

    # Generated when omitted.
    generated = await api.set_inbound_webhook_secret(
        5, api.InboundWebhookSecretUpdate(),
        current_user=admin, db=session,
    )
    assert len(generated["secret"]) >= 20

    # Other tenant cannot set or clear the secret.
    with pytest.raises(HTTPException) as exc:
        await api.set_inbound_webhook_secret(
            5, api.InboundWebhookSecretUpdate(secret="hacked-secret"),
            current_user=other_admin, db=session,
        )
    assert exc.value.status_code == 404

    cleared = await api.clear_inbound_webhook_secret(
        5, current_user=admin, db=session,
    )
    assert cleared["source"] == "shared"
    await session.refresh(wf)
    assert wf.webhook_secret is None


@pytest.mark.asyncio
async def test_test_inbound_webhook_uses_workflow_secret_without_shared(session, patch_log_session, monkeypatch):
    admin, _other = await _seed(session)
    monkeypatch.setattr(api.settings, "webhook_secret", "")
    assert webhooks.settings is api.settings
    wf = await session.get(Workflow, 5)
    wf.webhook_secret = encrypt_secret("wf-only-secret")
    await session.commit()

    async def fake_trigger(workflow_id, payload):
        return SimpleNamespace(id=88)

    monkeypatch.setattr(webhooks.scheduler_service, "trigger_webhook", fake_trigger)
    result = await api.test_inbound_webhook(
        5,
        api.InboundWebhookTestRequest(payload={"ok": True}),
        current_user=admin,
        db=session,
    )
    assert result["success"] is True
    assert result["run_id"] == 88
