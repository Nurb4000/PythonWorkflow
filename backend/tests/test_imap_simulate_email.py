"""Regression tests for the admin IMAP simulate-email setup endpoint."""
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import system_settings as api
from app.models.auth import User
from app.models.schemas import Workflow
from app.models.tenancy import Tenant
from app.services.scheduler import scheduler_service


@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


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
        User(
            id=3, username="acme-user", email="user@acme.test", password_hash="x",
            role="user", is_active=True, is_verified=True, tenant_id=1,
        ),
    ])
    await s.flush()
    s.add_all([
        Workflow(id=5, tenant_id=1, name="Order Sync", description="orders", is_active=True),
        Workflow(id=6, tenant_id=1, name="Old Flow", description="", is_active=False),
        Workflow(id=7, tenant_id=2, name="Other Flow", description="", is_active=True),
    ])
    await s.commit()
    admin = await s.get(User, 1)
    other_admin = await s.get(User, 2)
    plain_user = await s.get(User, 3)
    return admin, other_admin, plain_user


@pytest.mark.asyncio
async def test_simulate_email_rule_tag_triggers_workflow_with_email_input(session, monkeypatch):
    admin, _other_admin, _plain = await _seed(session)
    called = {}

    async def fake_trigger(workflow_id, input_data, api_key=None):
        called["workflow_id"] = workflow_id
        called["input_data"] = input_data
        called["api_key"] = api_key
        return SimpleNamespace(id=77)

    monkeypatch.setattr(scheduler_service, "trigger_external_api", fake_trigger)
    result = await api.simulate_imap_email(
        api.SimulateEmailRequest(
            email_from="buyer@example.com",
            subject="New order {Rule5}",
            body="Please sync this order.",
        ),
        current_user=admin,
        db=session,
    )

    assert result["success"] is True
    assert result["workflow_id"] == 5
    assert result["run_id"] == 77
    assert result["rule_tag"] == "Rule5"
    assert result["matched_by"] == "rule_tag"
    assert called["workflow_id"] == 5
    assert called["api_key"] is None
    data = called["input_data"]
    assert data["email_from"] == "buyer@example.com"
    assert data["email_subject"] == "New order {Rule5}"
    assert data["email_body_text"] == "Please sync this order."
    assert data["email_uid"] == result["email_uid"]
    assert data["email_attachments"] == []
    assert data["rule_matched"] == "5"
    assert data["matched_workflow_id"] == 5


@pytest.mark.asyncio
async def test_simulate_email_without_tag_uses_default_workflow(session, monkeypatch):
    admin, _other_admin, _plain = await _seed(session)
    await api.set_setting(session, "imap_default_workflow_id", "5")
    called = {}

    async def fake_trigger(workflow_id, input_data, api_key=None):
        called["workflow_id"] = workflow_id
        return SimpleNamespace(id=88)

    monkeypatch.setattr(scheduler_service, "trigger_external_api", fake_trigger)
    result = await api.simulate_imap_email(
        api.SimulateEmailRequest(subject="No tag here", body="Default route test"),
        current_user=admin,
        db=session,
    )

    assert result["success"] is True
    assert result["workflow_id"] == 5
    assert result["run_id"] == 88
    assert result["rule_tag"] == ""
    assert result["matched_by"] == "default_workflow"
    assert called["workflow_id"] == 5


@pytest.mark.asyncio
async def test_simulate_email_validates_admin_tenant_and_workflow_state(session, monkeypatch):
    admin, other_admin, plain_user = await _seed(session)

    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="Test {Rule5}"),
            current_user=plain_user,
            db=session,
        )
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="Test {Rule7}"),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="Test {Rule6}"),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "not active" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="No tag configured"),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "default workflow" in exc.value.detail

    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="   ", body=""),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400

    await api.set_setting(session, "imap_default_workflow_id", "not-a-number")
    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="No tag here"),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "Invalid default workflow ID" in exc.value.detail

    assert other_admin.tenant_id == 2
    monkeypatch.setattr(
        scheduler_service,
        "trigger_external_api",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("Workflow 5 is not active")),
    )
    # Default workflow 5 is active for the tenant check, so the trigger error is surfaced as 400.
    await api.set_setting(session, "imap_default_workflow_id", "5")
    with pytest.raises(HTTPException) as exc:
        await api.simulate_imap_email(
            api.SimulateEmailRequest(subject="Tag {Rule5}"),
            current_user=admin,
            db=session,
        )
    assert exc.value.status_code == 400
    assert "not active" in exc.value.detail
