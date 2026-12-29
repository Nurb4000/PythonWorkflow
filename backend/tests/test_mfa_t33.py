"""T3.3: TOTP MFA enrollment, enforcement at login and disable flow.

Exercises the real auth router over HTTP with real JWTs (no auth stubs):
  * enrollment: setup -> bad code rejected -> valid code enables MFA,
  * login with MFA user returns mfa_required + short-lived mfa_token (no access token),
  * mfa_token cannot be used as an access token,
  * verify with a valid next-step code returns tokens; replay of the same code fails,
  * disable needs password + code and clears the secret so login is password-only again,
  * an admin cannot switch MFA on for another user; an admin can reset it off.
"""
import os
import tempfile
import time

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.auth import router as auth_router
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services import mfa_service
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

        def make_user(name, role="user"):
            return User(
                username=name, email=f"{name}@mfa.test",
                password_hash=pwd_context.hash(PASSWORD), role=role,
                is_active=True, is_verified=True, tenant_id=tenant.id,
            )

        u = make_user("mfa-user")
        admin = make_user("mfa-admin", role="admin")
        other = make_user("mfa-other")
        s.add_all([u, admin, other])
        await s.commit()
        for row in (u, admin, other):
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
            "other_id": other.id,
            "admin_id": admin.id,
        }
    await eng.dispose()
    os.unlink(path)


def _login(client, username, password=PASSWORD):
    return client.post("/auth/login", data={"username": username, "password": password})


def _token(client, username):
    r = _login(client, username)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _enroll(client, username):
    """Enroll MFA for a user via the API; return (secret, auth headers)."""
    headers = {"Authorization": f"Bearer {_token(client, username)}"}
    setup = client.post("/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    code = mfa_service.totp_code(secret, time.time())
    enable = client.post("/auth/mfa/enable", headers=headers, json={"code": code})
    assert enable.status_code == 200, enable.text
    return secret, headers


def _secret_of(result):
    return result[0] if isinstance(result, tuple) else result


def _next_code(secret):
    """Code for the next 30-second step (strictly greater than the last used one)."""
    base = int(time.time() // mfa_service.PERIOD)
    return mfa_service.totp_code(secret, (base + 1) * mfa_service.PERIOD)


def test_totp_roundtrip_and_url():
    secret = mfa_service.generate_secret()
    assert len(secret) == 32
    code = mfa_service.totp_code(secret, 1_700_000_000)
    assert len(code) == 6 and code.isdigit()
    ok, counter = mfa_service.verify_totp(secret, code, timestamp=1_700_000_000)
    assert ok and counter == int(1_700_000_000 // 30)
    # Replay of the same step is rejected when last_counter is passed.
    ok2, _ = mfa_service.verify_totp(
        secret, code, timestamp=1_700_000_000, last_counter=counter
    )
    assert not ok2
    url = mfa_service.build_otpauth_url(secret, "alice")
    assert url.startswith("otpauth://totp/Instant%20Workflow:alice?secret=" + secret)


def test_setup_bad_code_rejected_then_enable_and_status(env):
    client = env["client"]
    headers = {"Authorization": f"Bearer {_token(client, 'mfa-user')}"}

    assert client.get("/auth/mfa/status", headers=headers).json() == {"mfa_enabled": False}

    setup = client.post("/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    body = setup.json()
    secret = body["secret"]
    assert body["otpauth_url"].startswith("otpauth://totp/")
    assert secret in body["otpauth_url"]

    # Malformed / wrong codes don't enable MFA.
    assert client.post("/auth/mfa/enable", headers=headers, json={"code": "123"}).status_code == 400
    assert client.post("/auth/mfa/enable", headers=headers, json={"code": "12x456"}).status_code == 400

    code = mfa_service.totp_code(secret, time.time())
    enabled = client.post("/auth/mfa/enable", headers=headers, json={"code": code})
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["mfa_enabled"] is True
    assert client.get("/auth/mfa/status", headers=headers).json() == {"mfa_enabled": True}

    # Setup is rejected while MFA is active.
    assert client.post("/auth/mfa/setup", headers=headers).status_code == 400


def test_login_challenge_verify_and_replay_rejection(env):
    client = env["client"]
    secret = _secret_of(_enroll(client, "mfa-user"))

    # Password alone does not return tokens.
    r = _login(client, "mfa-user")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mfa_required"] is True
    assert body["mfa_token"]
    assert "access_token" not in body and "refresh_token" not in body

    # The mfa_token cannot be used as an access token.
    mfa_headers = {"Authorization": f"Bearer {body['mfa_token']}"}
    assert client.get("/auth/me", headers=mfa_headers).status_code == 401
    assert client.get("/auth/mfa/status", headers=mfa_headers).status_code == 401

    # Wrong code fails.
    bad = client.post("/auth/mfa/verify", json={
        "mfa_token": body["mfa_token"], "code": "abcdef",
    })
    assert bad.status_code == 401

    # Valid next-step code returns real tokens.
    code = _next_code(secret)
    verified = client.post("/auth/mfa/verify", json={
        "mfa_token": body["mfa_token"], "code": code,
    })
    assert verified.status_code == 200, verified.text
    tokens = verified.json()
    assert tokens["access_token"] and tokens["refresh_token"]
    assert tokens["user"]["username"] == "mfa-user"
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200, me.text
    assert me.json()["mfa_enabled"] is True

    # Replaying the same code (even with a new mfa_token) is rejected.
    r2 = _login(client, "mfa-user")
    assert r2.json()["mfa_required"] is True
    replay = client.post("/auth/mfa/verify", json={
        "mfa_token": r2.json()["mfa_token"], "code": code,
    })
    assert replay.status_code == 401


def test_disable_requires_password_and_code_then_login_is_password_only(env):
    client = env["client"]
    secret, headers = _enroll(client, "mfa-user")
    # The enrollment consumed the current code; use the next step for disable.
    code = _next_code(secret)

    wrong_pw = client.post("/auth/mfa/disable", headers=headers, json={
        "password": "wrong-password", "code": code,
    })
    assert wrong_pw.status_code == 400
    wrong_code = client.post("/auth/mfa/disable", headers=headers, json={
        "password": PASSWORD, "code": "12x456",
    })
    assert wrong_code.status_code == 400

    disabled = client.post("/auth/mfa/disable", headers=headers, json={
        "password": PASSWORD, "code": code,
    })
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["mfa_enabled"] is False
    assert client.get("/auth/mfa/status", headers=headers).json() == {"mfa_enabled": False}

    # Login is password-only again and the secret was cleared.
    r = _login(client, "mfa-user")
    assert r.status_code == 200, r.text
    assert "access_token" in r.json() and "mfa_required" not in r.json()
    assert client.post("/auth/mfa/disable", headers=headers, json={
        "password": PASSWORD, "code": code,
    }).status_code == 400


def test_admin_cannot_enable_mfa_for_other_and_can_reset_it(env):
    client = env["client"]
    admin_token = _token(client, "mfa-admin")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    # Admin cannot switch MFA on for a user who has not enrolled.
    denied = client.put(
        f"/auth/users/{env['other_id']}",
        params={"mfa_enabled": "true"},
        headers=admin_headers,
        json={},
    )
    assert denied.status_code == 400, denied.text

    # Enroll the other user, then an admin reset switches it off and clears the secret.
    secret = _secret_of(_enroll(client, "mfa-other"))
    reset = client.put(
        f"/auth/users/{env['other_id']}",
        params={"mfa_enabled": "false"},
        headers=admin_headers,
        json={},
    )
    assert reset.status_code == 200, reset.text
    r = _login(client, "mfa-other")
    assert r.status_code == 200, r.text
    assert "access_token" in r.json()
    # The cleared secret is gone: MFA status is false and the old secret no longer works.
    other_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/auth/mfa/status", headers=other_headers).json() == {"mfa_enabled": False}
    assert client.post("/auth/mfa/enable", headers=other_headers, json={
        "code": mfa_service.totp_code(secret, time.time()),
    }).status_code == 400
