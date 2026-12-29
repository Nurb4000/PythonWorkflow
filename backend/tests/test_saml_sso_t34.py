"""T3.4: SAML 2.0 single sign-on (SP-initiated, HTTP-POST response).

Covers:
  * admin config API (guard, validation, cert hidden/kept, persistence, test),
  * public provider list + login redirect (deflated AuthnRequest + RelayState),
  * ACS: real XML signature verification with signxml (Response-signed and
    Assertion-signed responses), one-time exchange code, user provisioning,
    subject binding, session tokens,
  * error paths: unsigned/tampered/wrong-cert/expired/wrong-audience responses,
    bad RelayState/replay, unknown user, domain not allowed, inactive user.

Test SAML Responses are really signed (RSA-SHA256) with a generated test key
and verified through the real signxml code path.
"""
import base64
import os
import sqlite3
import tempfile
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape, quoteattr

import pytest_asyncio
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient
from lxml import etree
from signxml import XMLSigner, methods
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.api.auth import router as auth_router
from app.api.saml import router as saml_router
from app.core.config import settings
from app.core.database import Base, get_db
from app.models.auth import User
from app.models.tenancy import Tenant
from app.services import saml_service
from app.services.auth_service import auth_service as auth_svc, pwd_context

IDP_ENTITY = "https://idp.test"
IDP_SSO_URL = "https://idp.test/sso"
SP_ENTITY = "instant-workflow"
ACS_URL = "http://testserver/auth/saml/acs"
PASSWORD = "StrongPass123!"
NS_PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"


def _new_key_and_cert(cn: str):
    now = datetime.now(timezone.utc)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    return key_pem, cert_pem


IDP_KEY_PEM, IDP_CERT_PEM = _new_key_and_cert("idp.test")
OTHER_KEY_PEM, OTHER_CERT_PEM = _new_key_and_cert("other-idp.test")
SIGNER = XMLSigner(
    method=methods.enveloped,
    signature_algorithm="rsa-sha256",
    digest_algorithm="sha256",
    c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#",
)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_response(
    request_id: str,
    *,
    acs: str = ACS_URL,
    email: str = "alice@example.com",
    full_name: str = "Alice Example",
    username: str = "alice",
    nameid: str = "alice-sub",
    audience: str = SP_ENTITY,
    destination: str = ACS_URL,
    in_response_to: str = None,
    not_before: datetime = None,
    not_on_or_after: datetime = None,
    scd_not_on_or_after: datetime = None,
    recipient: str = ACS_URL,
    sign: str = "response",
    key_pem: str = IDP_KEY_PEM,
    cert_pem: str = IDP_CERT_PEM,
) -> str:
    now = datetime.now(timezone.utc)
    nb = not_before or (now - timedelta(minutes=2))
    noa = not_on_or_after or (now + timedelta(minutes=5))
    scd_noa = scd_not_on_or_after or noa
    irt = in_response_to if in_response_to is not None else request_id
    assertion_id = "_a" + uuid.uuid4().hex
    response_id = "_r" + uuid.uuid4().hex
    assertion_xml = (
        f'<saml:Assertion xmlns:saml="{NS_ASSERTION}" ID="{assertion_id}" '
        f'IssueInstant="{_fmt(now)}" Version="2.0">'
        f"<saml:Issuer>{escape(IDP_ENTITY)}</saml:Issuer>"
        f"<saml:Subject><saml:NameID>{escape(nameid)}</saml:NameID>"
        f'<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml:SubjectConfirmationData NotOnOrAfter="{_fmt(scd_noa)}" '
        f"Recipient={quoteattr(recipient)} InResponseTo={quoteattr(irt)}/>"
        f"</saml:SubjectConfirmation></saml:Subject>"
        f'<saml:Conditions NotBefore="{_fmt(nb)}" NotOnOrAfter="{_fmt(noa)}">'
        f"<saml:AudienceRestriction><saml:Audience>{escape(audience)}</saml:Audience>"
        f"</saml:AudienceRestriction></saml:Conditions>"
        f"<saml:AttributeStatement>"
        f'<saml:Attribute Name="email"><saml:AttributeValue>{escape(email)}</saml:AttributeValue></saml:Attribute>'
        f'<saml:Attribute Name="displayName"><saml:AttributeValue>{escape(full_name)}</saml:AttributeValue></saml:Attribute>'
        f'<saml:Attribute Name="uid"><saml:AttributeValue>{escape(username)}</saml:AttributeValue></saml:Attribute>'
        f"</saml:AttributeStatement></saml:Assertion>"
    )
    response_xml = (
        f'<samlp:Response xmlns:samlp="{NS_PROTOCOL}" xmlns:saml="{NS_ASSERTION}" '
        f'ID="{response_id}" Version="2.0" IssueInstant="{_fmt(now)}" '
        f"Destination={quoteattr(destination)} InResponseTo={quoteattr(irt)}>"
        f"<saml:Issuer>{escape(IDP_ENTITY)}</saml:Issuer>"
        f"<samlp:Status>"
        f'<samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>'
        f"</samlp:Status>{assertion_xml}</samlp:Response>"
    )

    if sign == "response":
        root = etree.fromstring(response_xml.encode("utf-8"))
        signed = SIGNER.sign(root, key=key_pem, cert=cert_pem)
        out = etree.tostring(signed)
    elif sign == "assertion":
        root = etree.fromstring(response_xml.encode("utf-8"))
        clean_assertion = etree.fromstring(assertion_xml.encode("utf-8"))
        signed_assertion = SIGNER.sign(clean_assertion, key=key_pem, cert=cert_pem)
        embedded = etree.fromstring(etree.tostring(signed_assertion))
        old_assertion = root.find(f"{{{NS_ASSERTION}}}Assertion")
        root.replace(old_assertion, embedded)
        out = etree.tostring(root)
    else:
        out = response_xml.encode("utf-8")
    return base64.b64encode(out).decode("ascii")


@pytest_asyncio.fixture()
async def env(monkeypatch):
    saved = {k: getattr(settings, k) for k in saml_service.SAML_SETTING_KEYS}
    defaults = {
        "saml_enabled": False,
        "saml_idp_entity_id": "",
        "saml_idp_sso_url": "",
        "saml_idp_x509_cert": "",
        "saml_sp_entity_id": "",
        "saml_acs_url": "",
        "saml_frontend_url": "",
        "saml_provider_name": "Single Sign-On (SAML)",
        "saml_allowed_domains": "",
        "saml_auto_provision": True,
        "saml_default_role": "user",
    }
    for k, v in defaults.items():
        setattr(settings, k, v)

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
    app.include_router(saml_router)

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
            "saml_enabled": True,
            "saml_idp_entity_id": IDP_ENTITY,
            "saml_idp_sso_url": IDP_SSO_URL,
            "saml_idp_x509_cert": IDP_CERT_PEM,
            "saml_sp_entity_id": "",
            "saml_acs_url": "",
            "saml_frontend_url": "",
            "saml_provider_name": "Corp SAML",
            "saml_allowed_domains": "",
            "saml_auto_provision": True,
            "saml_default_role": "user",
        }
        body.update(overrides)
        return client.put(
            "/admin/saml/config",
            headers={"Authorization": f"Bearer {admin_token}"},
            json=body,
        )

    try:
        yield {
            "client": client,
            "path": path,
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
    """GET /auth/saml/login; return (request_id, relay_state, acs_url, sp_entity, idp_url)."""
    r = client.get("/auth/saml/login", follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    assert loc.startswith(IDP_SSO_URL + "?")
    qs = parse_qs(urlparse(loc).query)
    saml_request = qs["SAMLRequest"][0]
    relay = qs["RelayState"][0]
    xml = zlib.decompress(base64.b64decode(saml_request), -15)
    root = etree.fromstring(xml)
    assert root.tag == f"{{{NS_PROTOCOL}}}AuthnRequest"
    issuer = root.findtext(f"{{{NS_ASSERTION}}}Issuer")
    acs = root.get("AssertionConsumerServiceURL")
    request_id = root.get("ID")
    assert root.get("Destination") == IDP_SSO_URL
    state = auth_svc.decode_token(relay)
    assert state and state["type"] == "saml_state"
    assert state["request_id"] == request_id
    assert state["acs_url"] == acs
    return request_id, relay, acs, issuer, loc


def _post_acs(client, relay, response_b64):
    return client.post(
        "/auth/saml/acs",
        data={"SAMLResponse": response_b64, "RelayState": relay},
        follow_redirects=False,
    )


def _exchange_code(resp):
    assert resp.status_code == 302, resp.text
    loc = resp.headers["location"]
    assert "/sso-callback?code=" in loc, loc
    return parse_qs(urlparse(loc).query)["code"][0]


def _assert_error(resp, text=None):
    assert resp.status_code == 302, resp.text
    loc = resp.headers["location"]
    assert "/sso-callback?error=" in loc, loc
    qs = parse_qs(urlparse(loc).query)
    if text:
        assert text in qs["error"][0], qs["error"][0]


def test_config_api_providers_and_validation(env):
    client = env["client"]
    admin_headers = {"Authorization": f"Bearer {env['admin_token']}"}

    # Disabled by default.
    assert client.get("/auth/sso/providers").json() == {"providers": []}
    assert client.get("/auth/saml/login", follow_redirects=False).status_code == 400

    # Non-admin cannot read/write config.
    bob_headers = {"Authorization": f"Bearer {env['login']('bob')}"}
    assert client.get("/admin/saml/config", headers=bob_headers).status_code == 403
    assert client.put("/admin/saml/config", headers=bob_headers, json={"saml_enabled": True}).status_code == 403

    # Enabling requires entity ID, SSO URL and certificate.
    r = client.put("/admin/saml/config", headers=admin_headers, json={
        "saml_enabled": True, "saml_idp_entity_id": IDP_ENTITY, "saml_idp_sso_url": IDP_SSO_URL,
    })
    assert r.status_code == 400
    assert env["configure"](env["admin_token"], saml_idp_sso_url="ftp://idp.test").status_code == 400
    assert env["configure"](env["admin_token"], saml_default_role="superuser").status_code == 400
    assert env["configure"](env["admin_token"], saml_default_role="admin").status_code == 400
    assert env["configure"](env["admin_token"], saml_idp_x509_cert="not-a-cert").status_code == 400

    saved = env["configure"](env["admin_token"], saml_allowed_domains="example.com")
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["saml_enabled"] is True
    assert body["has_x509_cert"] is True
    assert body["configured"] is True
    assert body["saml_provider_name"] == "Corp SAML"
    assert body["effective_sp_entity_id"] == SP_ENTITY
    assert body["acs_path"] == "/auth/saml/acs"
    assert "saml_idp_x509_cert" not in body
    got = client.get("/admin/saml/config", headers=admin_headers).json()
    assert "saml_idp_x509_cert" not in got

    # Empty certificate on update keeps the existing one.
    r2 = env["configure"](env["admin_token"], saml_idp_x509_cert="")
    assert r2.status_code == 200
    assert settings.saml_idp_x509_cert.strip() == IDP_CERT_PEM.strip()

    # Certificate persisted in system_settings.
    conn = sqlite3.connect(env["path"])
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key='saml_idp_x509_cert'"
    ).fetchone()
    conn.close()
    assert row is not None and "BEGIN CERTIFICATE" in row[0]

    # Test endpoint reports the stored cert is valid.
    test = client.post("/admin/saml/test", headers=admin_headers)
    assert test.status_code == 200, test.text
    assert test.json()["ok"] is True
    assert test.json()["sp_entity_id"] == SP_ENTITY

    # Provider list now includes SAML.
    providers = client.get("/auth/sso/providers").json()["providers"]
    assert providers == [{"id": "saml", "label": "Corp SAML"}]


def test_login_redirect_and_signed_response_login(env):
    client = env["client"]
    assert env["configure"](env["admin_token"]).status_code == 200

    request_id, relay, acs, issuer, _loc = _start_login(client)
    assert acs == ACS_URL
    assert issuer == SP_ENTITY

    response = _build_response(request_id, sign="response")
    resp = _post_acs(client, relay, response)
    exchange = _exchange_code(resp)

    # Exchange token is purpose-scoped, not an access token.
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {exchange}"}).status_code == 401

    r = client.post("/auth/oidc/exchange", json={"code": exchange})
    assert r.status_code == 200, r.text
    tokens = r.json()
    assert tokens["access_token"] and tokens["refresh_token"]
    assert tokens["user"]["username"] == "alice"
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "alice@example.com"
    assert me.json()["role"] == "user"

    conn = sqlite3.connect(env["path"])
    row = conn.execute(
        "SELECT saml_subject, is_verified, role FROM users WHERE email='alice@example.com'"
    ).fetchone()
    conn.close()
    assert row == ("alice-sub", 1, "user")

    # Exchange code is one-time.
    assert client.post("/auth/oidc/exchange", json={"code": exchange}).status_code == 401

    # RelayState is one-time: replaying the same response fails.
    replay = _post_acs(client, relay, response)
    _assert_error(replay, "SSO state")


def test_assertion_signed_response_and_existing_user_binding(env):
    client = env["client"]
    assert env["configure"](env["admin_token"]).status_code == 200

    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    response = _build_response(
        request_id, sign="assertion", email="bob@example.com",
        full_name="Bob Existing", username="bob", nameid="bob-saml-sub",
    )
    resp = _post_acs(client, relay, response)
    exchange = _exchange_code(resp)
    r = client.post("/auth/oidc/exchange", json={"code": exchange})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "bob"

    conn = sqlite3.connect(env["path"])
    row = conn.execute(
        "SELECT saml_subject, role FROM users WHERE email='bob@example.com'"
    ).fetchone()
    conn.close()
    assert row == ("bob-saml-sub", "user")


def test_response_validation_failures(env):
    client = env["client"]
    assert env["configure"](env["admin_token"]).status_code == 200

    def attempt(build_kwargs=None, sign="response", relay_mode="ok", **build_extra):
        request_id, relay, _acs, _issuer, _loc = _start_login(client)
        kwargs = dict(sign=sign)
        kwargs.update(build_kwargs or {})
        kwargs.update(build_extra)
        response = _build_response(request_id, **kwargs)
        if relay_mode == "garbage":
            return _post_acs(client, "not-a-jwt", response)
        if relay_mode == "missing":
            return client.post(
                "/auth/saml/acs", data={"SAMLResponse": response}, follow_redirects=False
            )
        return _post_acs(client, relay, response)

    # Unsigned response.
    _assert_error(attempt({"sign": "none"}))
    # Wrong signing key/certificate.
    _assert_error(attempt({"key_pem": OTHER_KEY_PEM, "cert_pem": OTHER_CERT_PEM}))
    # Expired assertion.
    past = datetime.now(timezone.utc) - timedelta(minutes=10)
    _assert_error(attempt({"not_before": past - timedelta(minutes=1), "not_on_or_after": past}))
    # Wrong audience.
    _assert_error(attempt({"audience": "someone-else"}))
    # Wrong recipient / destination.
    _assert_error(attempt({"recipient": "https://evil.test/acs"}))
    _assert_error(attempt({"destination": "https://evil.test/acs"}))
    # InResponseTo mismatch.
    _assert_error(attempt({"in_response_to": "_other-request"}))
    # Bad / missing RelayState.
    _assert_error(attempt(relay_mode="garbage"), "SSO state")
    _assert_error(attempt(relay_mode="missing"), "RelayState")

    # Tampered signed response (change email attribute text after signing).
    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    signed = base64.b64decode(_build_response(request_id, sign="response"))
    tampered_xml = signed.replace(b"alice@example.com", b"mallory@example.com")
    assert tampered_xml != signed
    _assert_error(_post_acs(client, relay, base64.b64encode(tampered_xml).decode()))


def test_provisioning_settings_and_access_refusals(env):
    client = env["client"]
    admin_token = env["admin_token"]

    # Auto-provisioning off: unknown user is refused.
    assert env["configure"](admin_token, saml_auto_provision=False).status_code == 200
    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    resp = _post_acs(client, relay, _build_response(request_id))
    _assert_error(resp, "No local account")

    # Allowed domain is enforced.
    assert env["configure"](admin_token, saml_auto_provision=True, saml_allowed_domains="example.com").status_code == 200
    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    resp = _post_acs(client, relay, _build_response(request_id, email="alice@other.org"))
    _assert_error(resp, "domain")

    # Inactive existing user is refused.
    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    resp = _post_acs(client, relay, _build_response(
        request_id, email="carol@example.com", nameid="carol-sub", username="carol",
    ))
    _assert_error(resp, "inactive")

    # Allowed domain + auto-provision creates the user with the configured role.
    assert env["configure"](admin_token, saml_default_role="staff").status_code == 200
    request_id, relay, _acs, _issuer, _loc = _start_login(client)
    resp = _post_acs(client, relay, _build_response(request_id))
    exchange = _exchange_code(resp)
    r = client.post("/auth/oidc/exchange", json={"code": exchange})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["role"] == "staff"
