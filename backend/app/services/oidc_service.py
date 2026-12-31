"""T3.4: OIDC single sign-on service (Authorization Code flow).

Implements the relying-party side of OpenID Connect with existing dependencies
only (httpx for HTTP, PyJWT for JWT/JWKS verification):

1. ``discover`` fetches ``<issuer>/.well-known/openid-configuration`` and
   returns the authorization, token and JWKS endpoints.
2. ``build_authorize_url`` builds the redirect to the identity provider with
   ``state`` (signed, 10-minute JWT carrying the nonce) and ``nonce``.
3. ``exchange_code`` swaps the authorization code for tokens.
4. ``fetch_jwks`` + ``verify_id_token`` verify the ID token signature against
   the provider JWKS and check issuer, audience and nonce.
5. ``resolve_or_provision_user`` maps the verified claims to a local user
   (by bound subject, then by email) or creates one when auto-provisioning is on.

Configuration lives in ``system_settings`` (admin-managed, secret encrypted at
rest) and is loaded onto the runtime ``settings`` object at startup.
"""
import logging
import secrets
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode

import httpx
import jwt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.auth import User
from app.services import auth_service
from app.services.auth_service import KNOWN_ROLES, reconcile_role_roles

logger = logging.getLogger(__name__)

OIDC_SETTING_KEYS = (
    "oidc_enabled",
    "oidc_issuer_url",
    "oidc_client_id",
    "oidc_client_secret",
    "oidc_scopes",
    "oidc_allowed_domains",
    "oidc_auto_provision",
    "oidc_default_role",
    "oidc_redirect_uri",
    "oidc_frontend_url",
    "oidc_provider_name",
)

_ID_TOKEN_ALGORITHMS = [
    "RS256", "RS384", "RS512",
    "ES256", "ES384", "ES512",
    "PS256", "PS384", "PS512",
]


def is_enabled() -> bool:
    """True when OIDC is switched on and has the minimum configuration."""
    return bool(
        settings.oidc_enabled
        and settings.oidc_issuer_url
        and settings.oidc_client_id
        and settings.oidc_client_secret
    )


def public_providers() -> List[Dict[str, str]]:
    """Providers shown on the login page (no secrets or endpoints)."""
    if not is_enabled():
        return []
    return [{"id": "oidc", "label": settings.oidc_provider_name or "Single Sign-On"}]


async def load_oidc_overrides() -> None:
    """Apply DB-persisted OIDC settings onto the runtime ``settings`` object."""
    from app.models.system_settings import SystemSetting
    from app.services.tenant_scoping import (  # noqa: F401 - keep imports local
        DEFAULT_TENANT_NAME,
        DEFAULT_TENANT_SLUG,
    )
    from app.utils.secret_encryption import get_external_secret, resolve_secret

    try:
        from app.core.database import async_session_factory

        async with async_session_factory() as db:
            stmt = select(SystemSetting).where(SystemSetting.key.in_(OIDC_SETTING_KEYS))
            rows = {r.key: r.value for r in (await db.execute(stmt)).scalars().all()}
    except Exception as exc:  # never block startup on config loading
        logger.error("Could not load OIDC settings overrides: %s", exc)
        return

    def _db(key: str):
        return rows.get(key)

    if _db("oidc_enabled") is not None:
        settings.oidc_enabled = _db("oidc_enabled").lower() == "true"
    for key in (
        "oidc_issuer_url",
        "oidc_client_id",
        "oidc_scopes",
        "oidc_allowed_domains",
        "oidc_default_role",
        "oidc_redirect_uri",
        "oidc_frontend_url",
        "oidc_provider_name",
    ):
        if _db(key) is not None:
            setattr(settings, key, _db(key))
    if _db("oidc_auto_provision") is not None:
        settings.oidc_auto_provision = _db("oidc_auto_provision").lower() == "true"
    if _db("oidc_client_secret") or get_external_secret("oidc_client_secret") is not None:
        settings.oidc_client_secret = resolve_secret(
            "oidc_client_secret", _db("oidc_client_secret")
        )


# ---------------------------------------------------------------------------
# Provider HTTP calls
# ---------------------------------------------------------------------------

async def discover(issuer_url: str) -> Dict[str, Any]:
    """Fetch the provider's OpenID configuration document."""
    base = (issuer_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("Issuer URL is required")
    url = base + "/.well-known/openid-configuration"
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"Accept": "application/json"})
    if resp.status_code != 200:
        raise ValueError(f"Discovery failed with HTTP {resp.status_code}")
    data = resp.json()
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not data.get(key):
            raise ValueError(f"Discovery document is missing '{key}'")
    return data


def build_authorize_url(
    metadata: Dict[str, Any],
    client_id: str,
    redirect_uri: str,
    scopes: str,
    state: str,
    nonce: str,
) -> str:
    """Build the identity-provider authorization redirect URL."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": (scopes or "openid email profile").strip(),
        "state": state,
        "nonce": nonce,
    }
    endpoint = metadata["authorization_endpoint"]
    sep = "&" if "?" in endpoint else "?"
    return endpoint + sep + urlencode(params)


async def exchange_code(
    metadata: Dict[str, Any], code: str, redirect_uri: str
) -> Dict[str, Any]:
    """Exchange an authorization code for tokens at the provider token endpoint."""
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": settings.oidc_client_id,
        "client_secret": settings.oidc_client_secret,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            metadata["token_endpoint"],
            data=data,
            headers={"Accept": "application/json"},
        )
    if resp.status_code != 200:
        raise ValueError(
            f"Token exchange failed with HTTP {resp.status_code}: {resp.text[:200]}"
        )
    tokens = resp.json()
    if not tokens.get("id_token"):
        raise ValueError("Token response does not contain an id_token")
    return tokens


async def fetch_jwks(metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch the provider JWKS document."""
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(metadata["jwks_uri"], headers={"Accept": "application/json"})
    if resp.status_code != 200:
        raise ValueError(f"JWKS fetch failed with HTTP {resp.status_code}")
    return resp.json()


def verify_id_token(
    id_token: str,
    jwks: Dict[str, Any],
    issuer: str,
    client_id: str,
    nonce: Optional[str],
) -> Dict[str, Any]:
    """Verify an ID token (signature via JWKS, issuer, audience, nonce)."""
    try:
        header = jwt.get_unverified_header(id_token)
        keys = list((jwks or {}).get("keys") or [])
        kid = header.get("kid")
        if kid is not None:
            keys = [k for k in keys if isinstance(k, dict) and k.get("kid") == kid]
        if not keys:
            raise ValueError("No matching JWKS key found for id_token")
        claims = None
        last_exc = None
        for jwk in keys:
            try:
                key = jwt.PyJWK(jwk).key
                claims = jwt.decode(
                    id_token,
                    key,
                    algorithms=_ID_TOKEN_ALGORITHMS,
                    audience=client_id,
                    issuer=issuer,
                )
                break
            except jwt.PyJWTError as exc:
                last_exc = exc
        if claims is None:
            raise ValueError(f"Invalid id_token: {last_exc}")
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith(("No matching", "Invalid id_token")):
            raise
        raise ValueError(f"Invalid id_token: {exc}")
    if not claims.get("sub"):
        raise ValueError("id_token has no 'sub' claim")
    if nonce and claims.get("nonce") != nonce:
        raise ValueError("id_token nonce does not match")
    return claims


# ---------------------------------------------------------------------------
# Local account mapping
# ---------------------------------------------------------------------------

def _check_allowed_domain(email: str) -> None:
    allowed = [
        d.strip().lower()
        for d in (settings.oidc_allowed_domains or "").split(",")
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
    """Find the local user for OIDC claims, or create one if allowed.

    Raises ``ValueError`` for malformed claims, ``PermissionError`` when access
    is refused (inactive user, domain not allowed, unknown user with
    auto-provisioning off).
    """
    email = str(claims.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("OIDC provider did not return an email address")
    _check_allowed_domain(email)

    sub = str(claims["sub"])
    user = (
        await db.execute(select(User).where(User.oidc_subject == sub))
    ).scalar_one_or_none()
    if user is None:
        user = (
            await db.execute(select(User).where(func.lower(User.email) == email))
        ).scalar_one_or_none()

    if user is not None:
        if not user.is_active:
            raise PermissionError("User account is inactive")
        if not user.oidc_subject:
            user.oidc_subject = sub
            await db.commit()
        return user

    if not settings.oidc_auto_provision:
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
        settings.oidc_default_role
        if settings.oidc_default_role in KNOWN_ROLES and settings.oidc_default_role != "admin"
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
        full_name=str(claims.get("name") or claims.get("preferred_username") or username),
        is_active=True,
        is_verified=True,
        tenant_id=tenant_id,
        oidc_subject=sub,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    logger.info("Provisioned SSO user '%s' (%s) role=%s", username, email, role)
    return user
