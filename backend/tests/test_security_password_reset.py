"""Security regression tests: password reset link poisoning and rate limit (H2).

Before the fix, ``POST /auth/forgot-password`` built the reset link from the
request ``Origin`` header with no allowlist. An attacker could request a reset
for the victim with ``Origin: https://attacker.example``; the real email then
contained a valid reset token on the attacker's domain. The endpoint also had
no rate limit.

These tests drive the real auth router over HTTP with real JWTs.
"""
import os
import tempfile
from urllib.parse import parse_qs, urlparse

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api import auth as auth_module
from app.api.auth import PASSWORD_RESET_REQUEST_MESSAGE, router as auth_router
from app.core.config import settings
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
        tenant = Tenant(name="Acme", slug="acme", is_active=True)
        s.add(tenant)
        await s.commit()
        await s.refresh(tenant)
        user = User(
            username="h2-user",
            email="h2-user@reset.test",
            password_hash=pwd_context.hash(PASSWORD),
            role="user",
            is_active=True,
            is_verified=True,
            tenant_id=tenant.id,
        )
        s.add(user)
        await s.commit()

        app = FastAPI()
        app.include_router(auth_router)

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        client = TestClient(app)
        auth_module.reset_password_reset_rate_limit_state()
        yield {"client": client, "user_id": user.id}
    auth_module.reset_password_reset_rate_limit_state()
    await eng.dispose()
    os.unlink(path)


def _capture_email(monkeypatch):
    sent = []

    def fake_send_email(to, subject, body, from_addr=None, html_body=None):
        sent.append({"to": to, "subject": subject, "body": body})
        return {"to": to, "subject": subject, "sent": True}

    monkeypatch.setattr(email_service, "send_email", fake_send_email)
    return sent


def _reset_link(body: str) -> str:
    for line in body.splitlines():
        if "/reset-password?token=" in line:
            return line.strip()
    raise AssertionError("no reset link in email body")


def test_untrusted_origin_is_not_used_for_reset_link(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]

    r = client.post(
        "/auth/forgot-password",
        json={"email": "h2-user@reset.test"},
        headers={"Origin": "https://attacker.example"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["message"] == PASSWORD_RESET_REQUEST_MESSAGE
    assert len(sent) == 1
    link = _reset_link(sent[0]["body"])
    assert "attacker.example" not in link
    # Falls back to the API host when no FRONTEND_URL is configured.
    parsed = urlparse(link)
    assert parsed.netloc == "testserver"
    assert parse_qs(parsed.query).get("token")


def test_allowed_cors_origin_is_used_for_reset_link(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]

    r = client.post(
        "/auth/forgot-password",
        json={"email": "h2-user@reset.test"},
        headers={"Origin": "http://localhost:9000"},
    )
    assert r.status_code == 200, r.text
    assert _reset_link(sent[0]["body"]).startswith("http://localhost:9000/reset-password?token=")


def test_configured_frontend_url_wins_over_origin(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    monkeypatch.setattr(settings, "frontend_url", "https://workflow.example.com/")

    r = client.post(
        "/auth/forgot-password",
        json={"email": "h2-user@reset.test"},
        headers={"Origin": "https://attacker.example"},
    )
    assert r.status_code == 200, r.text
    link = _reset_link(sent[0]["body"])
    assert link.startswith("https://workflow.example.com/reset-password?token=")
    assert "attacker.example" not in link


def test_forgot_password_is_rate_limited_per_ip(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    limit = auth_module.PASSWORD_RESET_IP_MAX

    for i in range(limit):
        r = client.post("/auth/forgot-password", json={"email": f"nobody{i}@reset.test"})
        assert r.status_code == 200, r.text

    r = client.post("/auth/forgot-password", json={"email": "h2-user@reset.test"})
    assert r.status_code == 429
    # The limited request must not send an email either.
    assert len(sent) == 0
