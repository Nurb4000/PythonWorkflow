"""Self-service password reset: request link, set new password, token single use.

Exercises the real auth router over HTTP with real JWTs (no auth stubs):
  * unknown / inactive account gets the same generic message and no email,
  * a known account gets an email with a reset link that carries a token,
  * a weak new password is rejected by the password policy,
  * a valid reset changes the password, revokes old sessions, and the old
    password no longer works while the new one does,
  * a reset token can be used only once,
  * a random or email-verification token is rejected.
"""
import os
import tempfile
from urllib.parse import urlparse, parse_qs

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.auth import router as auth_router, PASSWORD_RESET_REQUEST_MESSAGE
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services.auth_service import auth_service, pwd_context
from app.services import email_service

PASSWORD = "StrongPass123!"
NEW_PASSWORD = "BrandNew456!"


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

        def make_user(name, active=True):
            return User(
                username=name, email=f"{name}@reset.test",
                password_hash=pwd_context.hash(PASSWORD), role="user",
                is_active=active, is_verified=True, tenant_id=tenant.id,
            )

        u = make_user("reset-user")
        inactive = make_user("reset-inactive", active=False)
        s.add_all([u, inactive])
        await s.commit()
        for row in (u, inactive):
            await s.refresh(row)

        app = FastAPI()
        app.include_router(auth_router)

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        client = TestClient(app)
        yield {
            "client": client,
            "factory": factory,
            "user_id": u.id,
            "inactive_id": inactive.id,
        }
    await eng.dispose()
    os.unlink(path)


def _capture_email(monkeypatch):
    sent = []

    def fake_send_email(to, subject, body, from_addr=None, html_body=None):
        sent.append({"to": to, "subject": subject, "body": body})
        return {"to": to, "subject": subject, "sent": True}

    monkeypatch.setattr(email_service, "send_email", fake_send_email)
    return sent


def _token_from_body(body: str) -> str:
    for line in body.splitlines():
        if "/reset-password?token=" in line:
            parsed = urlparse(line.strip())
            return parse_qs(parsed.query)["token"][0]
    raise AssertionError("no reset link in email body")


def test_forgot_password_unknown_email_is_generic(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    r = client.post("/auth/forgot-password", json={"email": "nobody@reset.test"})
    assert r.status_code == 200, r.text
    assert r.json()["message"] == PASSWORD_RESET_REQUEST_MESSAGE
    assert sent == []


def test_forgot_password_inactive_user_gets_no_email(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    r = client.post("/auth/forgot-password", json={"email": "reset-inactive@reset.test"})
    assert r.status_code == 200
    assert r.json()["message"] == PASSWORD_RESET_REQUEST_MESSAGE
    assert sent == []


def test_forgot_password_known_email_sends_link(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    r = client.post(
        "/auth/forgot-password",
        json={"email": "RESET-USER@reset.test"},
        headers={"Origin": "http://localhost:9000"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["message"] == PASSWORD_RESET_REQUEST_MESSAGE
    assert len(sent) == 1
    assert sent[0]["to"] == "reset-user@reset.test"
    assert "http://localhost:9000/reset-password?token=" in sent[0]["body"]
    assert _token_from_body(sent[0]["body"])


def test_reset_password_rejects_weak_and_invalid_tokens(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]
    r = client.post("/auth/reset-password", json={"token": "not-a-token", "new_password": NEW_PASSWORD})
    assert r.status_code == 400

    # An email verification token must not work as a reset token.
    verify_token = auth_service.create_verification_token(env["user_id"])
    r = client.post("/auth/reset-password", json={"token": verify_token, "new_password": NEW_PASSWORD})
    assert r.status_code == 400

    # A real reset token with a weak password is rejected by the policy.
    client.post("/auth/forgot-password", json={"email": "reset-user@reset.test"})
    token = _token_from_body(sent[0]["body"])
    r = client.post("/auth/reset-password", json={"token": token, "new_password": "weak"})
    assert r.status_code == 400
    # The password is unchanged, so the old one still works.
    assert client.post("/auth/login", data={"username": "reset-user", "password": PASSWORD}).status_code == 200


def test_reset_password_full_flow_and_single_use(env, monkeypatch):
    sent = _capture_email(monkeypatch)
    client = env["client"]

    login = client.post("/auth/login", data={"username": "reset-user", "password": PASSWORD})
    assert login.status_code == 200, login.text
    refresh_token = login.json()["refresh_token"]

    r = client.post("/auth/forgot-password", json={"email": "reset-user@reset.test"})
    assert r.status_code == 200
    token = _token_from_body(sent[-1]["body"])

    r = client.post("/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD})
    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Password reset successfully"

    # The old password no longer works; the new one does.
    assert client.post("/auth/login", data={"username": "reset-user", "password": PASSWORD}).status_code == 401
    r = client.post("/auth/login", data={"username": "reset-user", "password": NEW_PASSWORD})
    assert r.status_code == 200, r.text

    # Existing refresh tokens were revoked by the reset.
    r = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert r.status_code == 401

    # The same reset token cannot be used twice.
    r = client.post("/auth/reset-password", json={"token": token, "new_password": "AnotherPass789!"})
    assert r.status_code == 400
