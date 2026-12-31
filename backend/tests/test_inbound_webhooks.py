"""Regression tests for the inbound webhook management admin API."""
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import webhook_logs as api
from app.api import webhooks
from app.models.auth import User
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.models.webhook_log import WebhookLog
from app.services import webhook_log_service as logs_service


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
    acme_active = Workflow(id=5, tenant_id=1, name="Order Sync", description="orders", is_active=True)
    acme_inactive = Workflow(id=6, tenant_id=1, name="Old Flow", description="", is_active=False)
    globex_active = Workflow(id=7, tenant_id=2, name="Other Flow", description="", is_active=True)
    s.add_all([acme_active, acme_inactive, globex_active])
    await s.flush()
    s.add(WorkflowRun(id=77, tenant_id=1, workflow_id=5, status="running", input_data={}))
    await s.commit()
    admin = await s.get(User, 1)
    other_admin = await s.get(User, 2)
    return admin, other_admin


@pytest.mark.asyncio
async def test_list_inbound_webhooks_is_tenant_scoped_and_active_only(session, monkeypatch):
    monkeypatch.setattr(api.settings, "webhook_secret", "shared-secret")
    admin, other_admin = await _seed(session)
    listing = await api.list_inbound_webhooks(current_user=admin, db=session)
    assert [item["name"] for item in listing["items"]] == ["Order Sync"]
    assert listing["items"][0]["endpoint"] == "/api/webhook/5"
    assert listing["webhook_secret_configured"] is True

    other = await api.list_inbound_webhooks(current_user=other_admin, db=session)
    assert [item["name"] for item in other["items"]] == ["Other Flow"]


@pytest.mark.asyncio
async def test_test_inbound_webhook_runs_real_trigger_and_logs(session, patch_log_session, monkeypatch):
    admin, _other_admin = await _seed(session)
    called = {}

    async def fake_trigger(workflow_id, payload):
        called["workflow_id"] = workflow_id
        called["payload"] = payload
        return SimpleNamespace(id=77)

    monkeypatch.setattr(webhooks.scheduler_service, "trigger_webhook", fake_trigger)
    result = await api.test_inbound_webhook(
        5,
        api.InboundWebhookTestRequest(payload={"event": "test", "data": {"id": 1}}),
        current_user=admin,
        db=session,
    )
    assert result["success"] is True
    assert result["run_id"] == 77
    assert result["workflow_id"] == 5
    assert called == {
        "workflow_id": 5,
        "payload": {"event": "test", "data": {"id": 1}},
    }
    async with patch_log_session() as check:
        rows = (await check.execute(select(WebhookLog))).scalars().all()
        incoming = [r for r in rows if r.direction == "incoming" and r.workflow_id == 5]
        assert len(incoming) == 1
        assert incoming[0].run_id == 77
        assert incoming[0].tenant_id == 1


@pytest.mark.asyncio
async def test_test_inbound_webhook_checks_tenant_state_and_secret(session, monkeypatch):
    admin, other_admin = await _seed(session)
    body = api.InboundWebhookTestRequest(payload={"test": True})

    with pytest.raises(HTTPException) as exc:
        await api.test_inbound_webhook(7, body, current_user=admin, db=session)
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        await api.test_inbound_webhook(6, body, current_user=admin, db=session)
    assert exc.value.status_code == 400

    monkeypatch.setattr(api.settings, "webhook_secret", "")
    with pytest.raises(HTTPException) as exc:
        await api.test_inbound_webhook(5, body, current_user=admin, db=session)
    assert exc.value.status_code == 400
    assert "not configured" in str(exc.value.detail).lower()

    monkeypatch.setattr(api.settings, "webhook_secret", "shared-secret")
    with pytest.raises(HTTPException) as exc:
        await api.test_inbound_webhook(5, body, current_user=other_admin, db=session)
    assert exc.value.status_code == 404
