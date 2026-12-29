"""Tests for GET /forms/{form_id}/reference-options.

Reference ("Reference Existing") fields point at a column on another table.
The endpoint returns the distinct values of those columns so form dropdowns
can show real options instead of an empty list.
"""
import os
import tempfile

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api import forms as forms_api
from app.api.auth import get_current_user
from app.models.auth import User
from app.models.cmdb import CIType, ConfigurationItem
from app.models.forms import Form
from app.models.services import Service
from app.models.tenancy import Tenant


@pytest_asyncio.fixture()
async def ctx():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        t1 = Tenant(name="Acme", slug="acme", is_active=True)
        t2 = Tenant(name="Globex", slug="globex", is_active=True)
        s.add_all([t1, t2])
        await s.commit()
        await s.refresh(t1)
        await s.refresh(t2)

        user = User(
            username="acme-user",
            email="user@acme.test",
            password_hash="x",
            role="staff",
            is_active=True,
            is_verified=True,
            tenant_id=t1.id,
        )
        s.add(user)
        await s.commit()
        await s.refresh(user)

        ct1 = CIType(name="Server", key="server", is_active=True, tenant_id=t1.id)
        ct2 = CIType(name="Application", key="application", is_active=True, tenant_id=t1.id)
        ct_other = CIType(name="Other Tenant Type", key="other", is_active=True, tenant_id=t2.id)
        s.add_all([ct1, ct2, ct_other])
        await s.flush()

        s.add_all([
            ConfigurationItem(name="web-01", type_id=ct1.id, tenant_id=t1.id),
            ConfigurationItem(name="web-01", type_id=ct2.id, tenant_id=t1.id),  # duplicate name
            ConfigurationItem(name="db-01", type_id=ct1.id, tenant_id=t1.id),
            ConfigurationItem(name="secret-other", type_id=ct_other.id, tenant_id=t2.id),
        ])
        s.add_all([
            Service(name="IT Service Desk", key="it_service_desk", tenant_id=t1.id),
            Service(name="HR Onboarding", key="hr_onboarding", tenant_id=t1.id),
        ])
        schema = {
            "type": "object",
            "properties": {
                "affected_ci_type": {
                    "name": "affected_ci_type", "type": "select", "title": "Affected CI Type",
                    "source": "reference", "ref_table": "ci_types", "ref_column": "name",
                    "options": ["Server", "Application"],
                },
                "affected_ci": {
                    "name": "affected_ci", "type": "select", "title": "Affected System",
                    "source": "reference", "ref_table": "configuration_items", "ref_column": "name",
                    "options": [],
                },
                "service_impact": {
                    "name": "service_impact", "type": "select", "title": "Affected Service",
                    "source": "reference", "ref_table": "services", "ref_column": "name",
                    "options": [],
                },
                "bad_table": {
                    "name": "bad_table", "type": "select", "title": "Bad table",
                    "source": "reference", "ref_table": "not_a_table", "ref_column": "name",
                },
                "bad_column": {
                    "name": "bad_column", "type": "select", "title": "Bad column",
                    "source": "reference", "ref_table": "configuration_items", "ref_column": "nope",
                },
                "secret_column": {
                    "name": "secret_column", "type": "select", "title": "Secret column",
                    "source": "reference", "ref_table": "users", "ref_column": "password_hash",
                },
                "priority": {
                    "name": "priority", "type": "select", "title": "Priority",
                    "options": ["High", "Low"],
                },
            },
        }
        form = Form(
            name="Incident Report",
            description="",
            schema_json=schema,
            version=1,
            environment="test",
            is_published=True,
            is_active=True,
            tenant_id=t1.id,
        )
        s.add(form)
        await s.commit()
        await s.refresh(form)

    class Ctx:
        pass

    c = Ctx()
    c.engine = eng
    c.factory = factory
    c.user = user
    c.form_id = form.id
    yield c
    await eng.dispose()
    os.unlink(path)


def _client(ctx):
    async def _get_db():
        async with ctx.factory() as s:
            yield s

    async def _get_user():
        return ctx.user

    app = FastAPI()
    app.include_router(forms_api.router)
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _get_user
    return TestClient(app)


def test_reference_options_returns_distinct_tenant_scoped_values(ctx):
    client = _client(ctx)
    r = client.get(f"/forms/{ctx.form_id}/reference-options")
    assert r.status_code == 200, r.text
    opts = r.json()["options"]

    # Valid reference fields have options.
    assert opts["affected_ci_type"] == ["Application", "Server"]
    assert opts["affected_ci"] == ["db-01", "web-01"]
    # Another tenant's CI must not appear.
    assert "secret-other" not in opts["affected_ci"]
    assert opts["service_impact"] == ["HR Onboarding", "IT Service Desk"]


def test_reference_options_skips_invalid_targets_and_non_reference_fields(ctx):
    client = _client(ctx)
    opts = client.get(f"/forms/{ctx.form_id}/reference-options").json()["options"]
    assert "bad_table" not in opts
    assert "bad_column" not in opts
    # Sensitive columns are never offered as reference options.
    assert "secret_column" not in opts
    # priority is a plain select with static options, not a reference field.
    assert "priority" not in opts


def test_reference_options_unknown_form_is_404(ctx):
    client = _client(ctx)
    r = client.get("/forms/999999/reference-options")
    assert r.status_code == 404
