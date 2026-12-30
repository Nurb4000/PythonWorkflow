"""Security regression tests: credentials in JSON body, not query strings (H11).

The login/registration frontend sent the new password as URL query parameters
(``POST /auth/register?username=...&password=...``), which puts secrets into
access logs, browser history and referrer headers. The endpoints now accept the
credentials from the JSON body; query parameters remain supported for old
clients.
"""
import json
import os
import tempfile
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api import auth as auth_module
from app.api.auth import get_current_admin, router as auth_router
from app.core.database import Base, get_db
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services import email_service
from app.services.auth_service import pwd_context

PASSWORD = "StrongPass123!"


@pytest_asyncio.fixture()
async def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="Acme", slug="h11-acme", is_active=True)
        s.add(tenant)
        await s.commit()
        await s.refresh(tenant)
        admin = User(
            username="h11-admin",
            email="h11-admin@test.local",
            password_hash=pwd_context.hash(PASSWORD),
            role="admin",
            is_active=True,
            is_verified=True,
            tenant_id=tenant.id,
        )
        s.add(admin)
        await s.commit()
        await s.refresh(admin)

        app = FastAPI()
        app.include_router(auth_router)
        app.dependency_overrides[get_current_admin] = lambda: admin

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        client = TestClient(app)
        auth_module.reset_password_reset_rate_limit_state()
        yield {"client": client, "factory": factory, "tenant_id": tenant.id}
    await eng.dispose()
    os.unlink(path)


@pytest.fixture(autouse=True)
def _stub_email(monkeypatch):
    def fake_send_email(to, subject, body, from_addr=None, html_body=None):
        return {"to": to, "subject": subject, "sent": True}

    monkeypatch.setattr(email_service, "send_email", fake_send_email)


def _suffix():
    return uuid.uuid4().hex[:8]


def test_register_accepts_credentials_in_json_body(env):
    name = f"h11body{_suffix()}"
    r = env["client"].post(
        "/auth/register",
        json={
            "username": name,
            "email": f"{name}@test.local",
            "password": PASSWORD,
            "full_name": "Body User",
            "department": "Ops",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == name

    import asyncio

    # Query the DB through a short-lived engine loop.
    async def _fetch():
        async with env["factory"]() as s:
            u = (await s.execute(select(User).where(User.username == name))).scalar_one_or_none()
            return u is not None, (u.custom_data or {}) if u else {}

    exists, custom = asyncio.run(_fetch())
    assert exists is True
    # Extra body fields become custom_data; credentials are never stored there.
    assert custom.get("department") == "Ops"
    assert "password" not in custom


def test_register_still_accepts_query_params_for_old_clients(env):
    name = f"h11query{_suffix()}"
    r = env["client"].post(
        "/auth/register",
        params={"username": name, "email": f"{name}@test.local", "password": PASSWORD},
    )
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == name


def test_register_requires_credentials(env):
    r = env["client"].post("/auth/register", json={"username": "only-name"})
    assert r.status_code == 422


def test_admin_create_user_accepts_credentials_and_role_in_body(env):
    name = f"h11admin{_suffix()}"
    r = env["client"].post(
        "/auth/users",
        json={
            "username": name,
            "email": f"{name}@test.local",
            "password": PASSWORD,
            "full_name": "Dev User",
            "role": "developer",
            "team": "Platform",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()["user"]
    assert body["role"] == "developer"

    import asyncio

    async def _fetch():
        async with env["factory"]() as s:
            u = (await s.execute(select(User).where(User.username == name))).scalar_one()
            return u.role, (u.custom_data or {})

    role, custom = asyncio.run(_fetch())
    assert role == "developer"
    assert custom.get("team") == "Platform"
    assert "password" not in custom and "role" not in custom
