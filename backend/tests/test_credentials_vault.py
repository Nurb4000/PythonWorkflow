"""Credentials vault regression tests.

Covers:
  * encrypted storage (ciphertext at rest, never returned by API/service output);
  * tenant isolation for service and API functions (list/get/update/rotate/delete);
  * duplicate names per tenant and same name in another tenant;
  * auth header generation for bearer, basic and api_key credentials;
  * secret rotation updates the decrypted value and last_rotated_at;
  * api_call step execution resolves credential_name in the run tenant, adds
    the auth header only to the request, and never writes the secret into the
    step definition or output.
"""
import base64
import json
import os
import tempfile
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api import credentials as cred_api
from app.core.database import Base
from app.models.auth import User
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services import credential_service as csvc
from app.services.step_executors import APICallExecutor, _PinnedTarget
from app.utils.secret_encryption import decrypt_secret, inspect_secret_value


@pytest_asyncio.fixture()
async def ctx():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path}", poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as s:
            acme = Tenant(name="Acme", slug="acme", is_active=True)
            globex = Tenant(name="Globex", slug="globex", is_active=True)
            s.add_all([acme, globex])
            await s.commit()
            await s.refresh(acme)
            await s.refresh(globex)

            acme_admin = User(
                username="acme-admin", email="admin@acme.test", password_hash="x",
                role="admin", is_active=True, is_verified=True, tenant_id=acme.id,
            )
            globex_admin = User(
                username="globex-admin", email="admin@globex.test", password_hash="x",
                role="admin", is_active=True, is_verified=True, tenant_id=globex.id,
            )
            acme_dev = User(
                username="acme-dev", email="dev@acme.test", password_hash="x",
                role="developer", is_active=True, is_verified=True, tenant_id=acme.id,
            )
            s.add_all([acme_admin, globex_admin, acme_dev])
            await s.commit()
            for user in (acme_admin, globex_admin, acme_dev):
                await s.refresh(user)
            yield {
                "session": s,
                "acme": acme,
                "globex": globex,
                "acme_admin": acme_admin,
                "globex_admin": globex_admin,
                "acme_dev": acme_dev,
            }
    finally:
        await engine.dispose()
        try:
            os.unlink(path)
        except OSError:
            pass


@pytest.mark.asyncio
async def test_create_encrypts_secret_and_serializes_without_value(ctx):
    s, acme = ctx["session"], ctx["acme"]
    cred = await csvc.create_credential(
        s, acme.id, {"name": "billing-api", "auth_type": "bearer", "secret": "s3cret-token"},
        created_by=ctx["acme_admin"].id,
    )
    assert cred.secret_encrypted != "s3cret-token"
    assert inspect_secret_value(cred.secret_encrypted) == "current_key"
    assert decrypt_secret(cred.secret_encrypted) == "s3cret-token"
    serialized = csvc.serialize_credential(cred)
    assert serialized["has_secret"] is True
    assert "secret" not in serialized
    assert "s3cret-token" not in json.dumps(serialized)
    assert serialized["auth_type"] == "bearer"


@pytest.mark.asyncio
async def test_auth_headers_for_all_types(ctx):
    s, acme = ctx["session"], ctx["acme"]
    bearer = await csvc.create_credential(
        s, acme.id, {"name": "bearer1", "auth_type": "bearer", "secret": "tok"}
    )
    assert csvc.resolve_auth_headers(bearer) == {"Authorization": "Bearer tok"}

    basic = await csvc.create_credential(
        s, acme.id, {"name": "basic1", "auth_type": "basic", "username": "alice", "secret": "pw"}
    )
    expected = base64.b64encode(b"alice:pw").decode("ascii")
    assert csvc.resolve_auth_headers(basic) == {"Authorization": f"Basic {expected}"}

    api_key = await csvc.create_credential(
        s, acme.id, {"name": "key1", "auth_type": "api_key", "secret": "k1"}
    )
    assert api_key.header_name == "X-API-Key"
    assert csvc.resolve_auth_headers(api_key) == {"X-API-Key": "k1"}

    custom = await csvc.create_credential(
        s, acme.id,
        {"name": "key2", "auth_type": "api_key", "header_name": "X-Custom", "secret": "k2"},
    )
    assert csvc.resolve_auth_headers(custom) == {"X-Custom": "k2"}


@pytest.mark.asyncio
async def test_validation_and_duplicate_names(ctx):
    s, acme, globex = ctx["session"], ctx["acme"], ctx["globex"]
    with pytest.raises(csvc.CredentialValidationError):
        await csvc.create_credential(s, acme.id, {"name": "no-secret", "auth_type": "bearer"})
    with pytest.raises(csvc.CredentialValidationError):
        await csvc.create_credential(s, acme.id, {"name": "bad type", "secret": "x"})
    with pytest.raises(csvc.CredentialValidationError):
        await csvc.create_credential(s, acme.id, {"name": "bad-auth", "auth_type": "digest", "secret": "x"})
    with pytest.raises(csvc.CredentialValidationError):
        await csvc.create_credential(s, acme.id, {"name": "basic-no-user", "auth_type": "basic", "secret": "x"})

    await csvc.create_credential(s, acme.id, {"name": "shared-name", "secret": "a"})
    with pytest.raises(csvc.CredentialNameConflict):
        await csvc.create_credential(s, acme.id, {"name": "shared-name", "secret": "b"})
    # Another tenant can use the same name.
    globex_cred = await csvc.create_credential(s, globex.id, {"name": "shared-name", "secret": "g"})
    assert globex_cred.tenant_id == globex.id


@pytest.mark.asyncio
async def test_rotate_and_update_credential(ctx):
    s, acme = ctx["session"], ctx["acme"]
    cred = await csvc.create_credential(s, acme.id, {"name": "rotate-me", "secret": "old"})
    old_cipher = cred.secret_encrypted
    rotated = await csvc.rotate_credential(s, acme.id, cred.id, "new")
    assert rotated.secret_encrypted != old_cipher
    assert rotated.last_rotated_at is not None
    assert csvc.resolve_auth_headers(rotated) == {"Authorization": "Bearer new"}
    with pytest.raises(csvc.CredentialValidationError):
        await csvc.rotate_credential(s, acme.id, cred.id, "")

    updated = await csvc.update_credential(
        s, acme.id, cred.id, {"description": "updated", "auth_type": "api_key", "header_name": "X-Token"}
    )
    assert updated.description == "updated"
    assert updated.auth_type == "api_key"
    assert csvc.resolve_auth_headers(updated) == {"X-Token": "new"}


@pytest.mark.asyncio
async def test_tenant_isolation_service_and_api(ctx):
    s = ctx["session"]
    acme, globex = ctx["acme"], ctx["globex"]
    acme_cred = await csvc.create_credential(s, acme.id, {"name": "acme-only", "secret": "acme-secret"})
    globex_cred = await csvc.create_credential(s, globex.id, {"name": "globex-only", "secret": "globex-secret"})

    acme_items = await csvc.list_credentials(s, acme.id)
    assert [c.name for c in acme_items] == ["acme-only"]
    assert await csvc.get_credential(s, globex.id, acme_cred.id) is None
    assert await csvc.update_credential(s, globex.id, acme_cred.id, {"description": "x"}) is None
    assert await csvc.rotate_credential(s, globex.id, acme_cred.id, "hacked") is None
    assert await csvc.delete_credential(s, globex.id, acme_cred.id) is False

    # Direct API calls use the caller tenant.
    listing = await cred_api.list_credentials(current_user=ctx["globex_admin"], db=s)
    assert [item["name"] for item in listing["items"]] == ["globex-only"]
    with pytest.raises(HTTPException) as exc:
        await cred_api.get_credential(acme_cred.id, current_user=ctx["globex_admin"], db=s)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await cred_api.rotate_credential(acme_cred.id, {"secret": "hacked"}, current_user=ctx["globex_admin"], db=s)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await cred_api.delete_credential(acme_cred.id, current_user=ctx["globex_admin"], db=s)
    assert exc.value.status_code == 404

    created = await cred_api.create_credential(
        {"name": "via-api", "auth_type": "bearer", "secret": "api-secret"},
        current_user=ctx["acme_dev"], db=s,
    )
    assert created["credential"]["name"] == "via-api"
    assert "api-secret" not in json.dumps(created)
    rotated = await cred_api.rotate_credential(
        created["credential"]["id"], {"secret": "api-secret-2"}, current_user=ctx["acme_dev"], db=s,
    )
    assert rotated["message"] == "Credential rotated"
    assert "api-secret-2" not in json.dumps(rotated)
    deleted = await cred_api.delete_credential(
        globex_cred.id, current_user=ctx["globex_admin"], db=s,
    )
    assert deleted["message"] == "Credential deleted"


class _FakeResponse:
    def __init__(self, status_code=200, text='{"ok": true}', headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {"content-type": "application/json"}

    def json(self):
        return {"ok": True}


class _FakeClient:
    def __init__(self, seen):
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, **kwargs):
        self._seen.append(kwargs)
        return _FakeResponse()


def _patch_http(monkeypatch, seen):
    monkeypatch.setattr(
        "app.services.step_executors._resolve_safe_target",
        lambda url, allow_loopback=False: _PinnedTarget(
            url=url, host_header="api.example.com", extensions={}
        ),
    )
    monkeypatch.setattr(
        "app.services.step_executors.httpx.AsyncClient",
        lambda *a, **k: _FakeClient(seen),
    )


async def _make_run(s, tenant, name="cred-wf"):
    wf = Workflow(tenant_id=tenant.id, name=name, is_active=True)
    s.add(wf)
    await s.flush()
    run = WorkflowRun(tenant_id=tenant.id, workflow_id=wf.id, status="running", input_data={})
    s.add(run)
    await s.commit()
    await s.refresh(run)
    return run


@pytest.mark.asyncio
async def test_api_call_uses_named_credential_without_storing_secret(ctx, monkeypatch):
    s = ctx["session"]
    acme = ctx["acme"]
    await csvc.create_credential(s, acme.id, {"name": "run-cred", "auth_type": "bearer", "secret": "run-secret"})
    run = await _make_run(s, acme)
    seen = []
    _patch_http(monkeypatch, seen)
    definition = {
        "method": "POST",
        "url": "https://api.example.com/hook",
        "credential_name": "run-cred",
        "headers": {"Authorization": "Bearer inline", "Content-Type": "application/json"},
        "body": {"ok": True},
    }
    result = await APICallExecutor().execute(
        {"_workflow_run_id": run.id}, definition, db=s
    )
    assert result["status_code"] == 200
    assert seen[0]["headers"]["Authorization"] == "Bearer run-secret"
    assert definition["credential_name"] == "run-cred"
    assert "run-secret" not in json.dumps(definition)
    assert "run-secret" not in json.dumps(result)


@pytest.mark.asyncio
async def test_api_call_credential_is_tenant_scoped_and_requires_run(ctx, monkeypatch):
    s = ctx["session"]
    acme, globex = ctx["acme"], ctx["globex"]
    await csvc.create_credential(s, acme.id, {"name": "acme-cred", "secret": "acme-secret"})
    globex_run = await _make_run(s, globex, name="globex-wf")
    seen = []
    _patch_http(monkeypatch, seen)
    with pytest.raises(ValueError, match="not found in the run tenant"):
        await APICallExecutor().execute(
            {"_workflow_run_id": globex_run.id},
            {"method": "GET", "url": "https://api.example.com/x", "credential_name": "acme-cred"},
            db=s,
        )
    with pytest.raises(ValueError, match="requires a workflow run context"):
        await APICallExecutor().execute(
            {},
            {"method": "GET", "url": "https://api.example.com/x", "credential_name": "acme-cred"},
            db=s,
        )
    assert seen == []


class _TokenResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._payload


class _OAuthClient:
    """Fake async HTTP client with queued token and API responses."""

    def __init__(self, seen, token_responses, api_responses=None):
        self._seen = seen
        self._token = list(token_responses)
        self._api = list(api_responses or [])

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, **kwargs):
        self._seen.append(kwargs)
        if kwargs.get("data"):
            return self._token.pop(0)
        if self._api:
            return self._api.pop(0)
        return _FakeResponse()


def _patch_oauth_http(monkeypatch, client):
    monkeypatch.setattr(
        "app.services.step_executors._resolve_safe_target",
        lambda url, allow_loopback=False: _PinnedTarget(
            url=url, host_header="api.example.com", extensions={}
        ),
    )
    monkeypatch.setattr(
        "app.services.step_executors.httpx.AsyncClient",
        lambda *a, **k: client,
    )


@pytest.mark.asyncio
async def test_oauth2_credential_validation_and_serialization(ctx):
    s, acme = ctx["session"], ctx["acme"]
    base = {"name": "oauth-bad", "auth_type": "oauth2", "secret": "client-secret"}
    with pytest.raises(csvc.CredentialValidationError, match="token_url is required"):
        await csvc.create_credential(s, acme.id, {**base, "client_id": "cid"})
    with pytest.raises(csvc.CredentialValidationError, match="http or https"):
        await csvc.create_credential(
            s, acme.id, {**base, "token_url": "ftp://auth.example.com/token", "client_id": "cid"}
        )
    with pytest.raises(csvc.CredentialValidationError, match="client_id is required"):
        await csvc.create_credential(
            s, acme.id, {**base, "token_url": "https://auth.example.com/token"}
        )

    cred = await csvc.create_credential(
        s,
        acme.id,
        {
            "name": "oauth-ok",
            "auth_type": "oauth2",
            "token_url": "https://auth.example.com/oauth/token",
            "client_id": "orders-client",
            "scope": "read:orders",
            "secret": "client-secret",
        },
    )
    assert cred.auth_type == "oauth2"
    assert cred.secret_encrypted != "client-secret"
    assert inspect_secret_value(cred.secret_encrypted) == "current_key"
    serialized = csvc.serialize_credential(cred)
    assert serialized["token_url"] == "https://auth.example.com/oauth/token"
    assert serialized["client_id"] == "orders-client"
    assert serialized["scope"] == "read:orders"
    assert serialized["has_secret"] is True
    assert serialized["has_cached_token"] is False
    assert "client-secret" not in json.dumps(serialized)
    with pytest.raises(csvc.CredentialValidationError, match="async token resolution"):
        csvc.resolve_auth_headers(cred)


@pytest.mark.asyncio
async def test_oauth2_token_fetch_cache_refresh_and_errors(ctx, monkeypatch):
    s, acme = ctx["session"], ctx["acme"]
    cred = await csvc.create_credential(
        s,
        acme.id,
        {
            "name": "oauth-cache",
            "auth_type": "oauth2",
            "token_url": "https://auth.example.com/oauth/token",
            "client_id": "orders-client",
            "scope": "read:orders",
            "secret": "client-one",
        },
    )
    seen = []
    client = _OAuthClient(
        seen,
        token_responses=[
            _TokenResponse(payload={"access_token": "token-one", "expires_in": 3600}),
            _TokenResponse(payload={"access_token": "token-two", "expires_in": 3600}),
            _TokenResponse(payload={"access_token": "token-three", "expires_in": 3600}),
        ],
    )
    _patch_oauth_http(monkeypatch, client)
    try:
        headers = await csvc.build_auth_headers(s, cred)
        assert headers == {"Authorization": "Bearer token-one"}
        assert len(seen) == 1
        request = seen[0]
        assert request["method"] == "POST"
        assert request["url"] == "https://auth.example.com/oauth/token"
        assert request["data"] == {
            "grant_type": "client_credentials",
            "client_id": "orders-client",
            "client_secret": "client-one",
            "scope": "read:orders",
        }
        assert request["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
        assert cred.access_token_encrypted != "token-one"
        assert decrypt_secret(cred.access_token_encrypted) == "token-one"
        assert "token-one" not in json.dumps(csvc.serialize_credential(cred))

        # Cached token is reused without another token request.
        headers = await csvc.build_auth_headers(s, cred)
        assert headers == {"Authorization": "Bearer token-one"}
        assert len(seen) == 1

        # Rotation clears the cache and uses the new client secret.
        rotated = await csvc.rotate_credential(s, acme.id, cred.id, "client-two")
        assert rotated.access_token_encrypted is None
        headers = await csvc.build_auth_headers(s, rotated)
        assert headers == {"Authorization": "Bearer token-two"}
        assert seen[-1]["data"]["client_secret"] == "client-two"

        # A token near expiry is refreshed before use.
        rotated.access_token_expires_at = datetime.now(UTC) + timedelta(seconds=30)
        await s.commit()
        headers = await csvc.build_auth_headers(s, rotated)
        assert headers == {"Authorization": "Bearer token-three"}
        assert len(seen) == 3

        # Updating OAuth2 settings also clears the cache.
        await csvc.update_credential(s, acme.id, cred.id, {"scope": "write:orders"})
        assert rotated.access_token_encrypted is None

        # Error responses and invalid token payloads fail without leaking secrets.
        client._token = [_TokenResponse(status_code=400, text="bad client")]
        with pytest.raises(csvc.CredentialValidationError) as exc:
            await csvc.build_auth_headers(s, rotated)
        assert "HTTP 400" in str(exc.value)
        assert "client-two" not in str(exc.value)
        client._token = [_TokenResponse(payload={"token_type": "Bearer", "expires_in": 60})]
        with pytest.raises(csvc.CredentialValidationError, match="no access_token"):
            await csvc.build_auth_headers(s, rotated)
        client._token = [_TokenResponse(payload={"access_token": "x", "token_type": "Mac"})]
        with pytest.raises(csvc.CredentialValidationError, match="not supported"):
            await csvc.build_auth_headers(s, rotated)

        # The token URL uses the outbound SSRF block.
        monkeypatch.setattr(
            "app.services.step_executors._resolve_safe_target",
            lambda url, allow_loopback=False: (_ for _ in ()).throw(
                ValueError("address is private")
            ),
        )
        with pytest.raises(csvc.CredentialValidationError, match="token URL blocked"):
            await csvc.build_auth_headers(s, rotated)
    finally:
        monkeypatch.undo()


@pytest.mark.asyncio
async def test_api_call_oauth2_refreshes_once_on_401(ctx, monkeypatch):
    s, acme = ctx["session"], ctx["acme"]
    await csvc.create_credential(
        s,
        acme.id,
        {
            "name": "oauth-run",
            "auth_type": "oauth2",
            "token_url": "https://auth.example.com/oauth/token",
            "client_id": "orders-client",
            "secret": "client-secret",
        },
    )
    run = await _make_run(s, acme, name="oauth-wf")
    seen = []
    client = _OAuthClient(
        seen,
        token_responses=[
            _TokenResponse(payload={"access_token": "token-one", "expires_in": 3600}),
            _TokenResponse(payload={"access_token": "token-two", "expires_in": 3600}),
        ],
        api_responses=[
            _TokenResponse(status_code=401, payload={"error": "expired"}, text="unauthorized"),
            _TokenResponse(status_code=200, payload={"ok": True}),
        ],
    )
    _patch_oauth_http(monkeypatch, client)
    definition = {
        "method": "GET",
        "url": "https://api.example.com/orders",
        "credential_name": "oauth-run",
    }
    result = await APICallExecutor().execute(
        {"_workflow_run_id": run.id}, definition, db=s
    )
    assert result["status_code"] == 200
    token_requests = [r for r in seen if r.get("data")]
    api_requests = [r for r in seen if not r.get("data")]
    assert len(token_requests) == 2
    assert len(api_requests) == 2
    assert api_requests[0]["headers"]["Authorization"] == "Bearer token-one"
    assert api_requests[1]["headers"]["Authorization"] == "Bearer token-two"
    assert "client-secret" not in json.dumps(definition)
    assert "token-one" not in json.dumps(result)
    assert "token-two" not in json.dumps(result)
