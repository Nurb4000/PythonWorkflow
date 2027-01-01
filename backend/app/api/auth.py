"""
Authentication API endpoints
"""
import json
import logging
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Body, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    paginate_sequence,
    resolve_query_default,
)
from app.models.auth import APIToken, User
from app.models.schemas import Workflow
from app.services import mfa_service, oidc_service, saml_service
from app.services.auth_service import (
    _as_aware,
    _utcnow,
    api_token_workflow_ids,
    auth_service,
    pwd_context,
    refresh_token_index,
)
from app.services.password_policy import (
    PasswordPolicyError,
    load_password_policy,
    validate_password,
)
from app.services.tenant_scoping import (
    get_active_tenant_id,
    get_requested_tenant_id,
    list_member_tenants,
    member_tenant_ids,
    set_active_tenant_id,
)

logger = logging.getLogger(__name__)

BOOTSTRAP_ADMIN_PASSWORD_KEY = "bootstrap_admin_password"


async def _clear_bootstrap_password(db: AsyncSession, user: User) -> bool:
    """N13: retire the stored bootstrap password once that admin's password changes.

    The bootstrap password is persisted (encrypted) so a lost startup log does not
    lock the operator out. Once the first admin has set their own password, the old
    secret is stale and must not stay retrievable. Also clears the bootstrap marker
    in custom_data so later updates do not treat the account as still bootstrapped.
    Returns True when the account was marked as the bootstrap admin.
    """
    custom = dict(user.custom_data or {})
    if not custom.get("bootstrap"):
        return False
    custom.pop("bootstrap", None)
    user.custom_data = custom
    # Imported lazily: system_settings imports this module at top level.
    from app.api.system_settings import delete_setting

    await delete_setting(db, BOOTSTRAP_ADMIN_PASSWORD_KEY)
    return True

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")

# Brute-force protection for /auth/login (findings #6). authenticate_user returns a
# uniform None on bad credentials, which stops user enumeration but does not bound
# the number of guesses. These helpers track failed logins per key and temporarily
# lock a key out, so credential stuffing / password guessing is bounded.
LOGIN_MAX_FAILURES = 5        # failures within...
LOGIN_WINDOW_SECONDS = 300    # ...this sliding window trigger a lockout...
LOGIN_LOCKOUT_SECONDS = 300   # ...which lasts this long before retries are allowed
# Per-IP sliding-window rate limit (defense in depth against distributed guessing /
# login DoS). Separate from the per-username lockout so one busy IP does not pin
# every account it touches.
LOGIN_IP_MAX = 120            # login attempts within...
LOGIN_IP_WINDOW_SECONDS = 60  # ...this window before a 429

_failed_login_attempts: dict[str, list[float]] = defaultdict(list)
_login_lockuntil: dict[str, float] = {}
_ip_login_times: dict[str, list[float]] = defaultdict(list)

# Per-IP rate limit for /auth/forgot-password (second review H2). Each request can
# generate a reset token and send an email, so it must be bounded like login.
PASSWORD_RESET_IP_MAX = 5
PASSWORD_RESET_IP_WINDOW_SECONDS = 900
_password_reset_ip_times: dict[str, list[float]] = defaultdict(list)

# Per-IP rate limit for self-registration (second review security item). Open
# registration could be used to create unlimited accounts and send verification
# emails. Development, test and start-up flows stay below this cap.
REGISTER_IP_MAX = 10
REGISTER_IP_WINDOW_SECONDS = 900
_register_ip_times: dict[str, list[float]] = defaultdict(list)


def check_register_rate_limit(client_ip: str) -> bool:
    now = time.monotonic()
    bucket = _register_ip_times[client_ip]
    cutoff = now - REGISTER_IP_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    return len(bucket) >= REGISTER_IP_MAX


def record_register_request(client_ip: str) -> None:
    _register_ip_times[client_ip].append(time.monotonic())


def check_password_reset_rate_limit(client_ip: str) -> bool:
    """Return True if ``client_ip`` exceeded the password reset request limit."""
    now = time.monotonic()
    bucket = _password_reset_ip_times[client_ip]
    cutoff = now - PASSWORD_RESET_IP_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    return len(bucket) >= PASSWORD_RESET_IP_MAX


def record_password_reset_request(client_ip: str) -> None:
    _password_reset_ip_times[client_ip].append(time.monotonic())


def reset_password_reset_rate_limit_state() -> None:
    """Clear the password reset and registration limiter state (tests call this)."""
    _password_reset_ip_times.clear()
    _register_ip_times.clear()


def _prune_failures(bucket: list[float], now: float, window: int) -> None:
    cutoff = now - window
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)


def check_login_rate_limit(key: str) -> bool:
    """Return True if `key` (username or IP) is currently locked out."""
    now = time.monotonic()
    if _login_lockuntil.get(key, 0.0) > now:
        return True
    bucket = _failed_login_attempts[key]
    _prune_failures(bucket, now, LOGIN_WINDOW_SECONDS)
    if len(bucket) >= LOGIN_MAX_FAILURES:
        _login_lockuntil[key] = now + LOGIN_LOCKOUT_SECONDS
        return True
    return False


def record_failed_login(key: str) -> None:
    now = time.monotonic()
    _prune_failures(_failed_login_attempts[key], now, LOGIN_WINDOW_SECONDS)
    _failed_login_attempts[key].append(now)


def reset_login_state(key: str) -> None:
    """Clear failure/lockout state for a key (called on successful login)."""
    _failed_login_attempts.pop(key, None)
    _login_lockuntil.pop(key, None)


def check_ip_login_rate_limit(client_ip: str) -> bool:
    """Return True if the IP exceeds the per-IP login rate window."""
    now = time.monotonic()
    bucket = _ip_login_times[client_ip]
    cutoff = now - LOGIN_IP_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    return len(bucket) >= LOGIN_IP_MAX


def record_ip_login(client_ip: str) -> None:
    _ip_login_times[client_ip].append(time.monotonic())



class RefreshTokenRequest(BaseModel):
    """Body for POST /auth/refresh and /auth/logout-refresh."""

    refresh_token: str


def create_access_token(data: dict, expires_delta: Optional[datetime] = None) -> str:
    """Issue a signed JWT access token.

    Thin wrapper so other routers (e.g. ldap) can mint tokens without reaching
    into the service singleton directly. Delegates to ``auth_service`` so every
    token gets a unique ``jti`` (required for server-side revocation / logout).
    """
    return auth_service.create_access_token(data, expires_delta=expires_delta)


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Get current authenticated user.

    As part of establishing the request's authN/authZ context, this also resolves the
    *active tenant* (see ``app.services.tenant_scoping``). The raw ``X-Tenant-Id``
    header is forwarded to a request-scoped contextvar by ``ActiveTenantMiddleware``;
    here we resolve it: when the caller selected one of their tenants, that id is
    membership-validated and published to ``ACTIVE_TENANT_ID_CTX`` so every
    ``scope_current_tenant`` call in this request isolates to it. Without a header the
    contextvar stays at its default (``None``) and scoping falls back to the user's
    default tenant. Doing this here (rather than via a ``Request`` parameter) avoids a
    FastAPI quirk where a ``Request`` dependency silently breaks JSON body parsing for
    the whole route -- so no content endpoint or scoping helper needs changing.
    """
    payload = await auth_service.verify_token(db, token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

    # T3.3: purpose-scoped tokens (type=mfa, type=email_verification) must never
    # authenticate API requests. Only plain access tokens have no ``type`` claim.
    if payload.get("type"):
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")

    user = await auth_service.get_user_by_id(db, int(user_id))
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Inactive user")

    # Findings #30: self-registered accounts must verify their email before they
    # can authenticate. Unverified users exist but cannot use their tokens yet.
    if not user.is_verified:
        raise HTTPException(status_code=403, detail="Email address not verified")

    # Resolve the active tenant for this request (multi-tenant switching). Only query
    # membership when a specific tenant was requested, to avoid extra work on the
    # common no-header path. The raw header value comes from the middleware-provided
    # contextvar rather than a Request parameter.
    requested = get_requested_tenant_id()
    if requested is not None:
        try:
            tenant_id = int(requested)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=400, detail=f"Invalid X-Tenant-Id header: {requested!r}"
            )
        allowed = await member_tenant_ids(db, user)
        if tenant_id not in allowed:
            raise HTTPException(
                status_code=403,
                detail="The current user is not a member of the requested tenant",
            )
        set_active_tenant_id(tenant_id)
    else:
        set_active_tenant_id(None)

    return user


def has_role(user: User, required_role: str) -> bool:
    """Check if user has a specific role (supports multiple roles via roles JSON field)"""
    # Check roles array first (new multi-role support). getattr tolerates partial
    # user-like stubs used by tests and services.
    roles = getattr(user, "roles", None) or []
    if isinstance(roles, (list, tuple)) and required_role in roles:
        return True
    # Fall back to primary role for backward compatibility
    if getattr(user, "role", None) == required_role:
        return True
    return False


async def get_current_admin(user: User = Depends(get_current_user)) -> User:
    """Get current admin user"""
    if not has_role(user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


async def get_current_developer(user: User = Depends(get_current_user)) -> User:
    """Get current user who may develop workflows/forms (admin or developer)"""
    if not has_role(user, "admin") and not has_role(user, "developer"):
        raise HTTPException(status_code=403, detail="Developer access required")
    return user


async def get_current_cmdb_manager(user: User = Depends(get_current_user)) -> User:
    """Get current user who may manage CMDB data (admin, developer, or cmdb_manager)"""
    if not has_role(user, "admin") and not has_role(user, "developer") and not has_role(user, "cmdb_manager"):
        raise HTTPException(status_code=403, detail="CMDB manager access required")
    return user


async def check_api_token_cmdb_permission(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db), require_write: bool = False) -> User:
    """Check if API token has cmdb_read or cmdb_write permission.

    For JWT tokens (regular users), falls through to role-based checks.
    For API tokens, checks the permissions field on the APIToken record.
    """
    from app.models.auth import APIToken

    # L2 fix: verify API tokens with bcrypt instead of an unsalted SHA256 lookup.
    # The previous SHA256 approach could never match the bcrypt-stored
    # APIToken.token_hash values, silently breaking CMDB API-token auth; it also
    # stored/compared tokens with a fast, unsalted hash.
    # L4 fix (findings #4): look the token up by its HMAC index (single indexed
    # read) instead of bcrypt-verifying every active token, then confirm with one
    # cheap bcrypt check. This removes the O(n) per-request DoS surface.
    indexed = refresh_token_index(token)
    result = await db.execute(
        select(APIToken).where(
            APIToken.token_index == indexed,
            APIToken.is_active.is_(True),
        )
    )
    api_token = result.scalar_one_or_none()
    if api_token is not None and pwd_context.verify(token, api_token.token_hash):
        if api_token.expires_at and _as_aware(api_token.expires_at) < _utcnow():
            raise HTTPException(status_code=401, detail="API token expired")
        permissions = [p.strip() for p in (api_token.permissions or "").split(",") if p.strip()]
        required_perm = "cmdb_write" if require_write else "cmdb_read"
        if required_perm not in permissions and "cmdb_all" not in permissions:
            raise HTTPException(status_code=403, detail=f"API token lacks '{required_perm}' permission")
        api_token.last_used_at = datetime.utcnow()
        await db.commit()
        user_stmt = select(User).where(User.id == api_token.user_id)
        user = (await db.execute(user_stmt)).scalar_one_or_none()
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="User associated with token is inactive")
        return user

    # Not a valid API token — fall back to regular JWT auth (role-based)
    return await get_current_user(token, db)


async def user_can_access_workflow(db: AsyncSession, user: User, workflow_id: int) -> bool:
    """Return whether ``user`` may access ``workflow_id``.

    All roles are tenant-gated: the workflow must live in one of the user's member
    tenants (fail-closed -- denies cross-tenant access by ID). Admin/developer then
    see every workflow in those tenants; other roles additionally need a group grant
    on the workflow.
    """
    stmt = (
        select(Workflow)
        .where(Workflow.id == workflow_id)
        .options(selectinload(Workflow.allowed_groups))
    )
    result = await db.execute(stmt)
    workflow = result.scalar_one_or_none()
    if not workflow:
        return False

    # Tenant gate (all roles): deny if the workflow's tenant is not among the user's
    # member tenants. Closes the leak where any admin/developer could read/modify
    # another tenant's workflow purely by knowing its ID.
    allowed = await member_tenant_ids(db, user)
    if workflow.tenant_id not in allowed:
        return False

    if user.role in ("admin", "developer"):
        return True

    user_group_ids = {g.id for g in user.groups}
    allowed_ids = {g.id for g in workflow.allowed_groups}
    return bool(user_group_ids & allowed_ids)


@router.post("/auth/login")
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Login and get access token (with brute-force protection, findings #6)."""
    # ``request`` is declared as ``= None`` rather than ``= Depends()`` on purpose:
    # FastAPI 0.163.1 fails to populate the OAuth2 form fields (spurious 422) when a
    # dependency is written ``request: Request = Depends()`` -- but a bare/defaulted
    # annotation injects the request normally, exactly like every other endpoint here.
    client_ip = request.client.host if request.client else (
        (request.headers.get("X-Forwarded-For").split(",")[0].strip())
        if request.headers.get("X-Forwarded-For") else "unknown"
    )

    # Reject early if the account or source IP is currently locked out / rate limited.
    if check_login_rate_limit(form_data.username) or check_ip_login_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
        )

    user = await auth_service.authenticate_user(db, form_data.username, form_data.password)

    if not user:
        record_failed_login(form_data.username)
        record_ip_login(client_ip)
        raise HTTPException(
            status_code=401,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Success: clear any accumulated failures for this account/IP.
    reset_login_state(form_data.username)
    _ip_login_times[client_ip].clear()

    # T3.3: when MFA is enabled and enrolled, do not issue tokens yet. Return a
    # short-lived single-purpose token that can only be used with /auth/mfa/verify.
    if user.mfa_enabled and user.mfa_secret:
        mfa_token = auth_service.create_access_token(
            data={"sub": str(user.id), "type": "mfa", "username": user.username},
            expires_delta=timedelta(minutes=5),
        )
        return {"mfa_required": True, "mfa_token": mfa_token}

    # Update last login
    user.last_login = datetime.utcnow()
    await db.commit()

    return await _issue_login_tokens(db, user)


async def _issue_login_tokens(db: AsyncSession, user: User) -> dict:
    """Issue an access token and a refresh token for an authenticated user."""
    access_token = auth_service.create_access_token(
        data={"sub": str(user.id), "role": user.role, "username": user.username}
    )
    # Issue a refresh token the client can use to mint new access tokens without
    # re-entering credentials (feature gap #1b: refresh-token rotation).
    refresh_token = await auth_service.issue_refresh_token(db, user.id)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": user.role,
            # H10: secondary/custom roles so the UI can allow multi-role users.
            "roles": user.roles or [],
            "full_name": user.full_name,
        },
    }


@router.post("/auth/mfa/verify")
async def verify_mfa_login(data: dict = Body(...), db: AsyncSession = Depends(get_db)):
    """Complete an MFA login: exchange mfa_token + TOTP code for real tokens."""
    token = data.get("mfa_token") or ""
    code = data.get("code") or ""
    payload = auth_service.decode_token(token) if token else None
    if not payload or payload.get("type") != "mfa":
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired MFA token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user = await auth_service.get_user_by_id(db, int(payload.get("sub")))
    except (TypeError, ValueError):
        user = None
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid or expired MFA token")

    if check_login_rate_limit(user.username):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
        )

    if not user.mfa_enabled or not user.mfa_secret:
        raise HTTPException(status_code=400, detail="MFA is not enabled for this user")

    ok, counter = mfa_service.verify_totp(
        user.mfa_secret, code, last_counter=user.mfa_last_used_counter
    )
    if not ok:
        record_failed_login(user.username)
        raise HTTPException(status_code=401, detail="Invalid authentication code")

    reset_login_state(user.username)
    user.mfa_last_used_counter = counter
    user.last_login = datetime.utcnow()
    await db.commit()
    return await _issue_login_tokens(db, user)


@router.get("/auth/mfa/status")
async def mfa_status(current_user: User = Depends(get_current_user)):
    """Return whether MFA is active for the signed-in user."""
    return {"mfa_enabled": bool(current_user.mfa_enabled and current_user.mfa_secret)}


@router.post("/auth/mfa/setup")
async def setup_mfa(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start TOTP enrollment: generate a secret and return provisioning data."""
    if current_user.mfa_enabled:
        raise HTTPException(
            status_code=400, detail="MFA is already enabled. Disable it first."
        )
    secret = mfa_service.generate_secret()
    current_user.mfa_secret = secret
    current_user.mfa_last_used_counter = None
    await db.commit()
    return {
        "secret": secret,
        "otpauth_url": mfa_service.build_otpauth_url(
            secret, current_user.username or current_user.email or str(current_user.id)
        ),
        "issuer": mfa_service.ISSUER,
        "digits": mfa_service.DIGITS,
        "period": mfa_service.PERIOD,
    }


@router.post("/auth/mfa/enable")
async def enable_mfa(
    data: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Confirm enrollment with a valid code and turn MFA on."""
    if current_user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is already enabled")
    if not current_user.mfa_secret:
        raise HTTPException(status_code=400, detail="Start MFA setup first")
    ok, counter = mfa_service.verify_totp(
        current_user.mfa_secret,
        data.get("code"),
        last_counter=current_user.mfa_last_used_counter,
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid authentication code")
    current_user.mfa_enabled = True
    current_user.mfa_last_used_counter = counter
    await db.commit()
    return {"message": "MFA enabled", "mfa_enabled": True}


@router.post("/auth/mfa/disable")
async def disable_mfa(
    data: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Turn MFA off after re-checking the password and a current code."""
    if not current_user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is not enabled")
    if not pwd_context.verify(data.get("password") or "", current_user.password_hash or ""):
        raise HTTPException(status_code=400, detail="Incorrect password")
    ok, _counter = mfa_service.verify_totp(
        current_user.mfa_secret,
        data.get("code"),
        last_counter=current_user.mfa_last_used_counter,
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid authentication code")
    current_user.mfa_enabled = False
    current_user.mfa_secret = None
    current_user.mfa_last_used_counter = None
    await db.commit()
    return {"message": "MFA disabled", "mfa_enabled": False}


# ---------------------------------------------------------------------------
# T3.4: OIDC single sign-on (authorization code flow)
# ---------------------------------------------------------------------------

def _sso_frontend_base() -> str:
    return (settings.oidc_frontend_url or "").strip().rstrip("/")


def _sso_error_redirect(message: str) -> RedirectResponse:
    base = _sso_frontend_base()
    return RedirectResponse(
        url=f"{base}/sso-callback?error={quote(message)}", status_code=302
    )


@router.get("/auth/sso/providers")
async def list_sso_providers():
    """Public list of enabled SSO providers for the login page."""
    return {"providers": oidc_service.public_providers() + saml_service.public_providers()}


@router.get("/auth/oidc/login")
async def oidc_login(request: Request):
    """Start the OIDC login: redirect the browser to the identity provider."""
    if not oidc_service.is_enabled():
        raise HTTPException(status_code=400, detail="OIDC single sign-on is not enabled")
    try:
        metadata = await oidc_service.discover(settings.oidc_issuer_url)
    except Exception as exc:  # noqa: BLE001 - surfaced to the caller
        raise HTTPException(status_code=502, detail=f"OIDC discovery failed: {exc}")

    redirect_uri = settings.oidc_redirect_uri or (
        str(request.base_url).rstrip("/") + "/auth/oidc/callback"
    )
    nonce = secrets.token_urlsafe(24)
    state = auth_service.create_access_token(
        {"type": "oidc_state", "nonce": nonce, "redirect_uri": redirect_uri},
        expires_delta=timedelta(minutes=10),
    )
    url = oidc_service.build_authorize_url(
        metadata,
        settings.oidc_client_id,
        redirect_uri,
        settings.oidc_scopes,
        state,
        nonce,
    )
    return RedirectResponse(url=url, status_code=302)


@router.get("/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    error_description: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Handle the identity-provider redirect, verify the ID token, sign the user in."""
    if error:
        detail = f"{error}: {error_description}" if error_description else error
        return _sso_error_redirect(detail)
    if not oidc_service.is_enabled():
        raise HTTPException(status_code=400, detail="OIDC single sign-on is not enabled")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state")

    state_payload = auth_service.decode_token(state)
    if not state_payload or state_payload.get("type") != "oidc_state":
        raise HTTPException(status_code=400, detail="Invalid or expired SSO state")
    redirect_uri = state_payload.get("redirect_uri") or settings.oidc_redirect_uri or (
        str(request.base_url).rstrip("/") + "/auth/oidc/callback"
    )

    try:
        metadata = await oidc_service.discover(settings.oidc_issuer_url)
        tokens = await oidc_service.exchange_code(metadata, code, redirect_uri)
        jwks = await oidc_service.fetch_jwks(metadata)
        claims = oidc_service.verify_id_token(
            tokens["id_token"],
            jwks,
            metadata.get("issuer") or settings.oidc_issuer_url,
            settings.oidc_client_id,
            state_payload.get("nonce"),
        )
        user = await oidc_service.resolve_or_provision_user(db, claims)
    except PermissionError as exc:
        return _sso_error_redirect(str(exc))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surfaced to the browser
        raise HTTPException(status_code=400, detail=f"SSO login failed: {exc}")

    user.last_login = datetime.utcnow()
    await db.commit()

    # Short-lived one-time exchange token: the SPA trades it for normal tokens via
    # POST /auth/oidc/exchange. The token is revoked on first use.
    exchange = auth_service.create_access_token(
        {"sub": str(user.id), "type": "oidc_exchange"},
        expires_delta=timedelta(minutes=2),
    )
    base = _sso_frontend_base()
    return RedirectResponse(
        url=f"{base}/sso-callback?code={quote(exchange)}", status_code=302
    )


@router.post("/auth/oidc/exchange")
async def oidc_exchange(data: dict = Body(...), db: AsyncSession = Depends(get_db)):
    """Trade a one-time SSO exchange token for access and refresh tokens."""
    token = data.get("code") or ""
    payload = auth_service.decode_token(token) if token else None
    if not payload or payload.get("type") != "oidc_exchange":
        raise HTTPException(status_code=401, detail="Invalid or expired SSO code")
    if await auth_service.is_token_revoked(db, payload.get("jti"), payload):
        raise HTTPException(status_code=401, detail="Invalid or expired SSO code")
    try:
        user = await auth_service.get_user_by_id(db, int(payload.get("sub")))
    except (TypeError, ValueError):
        user = None
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid or expired SSO code")
    jti = payload.get("jti")
    if jti:
        await auth_service.revoke_token(db, jti, reason="oidc_exchange")
    return await _issue_login_tokens(db, user)


# ---------------------------------------------------------------------------
# T3.4: SAML 2.0 single sign-on (SP-initiated, HTTP-POST response)
# ---------------------------------------------------------------------------

def _saml_frontend_base() -> str:
    return (settings.saml_frontend_url or settings.oidc_frontend_url or "").strip().rstrip("/")


def _saml_error_redirect(message: str) -> RedirectResponse:
    base = _saml_frontend_base()
    return RedirectResponse(
        url=f"{base}/sso-callback?error={quote(message)}", status_code=302
    )


@router.get("/auth/saml/login")
async def saml_login(request: Request):
    """Start SAML login: redirect the browser to the IdP SSO URL."""
    if not saml_service.is_enabled():
        raise HTTPException(status_code=400, detail="SAML single sign-on is not enabled")
    base = str(request.base_url).rstrip("/")
    acs = saml_service.acs_url(base)
    request_id = "_" + secrets.token_hex(16)
    relay_state = auth_service.create_access_token(
        {
            "type": "saml_state",
            "request_id": request_id,
            "acs_url": acs,
            "nonce": secrets.token_urlsafe(16),
        },
        expires_delta=timedelta(minutes=10),
    )
    url = saml_service.build_authn_request(
        settings.saml_idp_sso_url,
        saml_service.sp_entity_id(),
        acs,
        request_id,
        relay_state,
    )
    return RedirectResponse(url=url, status_code=302)


@router.post("/auth/saml/acs")
async def saml_acs(
    request: Request,
    SAMLResponse: str = Form(...),
    RelayState: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """Handle the IdP's SAML Response POST, verify it, sign the user in."""
    if not saml_service.is_enabled():
        raise HTTPException(status_code=400, detail="SAML single sign-on is not enabled")
    if not RelayState:
        return _saml_error_redirect("Missing SAML RelayState")
    state_payload = auth_service.decode_token(RelayState)
    if not state_payload or state_payload.get("type") != "saml_state":
        return _saml_error_redirect("Invalid or expired SSO state")
    if await auth_service.is_token_revoked(db, state_payload.get("jti"), state_payload):
        return _saml_error_redirect("Invalid or expired SSO state")

    base = str(request.base_url).rstrip("/")
    acs = state_payload.get("acs_url") or saml_service.acs_url(base)
    try:
        claims = saml_service.verify_response(
            SAMLResponse,
            settings.saml_idp_x509_cert,
            saml_service.sp_entity_id(),
            acs,
            expected_request_id=state_payload.get("request_id"),
        )
        user = await saml_service.resolve_or_provision_user(db, claims)
    except (PermissionError, ValueError) as exc:
        return _saml_error_redirect(str(exc))
    except Exception:  # noqa: BLE001 - surfaced to the browser as a generic error
        logger.exception("SAML login failed")
        return _saml_error_redirect("SAML login failed")

    jti = state_payload.get("jti")
    if jti:
        await auth_service.revoke_token(db, jti, reason="saml_state")
    user.last_login = datetime.utcnow()
    await db.commit()

    # Short-lived one-time exchange token: the SPA trades it for normal tokens via
    # POST /auth/oidc/exchange (shared SSO exchange endpoint). Revoked on first use.
    exchange = auth_service.create_access_token(
        {"sub": str(user.id), "type": "oidc_exchange"},
        expires_delta=timedelta(minutes=2),
    )
    base_front = _saml_frontend_base()
    return RedirectResponse(
        url=f"{base_front}/sso-callback?code={quote(exchange)}", status_code=302
    )


@router.post("/auth/logout")
async def logout(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db)):
    """Server-side token revocation (logout).

    Records the token's ``jti`` in the revocation blocklist so it is rejected by
    :func:`get_current_user` until its ``exp`` passes — even though the JWT is
    still cryptographically valid. Idempotent: logging out an already-revoked
    (or expired) token is a harmless no-op.
    """
    payload = auth_service.decode_token(token)
    jti = payload.get("jti") if payload else None
    if jti:
        await auth_service.revoke_token(db, jti, reason="logout")
    return {"success": True, "message": "Logged out"}


@router.post("/auth/refresh")
async def refresh(body: RefreshTokenRequest, db: AsyncSession = Depends(get_db)):
    """Exchange a refresh token for a new access (+ rotated) refresh token.

    Does not require a valid access token — that is the whole point. On any
    invalid/expired/leaked token we return 401 with a generic message so we do
    not leak which tokens are valid.
    """
    result = await auth_service.rotate_refresh_token(db, body.refresh_token)
    if result is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "access_token": result["access_token"],
        "refresh_token": result["refresh_token"],
        "token_type": "bearer",
        "user": result["user"],
    }


@router.post("/auth/logout-refresh")
async def logout_refresh(body: RefreshTokenRequest, db: AsyncSession = Depends(get_db)):
    """Revoke a single refresh token (sign out this device/session)."""
    revoked = await auth_service.revoke_single_refresh_token(db, body.refresh_token)
    return {"success": revoked, "message": "Refresh token revoked" if revoked else "No active refresh token to revoke"}


@router.post("/auth/logout-all")
async def logout_all(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Revoke every active refresh token for the current user (sign out everywhere)."""
    count = await auth_service.revoke_all_user_refresh_tokens(db, current_user.id)
    return {"success": True, "message": f"Revoked {count} refresh token(s)"}


@router.get("/auth/sessions")
async def list_sessions(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List the current user's active refresh tokens (sessions)."""
    sessions = await auth_service.list_active_refresh_tokens(db, current_user.id)
    return paginate_sequence(sessions, page, page_size)


@router.delete("/auth/sessions/{session_id}")
async def revoke_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke a single session (device) by id -- the Active Sessions "sign out" button.

    Ownership is checked server-side, so a user can only revoke their own sessions.
    """
    revoked = await auth_service.revoke_refresh_token_by_id(db, session_id, current_user.id)
    if not revoked:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"success": True, "message": "Session signed out"}


@router.put("/auth/me/password")
async def change_password(
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Change the current user's password"""
    old_password = body.get("old_password", "")
    new_password = body.get("new_password", "")

    if not old_password or not new_password:
        raise HTTPException(status_code=400, detail="Both old_password and new_password are required")

    # Enforce the configured password policy (findings T3.5) instead of the old
    # hard-coded length check.
    try:
        policy = await load_password_policy(db)
        validate_password(new_password, policy)
    except PasswordPolicyError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # pwd_context is imported at module level (native bcrypt via auth_service).
    if not pwd_context.verify(old_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    current_user.password_hash = pwd_context.hash(new_password)
    # Invalidate every session/token issued before this moment (findings #2):
    # - access tokens: verify_token rejects any token with iat < password_changed_at
    # - refresh tokens: retire all active refresh tokens for the user
    # - API tokens: deactivate all of the user's API tokens
    current_user.password_changed_at = _utcnow()

    await auth_service.revoke_all_user_refresh_tokens(db, current_user.id)
    await db.execute(
        update(APIToken).where(APIToken.user_id == current_user.id).values(is_active=False)
    )
    # N13: if this was the bootstrapped admin, retire the stored bootstrap password.
    await _clear_bootstrap_password(db, current_user)
    await db.commit()

    return {"message": "Password changed successfully"}


# H1 fix: allowlist of roles a self-registering user can claim.
# Admins assign higher roles via the dedicated POST /auth/users endpoint (findings #31).
_ALLOWED_SELF_REGISTER_ROLES = frozenset({"user"})

# Roles an admin may directly assign when creating an account via POST /auth/users.
# These are the roles the system actually recognizes (see get_current_* dependencies).
_VALID_ADMIN_CREATED_ROLES = frozenset({"user", "staff", "developer", "admin", "cmdb_manager"})

# H8 fix: fields to exclude from custom_data on registration.
# The full JSON body was previously stored as-is, leaking password/role/email.
_RESERVED_REGISTRATION_FIELDS = frozenset({
    "username", "email", "password", "full_name", "role",
})


@router.post("/auth/register")
async def register(
    request: Request,
    username: Optional[str] = None,
    email: Optional[str] = None,
    password: Optional[str] = None,
    full_name: Optional[str] = None,
    role: str = "user",
    db: AsyncSession = Depends(get_db)
):
    """Register a new user (admin creates users, self-service defaults to 'user' role).

    H1 fix: role is validated against an allowlist; unknown roles default to 'user'.
    H8 fix: custom_data excludes reserved fields (password, role, email, username).

    Second review H11: credentials are accepted from the JSON body (preferred).
    Query parameters still work for older clients, but the frontend no longer
    sends passwords in the URL.
    """
    try:
        body = await request.json()
    except (json.JSONDecodeError, RuntimeError):
        body = {}
    if not isinstance(body, dict):
        body = {}

    # Credentials: JSON body fields win over missing query params; all are required.
    username = username or (body.get("username") if isinstance(body.get("username"), str) else None)
    email = email or (body.get("email") if isinstance(body.get("email"), str) else None)
    password = password or (body.get("password") if isinstance(body.get("password"), str) else None)
    if not full_name and isinstance(body.get("full_name"), str):
        full_name = body["full_name"]
    if role in ("", None) and isinstance(body.get("role"), str):
        role = body["role"]
    if not username or not email or not password:
        raise HTTPException(
            status_code=422, detail="username, email and password are required"
        )

    # Second review security item: operators can close open self-registration.
    if not settings.allow_self_registration:
        raise HTTPException(status_code=403, detail="Self-registration is disabled")

    # Second review security item: bound open self-registration per client IP.
    client = getattr(request, "client", None)
    reg_ip = getattr(client, "host", None) or "unknown"
    if check_register_rate_limit(reg_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many registration requests. Please try again later.",
        )
    record_register_request(reg_ip)

    # H1: validate role against allowlist -- unknown roles become "user"
    if role not in _ALLOWED_SELF_REGISTER_ROLES:
        role = "user"

    # H8: extract only non-reserved fields as custom_data
    custom_data = None
    if body:
        filtered = {k: v for k, v in body.items() if k not in _RESERVED_REGISTRATION_FIELDS}
        if filtered:
            custom_data = filtered

    try:
        user = await auth_service.create_user(
            db=db,
            username=username,
            email=email,
            password=password,
            role=role,
            full_name=full_name or username,
            custom_data=custom_data,
            is_verified=False,  # findings #30: self-registration starts unverified
        )

        # Findings #30: self-registration creates an *unverified* account. Email a
        # short-lived verification token so the caller can prove ownership before
        # the account can authenticate (get_current_user rejects unverified users).
        # Best-effort: registration still succeeds even if SMTP is unavailable.
        verification_token = auth_service.create_verification_token(user.id)
        # Reconstruct the app root from the request URL so the verification link is
        # absolute. `Request.url_root` / `.scheme` / `.netloc` were removed in newer
        # Starlette releases, so parse `request.url` (stable across versions) instead.
        _parsed_url = urlparse(str(request.url))
        base = f"{_parsed_url.scheme}://{_parsed_url.netloc}"
        verify_link = f"{base}/auth/verify-email?token={verification_token}"
        try:
            from app.services.email_service import send_email
            send_email(
                to=email,
                subject="Verify your PythonWorkflow account",
                body=(
                    "Welcome! Confirm your email address to activate your account:\n\n"
                    f"{verify_link}\n\nThis link expires in 24 hours."
                ),
            )
        except Exception as exc:  # never block registration on email delivery
            logger.warning("Failed to send verification email to %s: %s", email, exc)

        return {
            "message": "User created. Check your email to verify your account.",
            "user": {
                "id": user.id,
                "username": user.username,
                "email": user.email,
                "role": user.role,
                "is_verified": user.is_verified
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/auth/users")
async def create_user_account(
    request: Request,
    username: Optional[str] = None,
    email: Optional[str] = None,
    password: Optional[str] = None,
    full_name: Optional[str] = None,
    role: str = "user",
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only: create a user account with an explicitly requested role.

    Findings #31: self-service ``register`` downgrades any role outside
    ``_ALLOWED_SELF_REGISTER_ROLES`` ({"user"}) to "user", so admins could not
    create staff/developer/admin accounts through it (the account was silently
    created as a restricted "user"). This endpoint requires an admin and honors
    the requested role directly. Admin-created accounts are trusted, so they start
    verified (is_verified=True) and can authenticate immediately.
    """
    # Optional JSON body carries the credentials (preferred, H11) and custom
    # fields (same convention as PUT /auth/users/{id}). Query params still work.
    try:
        body = await request.json()
    except (json.JSONDecodeError, RuntimeError):
        body = {}
    if not isinstance(body, dict):
        body = {}
    username = username or (body.get("username") if isinstance(body.get("username"), str) else None)
    email = email or (body.get("email") if isinstance(body.get("email"), str) else None)
    password = password or (body.get("password") if isinstance(body.get("password"), str) else None)
    if not full_name and isinstance(body.get("full_name"), str):
        full_name = body["full_name"]
    if role == "user" and isinstance(body.get("role"), str) and body.get("role"):
        role = body["role"]
    if not username or not email or not password:
        raise HTTPException(
            status_code=422, detail="username, email and password are required"
        )

    if role not in _VALID_ADMIN_CREATED_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid role {role!r}; allowed roles: {sorted(_VALID_ADMIN_CREATED_ROLES)}",
        )

    filtered = {k: v for k, v in body.items() if k not in _RESERVED_REGISTRATION_FIELDS}
    custom_data = filtered or None

    try:
        user = await auth_service.create_user(
            db=db,
            username=username,
            email=email,
            password=password,
            role=role,
            full_name=full_name or username,
            custom_data=custom_data,
            is_verified=True,  # admin-created accounts are trusted
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {
        "message": "User created successfully",
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": user.role,
            "is_verified": user.is_verified,
        }
    }


class ImportUsersRequest(BaseModel):
    rows: List[dict]


@router.post("/auth/users/import")
async def import_users(
    body: ImportUsersRequest,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only CSV import: create users row by row and report each result.

    Rows are plain dicts with keys ``username``, ``email``, ``full_name``,
    ``role`` (default ``user``) and ``password``. A bad row never stops the
    import; it is returned in ``skipped`` with a reason. The password policy and
    duplicate checks from ``auth_service.create_user`` apply to every row.
    """
    if len(body.rows) > 500:
        raise HTTPException(status_code=400, detail="Too many rows in one import (max 500)")

    created: List[dict] = []
    skipped: List[dict] = []
    for index, row in enumerate(body.rows, start=1):
        if not isinstance(row, dict):
            skipped.append({"row": index, "username": "", "reason": "Row is not an object"})
            continue
        username = str(row.get("username") or "").strip()
        email = str(row.get("email") or "").strip()
        password = str(row.get("password") or "")
        full_name = str(row.get("full_name") or username).strip()
        role = str(row.get("role") or "user").strip().lower() or "user"

        missing = [name for name, value in (("username", username), ("email", email), ("password", password)) if not value]
        if missing:
            skipped.append({"row": index, "username": username, "reason": "Missing " + ", ".join(missing)})
            continue
        if role not in _VALID_ADMIN_CREATED_ROLES:
            skipped.append({"row": index, "username": username, "reason": f"Invalid role '{role}'"})
            continue
        try:
            user = await auth_service.create_user(
                db=db,
                username=username,
                email=email,
                password=password,
                role=role,
                full_name=full_name,
                is_verified=True,
            )
        except ValueError as exc:
            skipped.append({"row": index, "username": username, "reason": str(exc)})
            continue
        created.append({
            "row": index,
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": user.role,
        })

    return {"created": created, "skipped": skipped, "total": len(body.rows)}


@router.post("/auth/verify-email")
async def verify_email(
    token: str = Query(..., description="Verification token emailed at registration"),
    db: AsyncSession = Depends(get_db),
):
    """Confirm an email address using the token emailed at registration.

    Findings #30: self-registered accounts start unverified and cannot
    authenticate (get_current_user returns 403) until this endpoint sets
    ``is_verified=True``. The token is a signed JWT, so validation is
    stateless and does not require the revocation path.
    """
    payload = auth_service.decode_token(token)
    if not payload or payload.get("type") != "email_verification":
        raise HTTPException(status_code=400, detail="Invalid or expired verification token")
    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=400, detail="Invalid verification token")
    try:
        user = await auth_service.get_user_by_id(db, int(user_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid verification token")
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_verified:
        return {"message": "Email already verified"}
    user.is_verified = True
    await db.commit()
    return {"message": "Email verified successfully"}


# Self-service password reset. The response is always the same so the endpoint
# cannot be used to find out if an email address or username exists.
PASSWORD_RESET_REQUEST_MESSAGE = (
    "If an account with that email exists, a reset link has been sent. Check your inbox."
)


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


def _password_reset_token_is_fresh(payload: dict, user: User) -> bool:
    """True when the reset token was issued after the last password change."""
    changed_at = getattr(user, "password_changed_at", None)
    if changed_at is None:
        return True
    iat = payload.get("iat")
    if iat is None:
        return False
    iat_dt = datetime.fromtimestamp(int(iat), tz=timezone.utc)
    return iat_dt >= _as_aware(changed_at)


@router.post("/auth/forgot-password")
async def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Send a one-hour password reset link to the email (or username) given.

    Always returns the same generic message, even for unknown or inactive
    accounts, so callers cannot enumerate users. Email delivery is best effort.
    Requests are rate limited per client IP (second review H2).
    """
    client_ip = request.client.host if request.client else (
        (request.headers.get("X-Forwarded-For").split(",")[0].strip())
        if request.headers.get("X-Forwarded-For") else "unknown"
    )
    if check_password_reset_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many password reset requests. Please try again later.",
        )
    record_password_reset_request(client_ip)

    identifier = (body.email or "").strip()
    if identifier:
        stmt = select(User).where(
            (func.lower(User.email) == identifier.lower())
            | (User.username == identifier)
        )
        result = await db.execute(stmt)
        user = result.scalars().first()
        if user is not None and user.is_active:
            _send_password_reset_email(request, user)
    return {"message": PASSWORD_RESET_REQUEST_MESSAGE}


def _frontend_base_url(request: Request) -> str:
    """Return the trusted frontend base URL for links in emails.

    Second review H2: the reset link used the request ``Origin`` header with no
    allowlist, so an attacker could make the victim's reset link point at the
    attacker's domain. Now: FRONTEND_URL wins when set; otherwise an Origin is
    accepted only when it matches an entry in ``cors_origins``; otherwise the
    API host from the request is used.
    """
    configured = (settings.frontend_url or "").strip().rstrip("/")
    if configured:
        return configured
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    allowed = {
        (o or "").strip().rstrip("/").lower()
        for o in (settings.cors_origins or [])
        if (o or "").strip()
    }
    if origin and origin.lower() in allowed:
        return origin
    parsed_url = urlparse(str(request.url))
    return f"{parsed_url.scheme}://{parsed_url.netloc}"


def _send_password_reset_email(request: Request, user: User) -> bool:
    """Email a password reset link to ``user``. Best effort; returns True when sent."""
    if not user.email:
        return False
    token = auth_service.create_password_reset_token(user.id)
    # The reset page lives in the frontend. Use only a trusted base URL (see
    # _frontend_base_url); never trust an arbitrary Origin header.
    frontend_base = _frontend_base_url(request)
    reset_link = f"{frontend_base}/reset-password?token={quote(token)}"
    try:
        from app.services.email_service import send_email
        result = send_email(
            to=user.email,
            subject="Reset your PythonWorkflow password",
            body=(
                "We received a request to reset your password.\n\n"
                f"Open this link to set a new password:\n\n{reset_link}\n\n"
                "This link expires in 1 hour. If you did not ask for a reset, "
                "you can ignore this email."
            ),
        )
        return bool(isinstance(result, dict) and result.get("sent"))
    except Exception as exc:  # never reveal delivery state to the caller
        logger.warning("Failed to send password reset email to %s: %s", user.email, exc)
        return False


@router.post("/auth/users/{user_id}/invite")
async def invite_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin-only: email a user a reset link so they can set their own password."""
    user = await auth_service.get_user_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=400, detail="User is inactive")
    sent = _send_password_reset_email(request, user)
    return {
        "sent": sent,
        "message": (
            "Invitation email sent"
            if sent
            else "Invitation email could not be sent. Check the SMTP settings."
        ),
    }


@router.post("/auth/reset-password")
async def reset_password(
    body: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
):
    """Set a new password with a reset token from the emailed link.

    The token is single use: a successful reset updates ``password_changed_at``
    and any token issued before that moment is rejected. All refresh tokens and
    API tokens are revoked, and a bootstrapped admin password is retired.
    """
    payload = auth_service.decode_token(body.token or "")
    if not payload or payload.get("type") != "password_reset":
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
    user_id = payload.get("sub")
    try:
        user = await auth_service.get_user_by_id(db, int(user_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
    if user is None or not user.is_active or not _password_reset_token_is_fresh(payload, user):
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    try:
        policy = await load_password_policy(db)
        validate_password(body.new_password, policy)
    except PasswordPolicyError as e:
        raise HTTPException(status_code=400, detail=str(e))

    user.password_hash = pwd_context.hash(body.new_password)
    user.password_changed_at = _utcnow()
    await auth_service.revoke_all_user_refresh_tokens(db, user.id)
    await db.execute(
        update(APIToken).where(APIToken.user_id == user.id).values(is_active=False)
    )
    await _clear_bootstrap_password(db, user)
    await db.commit()
    return {"message": "Password reset successfully"}


@router.get("/auth/me")
async def get_current_user_info(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get current user information, including the tenants they belong to.

    ``tenants`` lists every tenant the user is a member of (default + additional) so
    the frontend can render the tenant switcher. ``active_tenant_id`` is the tenant
    selected for this request (via the X-Tenant-Id header), or the user's default when
    none was requested.
    """
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        # H10: secondary/custom roles so the UI can allow multi-role users.
        "roles": user.roles or [],
        "is_active": user.is_active,
        "mfa_enabled": user.mfa_enabled,
        "groups": [{"id": g.id, "name": g.name} for g in user.groups],
        "tenants": await list_member_tenants(db, user),
        "active_tenant_id": get_active_tenant_id(),
    }


@router.get("/auth/setup-required")
async def check_setup_required(db: AsyncSession = Depends(get_db)):
    """Check if setup is required (no users exist)"""
    from sqlalchemy import select

    from app.models.auth import User

    stmt = select(User)
    result = await db.execute(stmt)
    users = result.scalars().all()

    return {
        "setup_required": len(users) == 0,
        "user_count": len(users)
    }


@router.get("/auth/users")
async def list_users(
    role: Optional[str] = None,
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """List all users (admin/developer). By default excludes deactivated users."""
    users = await auth_service.list_users(db, role=role, is_active=None if include_inactive else True)
    return paginate_sequence([
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "full_name": u.full_name,
            "role": u.role,
            "is_active": u.is_active,
            "mfa_enabled": u.mfa_enabled,
            "groups": [{"id": g.id, "name": g.name} for g in u.groups],
            "created_at": u.created_at,
            "last_login": u.last_login,
            "custom_data": u.custom_data or {}
        }
        for u in users
    ], page, page_size)


@router.put("/auth/users/{user_id}")
async def update_user(
    request: Request,
    user_id: int,
    email: Optional[str] = None,
    full_name: Optional[str] = None,
    role: Optional[str] = None,
    roles: Optional[str] = None,  # JSON array of roles
    is_active: Optional[bool] = None,
    mfa_enabled: Optional[bool] = None,
    password: Optional[str] = None,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Update user (admin only)"""
    import json
    # Keys handled as explicit query params above. Anything else in the JSON
    # body is treated as custom_data, but these reserved keys must be stripped so
    # they are not silently persisted into custom_data and later echoed back by
    # list_users (findings #3).
    _RESERVED_UPDATE_KEYS = frozenset(
        {"email", "full_name", "role", "roles", "is_active", "mfa_enabled", "password"}
    )
    try:
        body = await request.json()
        if body:
            custom_data = {k: v for k, v in body.items() if k not in _RESERVED_UPDATE_KEYS}
        else:
            custom_data = None

        # Parse roles JSON array if provided
        parsed_roles = None
        if roles:
            try:
                parsed_roles = json.loads(roles)
                if not isinstance(parsed_roles, list):
                    raise ValueError("roles must be a JSON array")
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="Invalid roles JSON")

        # Admins can only update non-admin users unless they're updating themselves
        if role and role != "admin" and admin_user.id != user_id:
            pass  # Allow role change for non-admins

        if mfa_enabled is True:
            # T3.3: MFA must be enrolled by the user (secret + verified code);
            # an admin cannot switch it on for someone else.
            target = await auth_service.get_user_by_id(db, user_id)
            if target is not None and not target.mfa_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="MFA can only be enabled by the user in their own account",
                )

        kwargs = {}
        if email is not None:
            kwargs["email"] = email
        if full_name is not None:
            kwargs["full_name"] = full_name
        if role is not None:
            kwargs["role"] = role
        if parsed_roles is not None:
            kwargs["roles"] = parsed_roles
        if is_active is not None:
            kwargs["is_active"] = is_active
        if mfa_enabled is not None:
            kwargs["mfa_enabled"] = mfa_enabled
        if password is not None:
            kwargs["password"] = password
        if custom_data is not None:
            kwargs["custom_data"] = custom_data

        user = await auth_service.update_user(db, user_id, **kwargs)
        # N13: an admin password reset also retires a stale bootstrap password.
        if password is not None and user is not None:
            if await _clear_bootstrap_password(db, user):
                await db.commit()

        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "roles": user.roles or [],
            "is_active": user.is_active
        }
    except PasswordPolicyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise


@router.delete("/auth/users/{user_id}")
async def delete_user(
    user_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate user (admin only)"""
    success = await auth_service.delete_user(db, user_id)
    if not success:
        raise HTTPException(status_code=404, detail="User not found")

    return {"message": "User deactivated successfully"}


@router.get("/auth/groups")
async def list_groups(
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """List all groups (admin/developer only). By default excludes deactivated groups."""
    groups = await auth_service.list_groups(db, include_inactive=include_inactive)
    return paginate_sequence([
        {
            "id": g.id,
            "name": g.name,
            "description": g.description,
            "group_type": g.group_type,
            "is_active": g.is_active,
            "user_count": len(g.users),
            "users": [{"id": u.id, "username": u.username} for u in g.users],
            "custom_data": g.custom_data or {},
        }
        for g in groups
    ], page, page_size)


@router.post("/auth/groups")
async def create_group(
    name: str,
    description: Optional[str] = "",
    group_type: str = "internal",
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Create a new group (admin only)"""
    try:
        group = await auth_service.create_group(db, name, description, group_type)
        return {
            "id": group.id,
            "name": group.name,
            "description": group.description,
            "group_type": group.group_type
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/auth/groups/{group_id}")
async def update_group(
    group_id: int,
    name: Optional[str] = None,
    description: Optional[str] = None,
    group_type: Optional[str] = None,
    is_active: Optional[bool] = None,
    custom_data: Optional[dict] = None,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Update a group (admin only)"""
    kwargs = {}
    if name is not None:
        kwargs["name"] = name
    if description is not None:
        kwargs["description"] = description
    if group_type is not None:
        kwargs["group_type"] = group_type
    if is_active is not None:
        kwargs["is_active"] = is_active

    try:
        group = await auth_service.update_group(db, group_id, **kwargs)
        if custom_data is not None:
            group.custom_data = custom_data
            await db.commit()
            await db.refresh(group)
        return {
            "id": group.id,
            "name": group.name,
            "description": group.description,
            "group_type": group.group_type,
            "is_active": group.is_active,
            "custom_data": group.custom_data or {},
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/auth/groups/{group_id}")
async def delete_group(
    group_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate a group (admin only)"""
    success = await auth_service.delete_group(db, group_id)
    if not success:
        raise HTTPException(status_code=404, detail="Group not found")
    return {"message": "Group deactivated successfully"}


@router.put("/auth/users/{user_id}/groups")
async def set_user_groups(
    user_id: int,
    group_ids: List[int],
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Replace the set of groups a user belongs to (admin only)"""
    try:
        user = await auth_service.set_user_groups(db, user_id, group_ids)
        return {
            "message": "User groups updated successfully",
            "groups": [{"id": g.id, "name": g.name} for g in user.groups]
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/auth/groups/{group_id}/users/{user_id}")
async def add_user_to_group(
    group_id: int,
    user_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Add user to group (admin only)"""
    try:
        await auth_service.add_user_to_group(db, user_id, group_id)
        return {"message": f"User {user_id} added to group {group_id}"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/auth/groups/{group_id}/users/{user_id}")
async def remove_user_from_group(
    group_id: int,
    user_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Remove user from group (admin only)"""
    try:
        await auth_service.remove_user_from_group(db, user_id, group_id)
        return {"message": f"User {user_id} removed from group {group_id}"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _serialize_api_token(api_token: APIToken) -> dict:
    """Public API token metadata. Never includes the plaintext or hashes."""
    permissions = [p.strip() for p in (api_token.permissions or "").split(",") if p.strip()]
    workflow_ids = sorted(api_token_workflow_ids(api_token))
    expires_at = _as_aware(api_token.expires_at) if api_token.expires_at else None
    is_expired = bool(expires_at and expires_at < _utcnow())
    return {
        "id": api_token.id,
        "user_id": api_token.user_id,
        "name": api_token.name,
        "permissions": permissions,
        "workflow_ids": workflow_ids,
        "is_active": bool(api_token.is_active),
        "is_expired": is_expired,
        "expires_at": api_token.expires_at,
        "last_used_at": api_token.last_used_at,
        "created_at": api_token.created_at,
    }


@router.post("/auth/{user_id}/tokens")
async def create_api_token(
    user_id: int,
    name: str = Query(...),
    permissions: List[str] = Query(...),
    workflow_ids: Optional[List[int]] = Query(None),
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Create API token for user (admin only). Optional workflow_ids limits the token to those workflows."""
    if not name.strip():
        raise HTTPException(status_code=400, detail="Token name is required")
    if not permissions:
        raise HTTPException(status_code=400, detail="At least one permission is required")
    workflow_ids = resolve_query_default(workflow_ids)
    scope = sorted({int(w) for w in (workflow_ids or [])})
    if any(w <= 0 for w in scope):
        raise HTTPException(status_code=400, detail="Workflow ids must be positive integers")
    try:
        result = await auth_service.create_api_token(
            db, user_id, name.strip(), permissions, workflow_ids=scope or None
        )
        return {
            "message": "API token created. Save this token - it won't be shown again.",
            "token": result["token"],
            "token_name": name,
            "expires_at": result["api_token"].expires_at
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/auth/{user_id}/tokens")
async def list_api_tokens(
    user_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """List API tokens for a user without secrets (admin only)"""
    user = await auth_service.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    tokens = await auth_service.list_api_tokens(db, user_id)
    return paginate_sequence([_serialize_api_token(t) for t in tokens], page, page_size)


@router.delete("/auth/{user_id}/tokens/{token_id}")
async def revoke_api_token(
    user_id: int,
    token_id: int,
    admin_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate one API token of a user (admin only)"""
    try:
        api_token = await auth_service.revoke_api_token(db, user_id, token_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {
        "message": f"API token {token_id} revoked",
        "token": _serialize_api_token(api_token),
    }
