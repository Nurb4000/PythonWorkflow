"""T3.4: OIDC single sign-on (authorization code flow).

Covers:
  * admin config API (secret never returned, validation, role guard, persistence),
  * public provider list + login redirect (302 with state/nonce/redirect_uri),
  * callback: ID token signature/issuer/audience/nonce verification, auto-provision,
    one-time exchange code (replay rejected), exchange token not usable as access token,
  * error paths: IdP error, bad state, wrong nonce/audience, domain not allowed,
    auto-provision off.
All provider HTTP calls are mocked at the ``oidc_service`` boundary; ID tokens are
really signed (RS256) with a generated test key and verified through the real JWKS
code path.
"""
import base64
import os
import sqlite3
import tempfile
import time
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt as jose_jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from urllib.parse import urlparse, parse_qs

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.core.config import settings
from app.api.auth import router as auth_router
from app.api.oidc import router as oidc_router
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services import oidc_service
from app.services.auth_service import auth_service as auth_svc, pwd_context

ISSUER = "https://idp.test"
CLIENT_ID = "pw-client"
CLIENT_SECRET = "super-secret-client"
PASSWORD = "StrongPass123!"

# RSA key used to sign test ID tokens (real RS256).
_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_PEM = _PRIVATE_KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
)
_PUB = _PRIVATE_KEY.public_key().public_numbers()


def _b64(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


JWKS = {
    "keys": [{
        "kty": "RSA",
        "kid": "test-key",
        "use": "sig",
        "alg": "RS256",
        "n": _b64(_PUB.n),
        "e": _b64(_PUB.e),
    }]
}


def _id_token(claims: dict) -> str:
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "iat": now,
        "exp": now + 300,
        **claims,
    }
    return jose_jwt.encode(payload, _PRIVATE_PEM, algorithm="RS256", headers={"kid": "test-key"})


@pytest_asyncio.fixture()
async def env(monkeypatch):
    # Isolate global OIDC settings and restore them after the test.
    saved = {k: getattr(settings, k) for k in oidc_service.OIDC_SETTING_KEYS}
    for k in oidc_service.OIDC_SETTING_KEYS:
        setattr(settings, k, {"oidc_scopes": "openid email profile",
                              "oidc_auto_provision": True,
                              "oidc_default_role": "user",
                              "oidc_provider_name": "Single Sign-On",
                              "oidc_enabled": False}.get(k, ""))

    holder = {"id_token": None, "claims": None}

    async def fake_discover(issuer_url):
        return {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/authorize",
            "token_endpoint": ISSUER + "/token",
            "jwks_uri": ISSUER + "/jwks",
        }

    async def fake_exchange(metadata, code, redirect_uri):
        return {"id_token": holder["id_token"]}

    async def fake_jwks(metadata):
        return JWKS

    monkeypatch.setattr(oidc_service, "discover", fake_discover)
    monkeypatch.setattr(oidc_service, "exchange_code", fake_exchange)
    monkeypatch.setattr(oidc_service, "fetch_jwks", fake_jwks)

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="Acme", slug="default", is_active=True)
        s.add(tenant)
        await s.commit()
        await s.refresh(tenant)
        admin = User(
            username="admin", email="admin@example.com",
            password_hash=pwd_context.hash(PASSWORD), role="admin",
            is_active=True, is_verified=True, tenant_id=tenant.id,
        )
        normal = User(
            username="bob", email="bob@example.com",
            password_hash=pwd_context.hash(PASSWORD), role="user",
            is_active=True, is_verified=True, tenant_id=tenant.id,
        )
        inactive = User(
            username="carol", email="carol@example.com",
            password_hash=pwd_context.hash(PASSWORD), role="user",
            is_active=False, is_verified=True, tenant_id=tenant.id,
        )
        s.add_all([admin, normal, inactive])
        await s.commit()

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(oidc_router)

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)

    def login(username):
        r = client.post("/auth/login", data={"username": username, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    def configure(admin_token, **overrides):
        body = {
            "oidc_enabled": True,
            "oidc_issuer_url": ISSUER,
            "oidc_client_id": CLIENT_ID,
            "oidc_client_secret": CLIENT_SECRET,
            "oidc_scopes": "openid email profile",
            "oidc_allowed_domains": "",
            "oidc_auto_provision": True,
            "oidc_default_role": "user",
            "oidc_provider_name": "Corp SSO",
        }
        body.update(overrides)
        return client.put(
            "/admin/oidc/config",
            headers={"Authorization": f"Bearer {admin_token}"},
            json=body,
        )

    try:
        yield {
            "client": client,
            "factory": factory,
            "path": path,
            "holder": holder,
            "login": login,
            "configure": configure,
            "admin_token": login("admin"),
        }
    finally:
        await eng.dispose()
        os.unlink(path)
        for k, v in saved.items():
            setattr(settings, k, v)


def _start_login(client):
    """GET /auth/oidc/login and return (state, nonce) from the redirect."""
    r = client.get("/auth/oidc/login", follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    parsed = urlparse(loc)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == ISSUER + "/authorize"
    qs = parse_qs(parsed.query)
    assert qs["response_type"] == ["code"]
    assert qs["client_id"] == [CLIENT_ID]
    assert qs["scope"] == ["openid email profile"]
    state = qs["state"][0]
    payload = auth_svc.decode_token(state)
    assert payload and payload["type"] == "oidc_state"
    return state, payload["nonce"], qs["redirect_uri"][0]


def _callback(client, state, code="auth-code"):
    return client.get(
        f"/auth/oidc/callback?code={code}&state={state}", follow_redirects=False
    )


def _exchange_code_from_redirect(resp):
    assert resp.status_code == 302, resp.text
    loc = resp.headers["location"]
    assert "/sso-callback?code=" in loc
    return parse_qs(urlparse(loc).query)["code"][0]


def test_config_api_providers_and_validation(env):
    client = env["client"]
    admin_token = env["admin_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    # Disabled by default: no provider on the login page and login endpoint refuses.
    assert client.get("/auth/sso/providers").json() == {"providers": []}
    assert client.get("/auth/oidc/login", follow_redirects=False).status_code == 400

    # Non-admin cannot read or write the config.
    bob_headers = {"Authorization": f"Bearer {env['login']('bob')}"}
    assert client.get("/admin/oidc/config", headers=bob_headers).status_code == 403
    assert client.put("/admin/oidc/config", headers=bob_headers, json={"oidc_enabled": True}).status_code == 403

    # Enabling requires issuer, client id and secret.
    r = client.put("/admin/oidc/config", headers=admin_headers, json={
        "oidc_enabled": True, "oidc_issuer_url": ISSUER, "oidc_client_id": CLIENT_ID,
    })
    assert r.status_code == 400
    # Bad scheme / bad role are rejected.
    assert env["configure"](admin_token, oidc_issuer_url="ftp://idp.test").status_code == 400
    assert env["configure"](admin_token, oidc_default_role="superuser").status_code == 400

    saved = env["configure"](admin_token, oidc_allowed_domains="example.com")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["oidc_enabled"] is True
    assert body["has_client_secret"] is True
    assert body["configured"] is True
    assert body["oidc_provider_name"] == "Corp SSO"
    assert "oidc_client_secret" not in body
    # GET config never exposes the secret either.
    got = client.get("/admin/oidc/config", headers=admin_headers).json()
    assert "oidc_client_secret" not in got

    # Empty secret on update keeps the existing one.
    r2 = env["configure"](admin_token, oidc_client_secret="")
    assert r2.status_code == 200
    assert settings.oidc_client_secret == CLIENT_SECRET

    # The secret is encrypted at rest in system_settings.
    conn = sqlite3.connect(env["path"])
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key='oidc_client_secret'"
    ).fetchone()
    conn.close()
    assert row is not None and row[0] != CLIENT_SECRET

    # Login page now lists the provider.
    providers = client.get("/auth/sso/providers").json()["providers"]
    assert providers == [{"id": "oidc", "label": "Corp SSO"}]


def test_login_callback_provisions_user_and_exchange_is_one_time(env):
    client = env["client"]
    assert env["configure"](env["admin_token"]).status_code == 200
    holder = env["holder"]

    state, nonce, redirect_uri = _start_login(client)
    assert redirect_uri == "http://testserver/auth/oidc/callback"

    holder["id_token"] = _id_token({
        "sub": "sub-alice",
        "email": "alice@example.com",
        "name": "Alice Example",
        "preferred_username": "alice",
        "nonce": nonce,
    })
    callback = _callback(client, state)
    exchange = _exchange_code_from_redirect(callback)

    # The exchange token is purpose-scoped and cannot authenticate API calls.
    assert client.get(
        "/auth/me", headers={"Authorization": f"Bearer {exchange}"}
    ).status_code == 401

    r = client.post("/auth/oidc/exchange", json={"code": exchange})
    assert r.status_code == 200, r.text
    tokens = r.json()
    assert tokens["access_token"] and tokens["refresh_token"]
    assert tokens["user"]["username"] == "alice"
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"
    assert me.json()["role"] == "user"

    # The user exists locally, verified, with the subject bound.
    conn = sqlite3.connect(env["path"])
    row = conn.execute(
        "SELECT oidc_subject, is_verified, role FROM users WHERE email='alice@example.com'"
    ).fetchone()
    conn.close()
    assert row == ("sub-alice", 1, "user")

    # Replaying the same exchange code is rejected (single use).
    assert client.post("/auth/oidc/exchange", json={"code": exchange}).status_code == 401


def test_callback_binds_existing_user_and_rejects_errors(env):
    client = env["client"]
    assert env["configure"](env["admin_token"], oidc_allowed_domains="example.com").status_code == 200
    holder = env["holder"]

    # Existing user is matched by email and bound to the subject.
    state, nonce, _ = _start_login(client)
    holder["id_token"] = _id_token({
        "sub": "sub-bob", "email": "bob@example.com", "name": "Bob", "nonce": nonce,
    })
    exchange = _exchange_code_from_redirect(_callback(client, state))
    r = client.post("/auth/oidc/exchange", json={"code": exchange})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "bob"
    conn = sqlite3.connect(env["path"])
    row = conn.execute("SELECT oidc_subject FROM users WHERE username='bob'").fetchone()
    conn.close()
    assert row == ("sub-bob",)

    # Domain not allowed -> redirected back with an error.
    state, nonce, _ = _start_login(client)
    holder["id_token"] = _id_token({
        "sub": "sub-eve", "email": "eve@other.test", "nonce": nonce,
    })
    denied = _callback(client, state)
    assert denied.status_code == 302
    assert "sso-callback?error=" in denied.headers["location"]
    assert "domain" in denied.headers["location"].lower()

    # Inactive user -> redirected with an error.
    state, nonce, _ = _start_login(client)
    holder["id_token"] = _id_token({
        "sub": "sub-carol", "email": "carol@example.com", "nonce": nonce,
    })
    inactive = _callback(client, state)
    assert inactive.status_code == 302 and "error=" in inactive.headers["location"]

    # IdP error parameter -> redirected with the error.
    err = client.get(
        "/auth/oidc/callback?error=access_denied&error_description=User%20cancelled",
        follow_redirects=False,
    )
    assert err.status_code == 302 and "error=" in err.headers["location"]

    # Bad state / missing state -> 400.
    assert client.get("/auth/oidc/callback?code=x&state=garbage", follow_redirects=False).status_code == 400
    assert client.get("/auth/oidc/callback?code=x", follow_redirects=False).status_code == 400

    # Wrong nonce and wrong audience are rejected (ID token verification).
    state, nonce, _ = _start_login(client)
    holder["id_token"] = _id_token({
        "sub": "sub-alice", "email": "alice@example.com", "nonce": "wrong-nonce",
    })
    bad_nonce = _callback(client, state)
    assert bad_nonce.status_code == 400
    state, nonce, _ = _start_login(client)
    now = int(time.time())
    holder["id_token"] = jose_jwt.encode(
        {"iss": ISSUER, "aud": "someone-else", "sub": "sub-x",
         "email": "alice@example.com", "nonce": nonce, "iat": now, "exp": now + 300},
        _PRIVATE_PEM, algorithm="RS256", headers={"kid": "test-key"},
    )
    assert _callback(client, state).status_code == 400

    # Auto-provision off: unknown email is refused, existing still logs in.
    assert env["configure"](env["admin_token"], oidc_auto_provision=False).status_code == 200
    state, nonce, _ = _start_login(client)
    holder["id_token"] = _id_token({
        "sub": "sub-new", "email": "new@example.com", "nonce": nonce,
    })
    refused = _callback(client, state)
    assert refused.status_code == 302 and "error=" in refused.headers["location"]


@pytest.mark.asyncio
async def test_load_oidc_overrides_applies_persisted_config(db_session):
    from sqlalchemy import select
    from app.api.system_settings import set_setting
    from app.models.system_settings import SystemSetting

    keys = oidc_service.OIDC_SETTING_KEYS
    saved = {k: getattr(settings, k) for k in keys}
    try:
        for r in (await db_session.execute(select(SystemSetting).where(SystemSetting.key.in_(keys)))).scalars().all():
            await db_session.delete(r)
        await set_setting(db_session, "oidc_enabled", "true")
        await set_setting(db_session, "oidc_issuer_url", ISSUER)
        await set_setting(db_session, "oidc_client_id", CLIENT_ID)
        await set_setting(db_session, "oidc_client_secret", CLIENT_SECRET)
        await set_setting(db_session, "oidc_auto_provision", "false")
        await set_setting(db_session, "oidc_default_role", "staff")
        await db_session.commit()

        await oidc_service.load_oidc_overrides()

        assert settings.oidc_enabled is True
        assert settings.oidc_issuer_url == ISSUER
        assert settings.oidc_client_id == CLIENT_ID
        assert settings.oidc_client_secret == CLIENT_SECRET
        assert settings.oidc_auto_provision is False
        assert settings.oidc_default_role == "staff"
    finally:
        for r in (await db_session.execute(select(SystemSetting).where(SystemSetting.key.in_(keys)))).scalars().all():
            await db_session.delete(r)
        await db_session.commit()
        for k, v in saved.items():
            setattr(settings, k, v)
