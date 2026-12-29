"""Tests for lookup form fields.

Covers:
  * GET /forms/{id}/lookup-options: search choices for a form's lookup field,
    usable by any signed-in user (regular portal users cannot call the free
    /lookup directory endpoints), label/value shape, empty search, missing CI
    type key, non-lookup field (400), unknown form (404);
  * perform_lookup prefers an exact match over a partial match;
  * submit_form resolves the lookup value to the record id and auto-fills
    target fields that are present but empty (the form renderer sends "").
"""
import os
import tempfile

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api import forms as forms_api
from app.api.auth import get_current_user
from app.models.auth import User
from app.models.cmdb import CIType, ConfigurationItem
from app.models.forms import Form, FormSubmission
from app.models.tenancy import Tenant
from app.services.lookup_service import lookup_service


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
        s.add(t1)
        await s.commit()
        await s.refresh(t1)

        # A plain portal user: not allowed on /lookup/* but must be able to use
        # the form lookup picker for fields in a form.
        portal = User(
            username="portal-user", email="portal@acme.test", full_name="Portal User",
            password_hash="x", role="user", is_active=True, is_verified=True, tenant_id=t1.id,
        )
        alice = User(
            username="alice", email="alice@acme.test", full_name="Alice Adams",
            password_hash="x", role="staff", is_active=True, is_verified=True, tenant_id=t1.id,
        )
        alice2 = User(
            username="alice2", email="alice2@acme.test", full_name="Alice Two",
            password_hash="x", role="staff", is_active=True, is_verified=True, tenant_id=t1.id,
        )
        s.add_all([portal, alice, alice2])
        await s.commit()
        for row in (portal, alice, alice2):
            await s.refresh(row)

        ci_type = CIType(name="Server", key="server", is_active=True, tenant_id=t1.id)
        s.add(ci_type)
        await s.flush()
        ci = ConfigurationItem(
            name="web-01", type_id=ci_type.id, tenant_id=t1.id,
            ci_data={"name": "web-01", "hostname": "web-01.acme.test"},
        )
        s.add(ci)
        await s.flush()

        schema = {
            "type": "object",
            "properties": {
                "owner": {
                    "name": "owner", "type": "lookup", "title": "Owner", "required": True,
                    "lookup_config": {
                        "target_type": "users", "search_field": "username",
                        "display_field": "full_name",
                    },
                },
                "owner_username": {
                    "name": "owner_username", "type": "string", "title": "Owner username",
                    "required": False,
                },
                "server": {
                    "name": "server", "type": "lookup", "title": "Server", "required": False,
                    "lookup_config": {
                        "target_type": "ci_items", "ci_type_key": "server",
                        "search_field": "name", "display_field": "name",
                        "auto_fill": True, "result_fields": ["name", "hostname"],
                    },
                },
                "server_note": {
                  "name": "server_note", "type": "string", "title": "Server note",
                  "required": False,
                },
                "hostname": {
                  "name": "hostname", "type": "string", "title": "Hostname",
                  "required": False,
                },
                "broken_ci": {
                    "name": "broken_ci", "type": "lookup", "title": "Broken CI", "required": False,
                    "lookup_config": {"target_type": "ci_items", "search_field": "name"},
                },
                "plain": {
                    "name": "plain", "type": "string", "title": "Plain", "required": False,
                },
            },
        }
        form = Form(
            name="Lookup Form", description="", schema_json=schema, version=1,
            environment="test", is_published=True, is_active=True, tenant_id=t1.id,
        )
        s.add(form)
        await s.commit()
        await s.refresh(form)

    class Ctx:
        pass

    c = Ctx()
    c.factory = factory
    c.portal = portal
    c.alice = alice
    c.alice2 = alice2
    c.ci_id = ci.id
    c.form_id = form.id
    yield c
    await eng.dispose()
    os.unlink(path)


def _client(ctx):
    async def _get_db():
        async with ctx.factory() as s:
            yield s

    async def _get_user():
        return ctx.portal

    app = FastAPI()
    app.include_router(forms_api.router)
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _get_user
    return TestClient(app)


def test_lookup_options_users_search(ctx):
    client = _client(ctx)
    r = client.get(f"/forms/{ctx.form_id}/lookup-options", params={"field": "owner", "q": "ali"})
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    by_value = {item["value"]: item for item in results}
    assert "alice" in by_value and "alice2" in by_value
    assert by_value["alice"]["label"] == "Alice Adams"
    assert by_value["alice"]["id"] == ctx.alice.id

    # Empty query returns no results; short/partial query still works for 2+ chars.
    assert client.get(f"/forms/{ctx.form_id}/lookup-options", params={"field": "owner", "q": "  "}).json()["results"] == []


def test_lookup_options_validation_and_ci_config(ctx):
    client = _client(ctx)
    # Not a lookup field.
    r = client.get(f"/forms/{ctx.form_id}/lookup-options", params={"field": "plain", "q": "x"})
    assert r.status_code == 400
    # Unknown form.
    r = client.get("/forms/999999/lookup-options", params={"field": "owner", "q": "x"})
    assert r.status_code == 404
    # CI lookup without ci_type_key returns no results (not an error).
    r = client.get(f"/forms/{ctx.form_id}/lookup-options", params={"field": "broken_ci", "q": "web"})
    assert r.status_code == 200
    assert r.json()["results"] == []

    # CI lookup with a key: stub the PostgreSQL-only CI query to check the shape.
    async def fake_lookup_ci_items(db, type_key, search_field, search_value, limit=10):
        assert type_key == "server"
        return [{
            "id": ctx.ci_id, "name": "web-01", "type_id": 1,
            "ci_data": {"name": "web-01", "hostname": "web-01.acme.test"},
        }]

    orig = lookup_service.lookup_ci_items
    lookup_service.lookup_ci_items = fake_lookup_ci_items
    try:
        r = client.get(f"/forms/{ctx.form_id}/lookup-options", params={"field": "server", "q": "web"})
    finally:
        lookup_service.lookup_ci_items = orig
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert results == [{"id": ctx.ci_id, "label": "web-01", "value": "web-01"}]


async def test_perform_lookup_prefers_exact_username(ctx):
    async with ctx.factory() as s:
        best = await lookup_service.perform_lookup(
            s, {"target_type": "users", "search_field": "username"}, "alice"
        )
    assert best is not None
    assert best["id"] == ctx.alice.id
    assert best["username"] == "alice"


async def test_submit_resolves_lookup_and_auto_fills_empty_target(ctx):
    client = _client(ctx)
    data = {
        "owner": "alice",
        "owner_username": "",
        "server": "web-01",
        "server_note": "already set",
        "hostname": "",
        "broken_ci": "",
        "plain": "hello",
    }
    r = client.post(f"/forms/{ctx.form_id}/submit", json=data)
    assert r.status_code == 200, r.text

    async with ctx.factory() as s:
        res = await s.execute(select(FormSubmission).where(FormSubmission.id == r.json()["id"]))
        sub = res.scalar_one()
    assert sub.data["owner"] == str(ctx.alice.id)
    assert sub.data["server"] == str(ctx.ci_id)
    # Auto-fill: empty target field is filled; a non-empty field is kept.
    assert sub.data["hostname"] == "web-01.acme.test"
    assert sub.data["server_note"] == "already set"
    assert sub.data["name"] == "web-01"
