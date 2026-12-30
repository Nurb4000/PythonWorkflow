"""Security regression tests: smaller items from the second review.

Covers:
* `/schedules/status` now requires a developer/admin login.
* Webhook idempotency keys are scoped per workflow.
* Branding logo upload rejects SVG, oversized files and content that does not
  match its extension, and logo responses carry safe headers.
* Security headers (nosniff / frame deny / referrer policy) on API responses.
* LDAP username is escaped in the bind DN and the search filter.
* Self-registration is rate limited per client IP.
"""
import tempfile
import types
import uuid

import pytest
from fastapi import HTTPException, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.api.webhooks as webhooks_module
import app.api.auth as auth_module
from app.api.auth import register as register_endpoint
from app.api.auth import get_current_developer
from app.api import system_settings as settings_module
from app.core.database import Base
from app.models.auth import User
from app.models.schemas import Workflow
from app.services import ldap_service as ldap_module
from app.services.auth_service import auth_service


# --------------------------------------------------------------------------- #
# /schedules/status auth
# --------------------------------------------------------------------------- #
def test_schedule_status_requires_auth():
    app = FastAPI()
    app.include_router(webhooks_module.router)
    client = TestClient(app)

    r = client.get("/schedules/status")
    assert r.status_code == 401

    app.dependency_overrides[get_current_developer] = lambda: types.SimpleNamespace(
        id=1, role="developer", roles=[]
    )
    r = client.get("/schedules/status")
    assert r.status_code == 200, r.text
    assert "active_schedules" in r.json()


# --------------------------------------------------------------------------- #
# Idempotency key scoped per workflow
# --------------------------------------------------------------------------- #
def test_idempotency_key_is_scoped_by_workflow():
    assert webhooks_module._idempotency_cache_key(1, "abc") == "1:abc"
    assert webhooks_module._idempotency_cache_key(1, "abc") != webhooks_module._idempotency_cache_key(2, "abc")


@pytest.fixture
async def webhook_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        session.add_all([
            Workflow(id=101, name="wf101", is_active=True),
            Workflow(id=102, name="wf102", is_active=True),
        ])
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_same_idempotency_key_runs_other_workflow(webhook_db, monkeypatch):
    saved_cache = webhooks_module._idempotency_cache.copy()
    webhooks_module._idempotency_cache.clear()
    monkeypatch.setattr(webhooks_module, "_check_rate_limit", lambda key: None)
    monkeypatch.setattr(webhooks_module, "verify_webhook_secret", lambda secret: None)

    run_ids = iter([500, 501])
    calls = []

    class _FakeScheduler:
        async def trigger_webhook(self, workflow_id, payload):
            calls.append(workflow_id)
            return types.SimpleNamespace(id=next(run_ids))

    monkeypatch.setattr(webhooks_module, "scheduler_service", _FakeScheduler())
    try:
        r1 = await webhooks_module.webhook_trigger(
            workflow_id=101, payload={}, x_webhook_secret="s", x_forwarded_for=None,
            x_idempotency_key="same-key", request=None, db=webhook_db,
        )
        assert r1["run_id"] == 500
        assert calls == [101]

        # Same key on a DIFFERENT workflow must execute that workflow, not replay 101.
        r2 = await webhooks_module.webhook_trigger(
            workflow_id=102, payload={}, x_webhook_secret="s", x_forwarded_for=None,
            x_idempotency_key="same-key", request=None, db=webhook_db,
        )
        assert r2["run_id"] == 501
        assert calls == [101, 102]

        # Same key on the SAME workflow replays.
        r3 = await webhooks_module.webhook_trigger(
            workflow_id=101, payload={}, x_webhook_secret="s", x_forwarded_for=None,
            x_idempotency_key="same-key", request=None, db=webhook_db,
        )
        assert r3.get("idempotent") is True
        assert r3["run_id"] == 500
        assert calls == [101, 102]
    finally:
        webhooks_module._idempotency_cache.clear()
        webhooks_module._idempotency_cache.update(saved_cache)


# --------------------------------------------------------------------------- #
# Branding logo upload and headers
# --------------------------------------------------------------------------- #
class _Upload:
    def __init__(self, filename, content):
        self.filename = filename
        self._content = content

    async def read(self):
        return self._content


def _fake_admin():
    return types.SimpleNamespace(id=1, role="admin", roles=[])


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.mark.asyncio
async def test_logo_upload_rejects_svg_and_bad_files(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_module, "BRANDING_DIR", str(tmp_path))
    monkeypatch.setattr(settings_module, "set_setting", _async_ok)

    with pytest.raises(HTTPException) as exc:
        await settings_module.upload_branding_logo(
            file=_Upload("logo.svg", b"<svg onload=alert(1)>"),
            current_user=_fake_admin(), db=None,
        )
    assert exc.value.status_code == 400

    # Content does not match a .png extension.
    with pytest.raises(HTTPException) as exc:
        await settings_module.upload_branding_logo(
            file=_Upload("logo.png", b"<html>not an image</html>"),
            current_user=_fake_admin(), db=None,
        )
    assert exc.value.status_code == 400

    # Oversized file.
    with pytest.raises(HTTPException) as exc:
        await settings_module.upload_branding_logo(
            file=_Upload("logo.png", PNG_BYTES + b"\x00" * settings_module.MAX_BRANDING_LOGO_BYTES),
            current_user=_fake_admin(), db=None,
        )
    assert exc.value.status_code == 400

    # Valid PNG works and is written.
    res = await settings_module.upload_branding_logo(
        file=_Upload("logo.png", PNG_BYTES),
        current_user=_fake_admin(), db=None,
    )
    assert res["message"] == "Logo uploaded"
    assert (tmp_path / "logo.png").read_bytes() == PNG_BYTES


async def _async_ok(*args, **kwargs):
    return None


def test_security_headers_on_api_responses():
    from app.main import app

    app.dependency_overrides.clear()
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/health")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


# --------------------------------------------------------------------------- #
# LDAP escaping
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_ldap_username_is_escaped(monkeypatch):
    from ldap3.utils.conv import escape_filter_chars
    from ldap3.utils.dn import escape_rdn

    captured = {}

    class FakeConnection:
        def __init__(self, server, user=None, password=None, authentication=None, auto_bind=None):
            captured["user"] = user
            self.entries = []

        def search(self, search_base=None, search_filter=None, search_scope=None, attributes=None):
            captured["filter"] = search_filter

        def unbind(self):
            pass

    service = ldap_module.LDAPService()
    monkeypatch.setattr(ldap_module, "Connection", FakeConnection)
    monkeypatch.setattr(service, "_get_server", lambda url: object())

    username = "x)(uid=*"
    await service.authenticate(
        "ldap://example", "dc=example,dc=com", "", "", username, "pw", "uid"
    )

    assert captured["user"] == f"uid={escape_rdn(username)},dc=example,dc=com"
    assert captured["filter"] == f"(uid={escape_filter_chars(username)})"
    assert ")(uid=*" not in captured["filter"]


# --------------------------------------------------------------------------- #
# Registration rate limit
# --------------------------------------------------------------------------- #
class _FakeRequest:
    def __init__(self, client_host="10.1.1.1"):
        self.client = types.SimpleNamespace(host=client_host)
        self.url = "http://testserver/auth/register"

    async def json(self):
        return {}


class _FakeUser:
    id = 1
    username = "u"
    email = "u@test.local"
    role = "user"
    is_verified = False


@pytest.mark.asyncio
async def test_self_registration_is_rate_limited(monkeypatch):
    async def fake_create_user(db=None, **kwargs):
        return _FakeUser()

    monkeypatch.setattr(auth_service, "create_user", fake_create_user)
    monkeypatch.setattr(auth_service, "create_verification_token", lambda uid: "tok")
    monkeypatch.setattr("app.services.email_service.send_email", lambda *a, **k: {"sent": False})

    req = _FakeRequest()
    for i in range(auth_module.REGISTER_IP_MAX):
        r = await register_endpoint(
            req, username=f"user{i}", email=f"user{i}@test.local", password="StrongPass123!"
        )
        assert r["user"]["username"] == "u"

    with pytest.raises(HTTPException) as exc:
        await register_endpoint(
            req, username="overflow", email="overflow@test.local", password="StrongPass123!"
        )
    assert exc.value.status_code == 429


# --------------------------------------------------------------------------- #
# Role checks, AI health auth, health error details
# --------------------------------------------------------------------------- #
def test_has_role_supports_secondary_admin_role():
    from app.api.auth import has_role

    secondary = types.SimpleNamespace(role="user", roles=["admin"])
    primary = types.SimpleNamespace(role="admin", roles=[])
    stub = types.SimpleNamespace(role="admin")  # no roles attribute
    plain = types.SimpleNamespace(role="user", roles=[])
    assert has_role(secondary, "admin") is True
    assert has_role(primary, "admin") is True
    assert has_role(stub, "admin") is True
    assert has_role(plain, "admin") is False


def test_ai_health_requires_auth():
    from app.api import ai as ai_module

    app = FastAPI()
    app.include_router(ai_module.router)
    client = TestClient(app)
    r = client.get("/ai/health")
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_readiness_hides_raw_database_error(monkeypatch):
    import json as _json
    import app.main as main_module

    class _BoomSession:
        async def __aenter__(self):
            raise RuntimeError("password authentication failed for user secret")

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(main_module, "async_session_factory", lambda: _BoomSession())
    resp = await main_module.readiness()
    assert resp.status_code == 503
    body = _json.loads(resp.body)
    assert body["detail"] == "database unavailable"
    assert "secret" not in _json.dumps(body)


# --------------------------------------------------------------------------- #
# Self-registration switch, trusted proxies default, SSRF multicast
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_self_registration_can_be_disabled(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "allow_self_registration", False)
    req = _FakeRequest()
    with pytest.raises(HTTPException) as exc:
        await register_endpoint(
            req, username="closed", email="closed@test.local", password="StrongPass123!"
        )
    assert exc.value.status_code == 403
    assert "disabled" in exc.value.detail.lower()


def test_trusted_proxies_default_excludes_generic_lan_ranges():
    from app.core.config import Settings

    default = Settings.model_fields["trusted_proxies"].default
    parts = {p.strip() for p in default.split(",")}
    assert "10.0.0.0/8" not in parts
    assert "192.168.0.0/16" not in parts
    assert {"127.0.0.1", "::1", "testclient"} <= parts


def test_ssrf_blocks_multicast_and_unspecified():
    import ipaddress
    from app.services.step_executors import _is_private_ip, _is_safe_url

    for addr in ("224.0.0.1", "239.255.255.250", "ff02::1", "0.0.0.0", "::"):
        assert _is_private_ip(ipaddress.ip_address(addr)) is True, addr
    assert _is_safe_url("http://224.0.0.1/") is False
    assert _is_safe_url("http://[ff02::1]/") is False


# --------------------------------------------------------------------------- #
# H10: user payloads expose secondary roles; UI helper logic is tested in
# frontend/src/utils/roles.test.ts.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_user_payloads_include_secondary_roles(monkeypatch):
    user = types.SimpleNamespace(
        id=5, username="multi", email="m@test.local", role="user",
        roles=["developer"], full_name="Multi", is_active=True,
        mfa_enabled=False, groups=[],
    )

    async def fake_issue_refresh(db, uid):
        return "refresh-token"

    monkeypatch.setattr(auth_service, "issue_refresh_token", fake_issue_refresh)
    tokens = await auth_module._issue_login_tokens(None, user)
    assert tokens["user"]["role"] == "user"
    assert tokens["user"]["roles"] == ["developer"]

    async def fake_tenants(db, u):
        return []

    monkeypatch.setattr(auth_module, "list_member_tenants", fake_tenants)
    me = await auth_module.get_current_user_info(user=user, db=None)
    assert me["role"] == "user"
    assert me["roles"] == ["developer"]
