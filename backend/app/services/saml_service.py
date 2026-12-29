"""T3.4: SAML 2.0 single sign-on service (SP-initiated, HTTP-Redirect request + HTTP-POST response).

Implements the relying-party side of SAML 2.0 Web Browser SSO with signxml
(XML signature verification) and lxml (XML parsing):

1. ``build_authn_request`` builds the HTTP-Redirect URL with a deflated
   ``AuthnRequest`` and a signed, short-lived RelayState (request id + nonce).
2. ``verify_response`` verifies the XML signature on the SAML Response or
   Assertion against the configured IdP X.509 certificate, validates Conditions
   (time window, Audience), SubjectConfirmationData (Recipient, InResponseTo)
   and extracts the NameID + user attributes.
3. ``resolve_or_provision_user`` maps the verified claims to a local user
   (by bound ``saml_subject``, then by email) or creates one when auto-
   provisioning is on and the domain is allowed.

Configuration lives in ``system_settings`` (admin-managed) and is loaded onto
the runtime ``settings`` object at startup.
"""
import base64
import logging
import secrets
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from cryptography import x509
from lxml import etree
from signxml import XMLVerifier
from signxml.verifier import SignatureConfiguration
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.auth import User
from app.services import auth_service
from app.services.auth_service import KNOWN_ROLES, reconcile_role_roles

logger = logging.getLogger(__name__)

SAML_SETTING_KEYS = (
    "saml_enabled",
    "saml_idp_entity_id",
    "saml_idp_sso_url",
    "saml_idp_x509_cert",
    "saml_sp_entity_id",
    "saml_acs_url",
    "saml_frontend_url",
    "saml_provider_name",
    "saml_allowed_domains",
    "saml_auto_provision",
    "saml_default_role",
)

DEFAULT_SP_ENTITY_ID = "instant-workflow"
ACS_PATH = "/auth/saml/acs"
_CLOCK_SKEW_SECONDS = 120
_MAX_RESPONSE_BYTES = 512 * 1024

NS_PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"

_EMAIL_ATTRS = (
    "email",
    "mail",
    "emailaddress",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "urn:oid:0.9.2342.19200300.100.1.3",
)
_NAME_ATTRS = (
    "displayname",
    "name",
    "cn",
    "fullname",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
    "urn:oid:2.16.840.1.113730.3.1.241",
)
_FIRST_NAME_ATTRS = (
    "firstname",
    "givenname",
    "given_name",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname",
    "urn:oid:2.5.4.42",
)
_LAST_NAME_ATTRS = (
    "lastname",
    "surname",
    "sn",
    "family_name",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname",
    "urn:oid:2.5.4.4",
)
_USERNAME_ATTRS = (
    "username",
    "preferred_username",
    "uid",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
    "urn:oid:0.9.2342.19200300.100.1.1",
)


def is_enabled() -> bool:
    """True when SAML is switched on and has the minimum configuration."""
    return bool(
        settings.saml_enabled
        and settings.saml_idp_entity_id
        and settings.saml_idp_sso_url
        and settings.saml_idp_x509_cert
    )


def public_providers() -> List[Dict[str, str]]:
    """Providers shown on the login page (no endpoints or certificates)."""
    if not is_enabled():
        return []
    return [{"id": "saml", "label": settings.saml_provider_name or "Single Sign-On (SAML)"}]


async def load_saml_overrides() -> None:
    """Apply DB-persisted SAML settings onto the runtime ``settings`` object."""
    from app.models.system_settings import SystemSetting

    try:
        from app.core.database import async_session_factory

        async with async_session_factory() as db:
            stmt = select(SystemSetting).where(SystemSetting.key.in_(SAML_SETTING_KEYS))
            rows = {r.key: r.value for r in (await db.execute(stmt)).scalars().all()}
    except Exception as exc:  # never block startup on config loading
        logger.error("Could not load SAML settings overrides: %s", exc)
        return

    def _db(key: str):
        return rows.get(key)

    if _db("saml_enabled") is not None:
        settings.saml_enabled = _db("saml_enabled").lower() == "true"
    if _db("saml_auto_provision") is not None:
        settings.saml_auto_provision = _db("saml_auto_provision").lower() == "true"
    for key in (
        "saml_idp_entity_id",
        "saml_idp_sso_url",
        "saml_idp_x509_cert",
        "saml_sp_entity_id",
        "saml_acs_url",
        "saml_frontend_url",
        "saml_provider_name",
        "saml_allowed_domains",
        "saml_default_role",
    ):
        if _db(key) is not None:
            setattr(settings, key, _db(key))


# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def normalize_x509_cert(value: Optional[str]) -> str:
    """Normalize a PEM certificate (wrap a bare base64 body if needed)."""
    text = (value or "").strip().replace("\\n", "\n")
    if not text:
        return ""
    if "BEGIN CERTIFICATE" not in text:
        body = "".join(text.split())
        lines = "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
        text = f"-----BEGIN CERTIFICATE-----\n{lines}\n-----END CERTIFICATE-----"
    return text + ("\n" if not text.endswith("\n") else "")


def validate_x509_cert(value: Optional[str]) -> str:
    """Return the normalized PEM or raise ``ValueError`` for an invalid certificate."""
    pem = normalize_x509_cert(value)
    if not pem:
        raise ValueError("X.509 certificate is empty")
    try:
        x509.load_pem_x509_certificate(pem.encode("ascii"))
    except Exception as exc:  # noqa: BLE001 - surfaced to the admin
        raise ValueError(f"not a valid PEM X.509 certificate ({exc})") from exc
    return pem


def sp_entity_id() -> str:
    return (settings.saml_sp_entity_id or "").strip() or DEFAULT_SP_ENTITY_ID


def acs_url(base_url: str) -> str:
    configured = (settings.saml_acs_url or "").strip()
    if configured:
        return configured
    return (base_url or "").rstrip("/") + ACS_PATH


# ---------------------------------------------------------------------------
# AuthnRequest (SP -> IdP, HTTP-Redirect binding)
# ---------------------------------------------------------------------------

def build_authn_request(
    idp_sso_url: str,
    sp_entity_id_value: str,
    acs_url_value: str,
    request_id: str,
    relay_state: str,
) -> str:
    """Build the IdP redirect URL with a deflated AuthnRequest + RelayState."""
    issue_instant = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = (
        f'<samlp:AuthnRequest xmlns:samlp="{NS_PROTOCOL}" xmlns:saml="{NS_ASSERTION}" '
        f'ID={quoteattr(request_id)} Version="2.0" IssueInstant="{issue_instant}" '
        f'Destination={quoteattr(idp_sso_url)} '
        f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'AssertionConsumerServiceURL={quoteattr(acs_url_value)}>'
        f"<saml:Issuer>{escape(sp_entity_id_value)}</saml:Issuer>"
        f"</samlp:AuthnRequest>"
    )
    deflater = zlib.compressobj(9, zlib.DEFLATED, -15)
    deflated = deflater.compress(xml.encode("utf-8")) + deflater.flush()
    encoded = base64.b64encode(deflated).decode("ascii")
    params = urlencode({"SAMLRequest": encoded, "RelayState": relay_state})
    sep = "&" if "?" in idp_sso_url else "?"
    return idp_sso_url + sep + params


# ---------------------------------------------------------------------------
# Response verification
# ---------------------------------------------------------------------------

def _parse_saml_time(value: str) -> datetime:
    text = (value or "").strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid SAML timestamp: {text!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _verify_at_location(xml_bytes: bytes, cert_pem: str, location: str):
    config = SignatureConfiguration(location=location)
    results = XMLVerifier().verify(xml_bytes, x509_cert=cert_pem, expect_config=config)
    return results if isinstance(results, list) else [results]


def _verified_xml(saml_response_b64: str, cert_pem: str):
    """Verify the Response or Assertion signature and return trusted XML nodes.

    Returns ``(trusted_response, trusted_assertion)``. ``trusted_response`` is
    None when only the Assertion is signed. Only the verified nodes returned by
    signxml are trusted (protects against signature-wrapping attacks).
    """
    raw = "".join((saml_response_b64 or "").split())
    if not raw:
        raise ValueError("Missing SAMLResponse")
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("SAMLResponse is too large")
    try:
        xml_bytes = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("SAMLResponse is not valid base64") from exc
    if len(xml_bytes) > _MAX_RESPONSE_BYTES:
        raise ValueError("SAMLResponse is too large")

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
    )
    try:
        root = etree.fromstring(xml_bytes, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError("SAMLResponse is not valid XML") from exc
    if root.tag != f"{{{NS_PROTOCOL}}}Response":
        raise ValueError("SAMLResponse root is not a SAML Response")

    cert = normalize_x509_cert(cert_pem)
    if not cert:
        raise ValueError("IdP certificate is not configured")

    response_sig = root.find(f"{{{NS_DS}}}Signature")
    try:
        if response_sig is not None:
            items = _verify_at_location(xml_bytes, cert, "./")
            if (
                len(items) != 1
                or items[0].signed_xml is None
                or items[0].signed_xml.tag != f"{{{NS_PROTOCOL}}}Response"
            ):
                raise ValueError("SAML Response signature is not on the Response")
            trusted_response = items[0].signed_xml
            assertions = trusted_response.findall(f"{{{NS_ASSERTION}}}Assertion")
            if len(assertions) != 1:
                raise ValueError("SAML Response must contain exactly one Assertion")
            return trusted_response, assertions[0], root

        location = f"./{{{NS_ASSERTION}}}Assertion/"
        try:
            items = _verify_at_location(xml_bytes, cert, location)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                "SAML Response or Assertion is not signed with the configured IdP certificate"
            ) from exc
        if (
            len(items) != 1
            or items[0].signed_xml is None
            or items[0].signed_xml.tag != f"{{{NS_ASSERTION}}}Assertion"
        ):
            raise ValueError(
                "SAML Response or Assertion is not signed with the configured IdP certificate"
            )
        return None, items[0].signed_xml, root
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError("SAML signature verification failed") from exc


def _first_attr(attrs: Dict[str, List[str]], names) -> str:
    for name in names:
        values = attrs.get(name.lower())
        if values:
            return values[0]
    return ""


def _extract_claims(assertion) -> Dict[str, Any]:
    subject = assertion.find(f"{{{NS_ASSERTION}}}Subject")
    if subject is None:
        raise ValueError("SAML assertion has no Subject")
    nameid_el = subject.find(f"{{{NS_ASSERTION}}}NameID")
    nameid = (nameid_el.text or "").strip() if nameid_el is not None else ""
    if not nameid:
        raise ValueError("SAML assertion has no NameID")

    attrs: Dict[str, List[str]] = {}
    for attr in assertion.findall(
        f"{{{NS_ASSERTION}}}AttributeStatement/{{{NS_ASSERTION}}}Attribute"
    ):
        name = (attr.get("Name") or "").strip()
        if not name:
            continue
        values = [
            (v.text or "").strip()
            for v in attr.findall(f"{{{NS_ASSERTION}}}AttributeValue")
        ]
        values = [v for v in values if v]
        if values:
            attrs.setdefault(name.lower(), []).extend(values)

    email = _first_attr(attrs, _EMAIL_ATTRS)
    if not email and "@" in nameid:
        email = nameid
    first_name = _first_attr(attrs, _FIRST_NAME_ATTRS)
    last_name = _first_attr(attrs, _LAST_NAME_ATTRS)
    full_name = _first_attr(attrs, _NAME_ATTRS)
    if not full_name:
        full_name = " ".join(p for p in (first_name, last_name) if p).strip()
    username = _first_attr(attrs, _USERNAME_ATTRS)
    if not username and email:
        username = email.split("@")[0]

    return {
        "sub": nameid,
        "email": email.strip().lower(),
        "name": full_name or username or nameid,
        "preferred_username": username,
    }


def verify_response(
    saml_response_b64: str,
    idp_cert_pem: str,
    sp_entity_id_value: str,
    acs_url_value: str,
    expected_request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify a base64 SAMLResponse and return normalized claims.

    Raises ``ValueError`` for any signature, condition or format failure.
    """
    trusted_response, assertion, parsed_root = _verified_xml(saml_response_b64, idp_cert_pem)
    now = datetime.now(timezone.utc)
    skew = timedelta(seconds=_CLOCK_SKEW_SECONDS)

    # Status (prefer the signed Response when it is signed; an assertion-signed
    # response still carries an unsigned Status wrapper, which only lets us
    # reject failures, not grant access).
    status_source = trusted_response if trusted_response is not None else parsed_root
    status_code = status_source.find(
        f"{{{NS_PROTOCOL}}}Status/{{{NS_PROTOCOL}}}StatusCode"
    )
    if status_code is None or status_code.get("Value") != "urn:oasis:names:tc:SAML:2.0:status:Success":
        raise ValueError("SAML Response status is not Success")

    expected_idp = (settings.saml_idp_entity_id or "").strip()
    assertion_issuer = (assertion.findtext(f"{{{NS_ASSERTION}}}Issuer") or "").strip()
    if expected_idp and assertion_issuer != expected_idp:
        raise ValueError("SAML assertion Issuer does not match the configured IdP")
    if trusted_response is not None:
        response_issuer = (trusted_response.findtext(f"{{{NS_ASSERTION}}}Issuer") or "").strip()
        if expected_idp and response_issuer != expected_idp:
            raise ValueError("SAML Response Issuer does not match the configured IdP")
        destination = (trusted_response.get("Destination") or "").strip()
        if destination and destination != acs_url_value:
            raise ValueError("SAML Response Destination does not match the ACS URL")

    # Conditions: time window + audience.
    conditions = assertion.find(f"{{{NS_ASSERTION}}}Conditions")
    if conditions is None:
        raise ValueError("SAML assertion has no Conditions")
    not_before = conditions.get("NotBefore")
    not_on_or_after = conditions.get("NotOnOrAfter")
    if not_before and now + skew < _parse_saml_time(not_before):
        raise ValueError("SAML assertion is not yet valid")
    if not not_on_or_after:
        raise ValueError("SAML assertion has no NotOnOrAfter")
    if now - skew >= _parse_saml_time(not_on_or_after):
        raise ValueError("SAML assertion has expired")
    audiences = [
        (a.text or "").strip()
        for a in conditions.findall(
            f"{{{NS_ASSERTION}}}AudienceRestriction/{{{NS_ASSERTION}}}Audience"
        )
    ]
    if sp_entity_id_value not in audiences:
        raise ValueError("SAML assertion Audience does not match this service provider")

    # Subject confirmation: Recipient, expiry, InResponseTo.
    subject = assertion.find(f"{{{NS_ASSERTION}}}Subject")
    confirmations = []
    if subject is not None:
        for confirmation in subject.findall(f"{{{NS_ASSERTION}}}SubjectConfirmation"):
            scd = confirmation.find(f"{{{NS_ASSERTION}}}SubjectConfirmationData")
            if scd is not None:
                confirmations.append(scd)
    if not confirmations:
        raise ValueError("SAML assertion has no SubjectConfirmationData")
    in_response_to: List[str] = []
    for scd in confirmations:
        scd_noa = scd.get("NotOnOrAfter")
        if scd_noa and now - skew >= _parse_saml_time(scd_noa):
            raise ValueError("SAML subject confirmation has expired")
        recipient = (scd.get("Recipient") or "").strip()
        if recipient and recipient != acs_url_value:
            raise ValueError("SAML subject confirmation Recipient does not match the ACS URL")
        irt = (scd.get("InResponseTo") or "").strip()
        if irt:
            in_response_to.append(irt)
    if trusted_response is not None:
        resp_irt = (trusted_response.get("InResponseTo") or "").strip()
        if resp_irt:
            in_response_to.append(resp_irt)
    if expected_request_id:
        if not in_response_to:
            raise ValueError("SAML response is missing InResponseTo")
        if any(v != expected_request_id for v in in_response_to):
            raise ValueError("SAML InResponseTo does not match the login request")

    return _extract_claims(assertion)


# ---------------------------------------------------------------------------
# Local user resolution / provisioning
# ---------------------------------------------------------------------------

def _check_allowed_domain(email: str) -> None:
    if not settings.saml_allowed_domains:
        return
    allowed = [
        d.strip().lower()
        for d in settings.saml_allowed_domains.split(",")
        if d.strip()
    ]
    if not allowed:
        return
    domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
    if domain not in allowed:
        raise PermissionError("Email domain is not allowed for single sign-on")


def _derive_username(claims: Dict[str, Any], email: str) -> str:
    raw = claims.get("preferred_username") or email.split("@")[0] or "sso-user"
    cleaned = "".join(ch for ch in str(raw) if ch.isalnum() or ch in "._-")
    return (cleaned or "sso-user")[:90]


async def resolve_or_provision_user(db: AsyncSession, claims: Dict[str, Any]) -> User:
    """Find the local user for SAML claims, or create one if allowed.

    Raises ``ValueError`` for malformed claims, ``PermissionError`` when access
    is refused (inactive user, domain not allowed, unknown user with
    auto-provisioning off).
    """
    email = str(claims.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("SAML provider did not return an email address")
    _check_allowed_domain(email)

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise ValueError("SAML provider did not return a subject")

    user = (
        await db.execute(select(User).where(User.saml_subject == sub))
    ).scalar_one_or_none()
    if user is None:
        user = (
            await db.execute(select(User).where(func.lower(User.email) == email))
        ).scalar_one_or_none()

    if user is not None:
        if not user.is_active:
            raise PermissionError("User account is inactive")
        if not user.saml_subject:
            user.saml_subject = sub
            await db.commit()
        return user

    if not settings.saml_auto_provision:
        raise PermissionError(
            "No local account exists for this email. Ask an administrator to create one."
        )

    base_username = _derive_username(claims, email)
    username = base_username
    for _ in range(5):
        exists = (
            await db.execute(select(User.id).where(User.username == username))
        ).scalar_one_or_none()
        if not exists:
            break
        username = f"{base_username}-{uuid.uuid4().hex[:6]}"

    role = (
        settings.saml_default_role
        if settings.saml_default_role in KNOWN_ROLES and settings.saml_default_role != "admin"
        else "user"
    )
    role, roles = reconcile_role_roles(role, None)
    tenant_id = await auth_service.auth_service._resolve_default_tenant_id(db)
    user = User(
        username=username,
        email=email,
        password_hash=auth_service.pwd_context.hash(secrets.token_urlsafe(32)),
        role=role,
        roles=roles,
        full_name=str(claims.get("name") or username),
        is_active=True,
        is_verified=True,
        tenant_id=tenant_id,
        saml_subject=sub,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    logger.info("Provisioned SAML SSO user '%s' (%s) role=%s", username, email, role)
    return user
