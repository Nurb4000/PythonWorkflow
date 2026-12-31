"""Credentials vault service — encrypted, tenant-scoped named credentials."""
import base64
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credentials import Credential
from app.utils.secret_encryption import (
    decrypt_secret,
    encrypt_secret,
    inspect_secret_value,
)

VALID_AUTH_TYPES = ("bearer", "basic", "api_key", "oauth2")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
DEFAULT_API_KEY_HEADER = "X-API-Key"
TOKEN_REFRESH_LEEWAY_SECONDS = 60
DEFAULT_TOKEN_LIFETIME_SECONDS = 3600


class CredentialValidationError(ValueError):
    """A credential field is missing or invalid."""


class CredentialNameConflict(ValueError):
    """The credential name already exists in this tenant."""


def serialize_credential(credential: Credential) -> dict[str, Any]:
    """Return non-secret metadata for API responses and UI lists."""
    expires_at = credential.access_token_expires_at
    return {
        "id": credential.id,
        "tenant_id": credential.tenant_id,
        "name": credential.name,
        "description": credential.description or "",
        "auth_type": credential.auth_type,
        "username": credential.username or "",
        "header_name": credential.header_name or "",
        "token_url": credential.token_url or "",
        "client_id": credential.client_id or "",
        "scope": credential.scope or "",
        "has_secret": bool(credential.secret_encrypted),
        "has_cached_token": bool(credential.access_token_encrypted),
        "token_expires_at": expires_at.isoformat() if expires_at else None,
        "created_by": credential.created_by,
        "created_at": credential.created_at.isoformat() if credential.created_at else None,
        "updated_at": credential.updated_at.isoformat() if credential.updated_at else None,
        "last_rotated_at": (
            credential.last_rotated_at.isoformat() if credential.last_rotated_at else None
        ),
    }


def _validate_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name.strip()):
        raise CredentialValidationError(
            "Credential name must be 1-100 characters: letters, digits, dot, dash or underscore"
        )
    return name.strip()


def _validate_auth_type(auth_type: Any) -> str:
    value = str(auth_type or "bearer").strip().lower()
    if value not in VALID_AUTH_TYPES:
        raise CredentialValidationError(
            f"Unsupported auth_type: {auth_type!r}. Allowed: {VALID_AUTH_TYPES}"
        )
    return value


def _validate_username_for_basic(auth_type: str, username: Any) -> str:
    value = str(username or "").strip()
    if auth_type == "basic" and not value:
        raise CredentialValidationError("username is required for basic auth")
    return value


def _validate_oauth2(token_url: Any, client_id: Any) -> tuple[str, str]:
    url = str(token_url or "").strip()
    if not url:
        raise CredentialValidationError("token_url is required for oauth2 auth")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise CredentialValidationError(f"Invalid OAuth2 token_url: {exc}") from exc
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise CredentialValidationError("token_url must be an http or https URL")
    client = str(client_id or "").strip()
    if not client:
        raise CredentialValidationError("client_id is required for oauth2 auth")
    return url, client


async def list_credentials(db: AsyncSession, tenant_id: int) -> list[Credential]:
    stmt = (
        select(Credential)
        .where(Credential.tenant_id == tenant_id)
        .order_by(Credential.name)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_credential(
    db: AsyncSession, tenant_id: int, credential_id: int
) -> Credential | None:
    stmt = select(Credential).where(
        Credential.id == credential_id, Credential.tenant_id == tenant_id
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_credential_by_name(
    db: AsyncSession, tenant_id: int, name: str
) -> Credential | None:
    stmt = select(Credential).where(
        Credential.tenant_id == tenant_id, Credential.name == name
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_credential(
    db: AsyncSession,
    tenant_id: int,
    data: dict[str, Any],
    created_by: int | None = None,
) -> Credential:
    name = _validate_name(data.get("name"))
    auth_type = _validate_auth_type(data.get("auth_type"))
    username = _validate_username_for_basic(auth_type, data.get("username"))
    secret = data.get("secret")
    if not isinstance(secret, str) or not secret.strip():
        raise CredentialValidationError("secret is required")
    existing = await get_credential_by_name(db, tenant_id, name)
    if existing is not None:
        raise CredentialNameConflict(f"Credential '{name}' already exists in this tenant")

    header_name = str(data.get("header_name") or "").strip()
    if auth_type == "api_key" and not header_name:
        header_name = DEFAULT_API_KEY_HEADER

    token_url = str(data.get("token_url") or "").strip()
    client_id = str(data.get("client_id") or "").strip()
    scope = str(data.get("scope") or "").strip()
    if auth_type == "oauth2":
        token_url, client_id = _validate_oauth2(token_url, client_id)

    credential = Credential(
        tenant_id=tenant_id,
        name=name,
        description=str(data.get("description") or ""),
        auth_type=auth_type,
        username=username,
        header_name=header_name,
        token_url=token_url,
        client_id=client_id,
        scope=scope,
        secret_encrypted=encrypt_secret(secret),
        created_by=created_by,
    )
    db.add(credential)
    await db.commit()
    await db.refresh(credential)
    return credential


async def update_credential(
    db: AsyncSession,
    tenant_id: int,
    credential_id: int,
    data: dict[str, Any],
) -> Credential | None:
    credential = await get_credential(db, tenant_id, credential_id)
    if credential is None:
        return None

    if "name" in data:
        name = _validate_name(data.get("name"))
        if name != credential.name:
            existing = await get_credential_by_name(db, tenant_id, name)
            if existing is not None and existing.id != credential.id:
                raise CredentialNameConflict(
                    f"Credential '{name}' already exists in this tenant"
                )
        credential.name = name
    if "description" in data:
        credential.description = str(data.get("description") or "")
    auth_type = credential.auth_type
    if "auth_type" in data:
        auth_type = _validate_auth_type(data.get("auth_type"))
        credential.auth_type = auth_type
    if "username" in data or auth_type == "basic":
        credential.username = _validate_username_for_basic(
            auth_type, data.get("username", credential.username)
        )
    if "header_name" in data:
        credential.header_name = str(data.get("header_name") or "").strip()
    if credential.auth_type == "api_key" and not credential.header_name:
        credential.header_name = DEFAULT_API_KEY_HEADER

    token_url = str(data.get("token_url", credential.token_url) or "").strip()
    client_id = str(data.get("client_id", credential.client_id) or "").strip()
    scope = str(data.get("scope", credential.scope) or "").strip()
    if auth_type == "oauth2":
        token_url, client_id = _validate_oauth2(token_url, client_id)
    oauth_settings_changed = (
        token_url != (credential.token_url or "")
        or client_id != (credential.client_id or "")
        or scope != (credential.scope or "")
        or auth_type != "oauth2"
    )
    credential.token_url = token_url
    credential.client_id = client_id
    credential.scope = scope

    secret = data.get("secret")
    secret_changed = secret is not None and str(secret) != ""
    if secret_changed:
        if not isinstance(secret, str) or not secret.strip():
            raise CredentialValidationError("secret cannot be empty")
        credential.secret_encrypted = encrypt_secret(secret)
        credential.last_rotated_at = datetime.now(UTC)
    if secret_changed or oauth_settings_changed or auth_type != "oauth2":
        _clear_cached_token(credential)

    await db.commit()
    await db.refresh(credential)
    return credential


async def rotate_credential(
    db: AsyncSession,
    tenant_id: int,
    credential_id: int,
    new_secret: Any,
) -> Credential | None:
    credential = await get_credential(db, tenant_id, credential_id)
    if credential is None:
        return None
    if not isinstance(new_secret, str) or not new_secret.strip():
        raise CredentialValidationError("secret is required")
    credential.secret_encrypted = encrypt_secret(new_secret)
    credential.last_rotated_at = datetime.now(UTC)
    _clear_cached_token(credential)
    await db.commit()
    await db.refresh(credential)
    return credential


async def delete_credential(
    db: AsyncSession, tenant_id: int, credential_id: int
) -> bool:
    credential = await get_credential(db, tenant_id, credential_id)
    if credential is None:
        return False
    await db.delete(credential)
    await db.commit()
    return True


def _clear_cached_token(credential: Credential) -> None:
    credential.access_token_encrypted = None
    credential.access_token_expires_at = None


def _decrypt_stored(value: str, label: str) -> str:
    if not value:
        raise CredentialValidationError(f"Credential has no stored {label}")
    if inspect_secret_value(value) == "undecryptable":
        raise CredentialValidationError(
            "Credential secret cannot be decrypted with the configured SECRET_KEY"
        )
    return decrypt_secret(value)


def resolve_auth_headers(credential: Credential) -> dict[str, str]:
    """Build auth headers for static credential types.

    OAuth2 credentials need a database session to cache and refresh tokens;
    use :func:`build_auth_headers` for those.
    """
    secret = _decrypt_stored(credential.secret_encrypted or "", "secret")
    if credential.auth_type == "bearer":
        return {"Authorization": f"Bearer {secret}"}
    if credential.auth_type == "basic":
        raw = f"{credential.username or ''}:{secret}".encode()
        return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}
    if credential.auth_type == "api_key":
        header = credential.header_name or DEFAULT_API_KEY_HEADER
        return {header: secret}
    if credential.auth_type == "oauth2":
        raise CredentialValidationError(
            "OAuth2 credentials require async token resolution"
        )
    raise CredentialValidationError(f"Unsupported auth_type: {credential.auth_type!r}")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _cached_oauth2_token(credential: Credential) -> str | None:
    stored = credential.access_token_encrypted or ""
    expires_at = credential.access_token_expires_at
    if not stored or expires_at is None:
        return None
    if inspect_secret_value(stored) == "undecryptable":
        raise CredentialValidationError(
            "Credential access token cannot be decrypted with the configured SECRET_KEY"
        )
    expiry = _as_utc(expires_at)
    if expiry <= datetime.now(UTC) + timedelta(seconds=TOKEN_REFRESH_LEEWAY_SECONDS):
        return None
    return decrypt_secret(stored)


async def _post_oauth2_token_request(
    client: Any,
    credential: Credential,
    request_url: str,
    request_headers: dict[str, str],
    form: dict[str, str],
    extensions: dict[str, str],
) -> Any:
    return await client.request(
        method="POST",
        url=request_url,
        headers=request_headers,
        data=form,
        timeout=15.0,
        extensions=extensions,
    )


async def _fetch_oauth2_token(
    db: AsyncSession,
    credential: Credential,
    http_client: Any = None,
) -> str:
    client_secret = _decrypt_stored(credential.secret_encrypted or "", "client secret")
    form = {
        "grant_type": "client_credentials",
        "client_id": credential.client_id or "",
        "client_secret": client_secret,
    }
    if (credential.scope or "").strip():
        form["scope"] = credential.scope.strip()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    from app.services.step_executors import _prepare_pinned_request

    try:
        target, request_headers = _prepare_pinned_request(credential.token_url, headers)
    except ValueError as exc:
        raise CredentialValidationError(f"OAuth2 token URL blocked: {exc}") from exc

    try:
        if http_client is not None:
            response = await _post_oauth2_token_request(
                http_client, credential, target.url, request_headers, form, target.extensions
            )
        else:
            import httpx

            async with httpx.AsyncClient() as client:
                response = await _post_oauth2_token_request(
                    client, credential, target.url, request_headers, form, target.extensions
                )
    except Exception as exc:
        raise CredentialValidationError(f"OAuth2 token request failed: {exc}") from exc

    if response.status_code >= 400:
        snippet = (getattr(response, "text", "") or "")[:300]
        raise CredentialValidationError(
            f"OAuth2 token request failed with HTTP {response.status_code}: {snippet}"
        )
    try:
        payload = response.json()
    except Exception as exc:
        raise CredentialValidationError("OAuth2 token response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise CredentialValidationError("OAuth2 token response must be a JSON object")
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise CredentialValidationError("OAuth2 token response has no access_token")
    token_type = str(payload.get("token_type") or "Bearer").strip().lower()
    if token_type != "bearer":
        raise CredentialValidationError(
            f"OAuth2 token_type {payload.get('token_type')!r} is not supported"
        )
    raw_expires = payload.get("expires_in", DEFAULT_TOKEN_LIFETIME_SECONDS)
    if isinstance(raw_expires, bool):
        raise CredentialValidationError("OAuth2 token expires_in is invalid")
    try:
        expires_in = float(raw_expires)
    except (TypeError, ValueError) as exc:
        raise CredentialValidationError("OAuth2 token expires_in is invalid") from exc
    if expires_in <= 0:
        raise CredentialValidationError("OAuth2 token expires_in must be positive")

    credential.access_token_encrypted = encrypt_secret(access_token)
    credential.access_token_expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
    await db.commit()
    await db.refresh(credential)
    return access_token


async def build_auth_headers(
    db: AsyncSession,
    credential: Credential,
    force_refresh: bool = False,
    http_client: Any = None,
) -> dict[str, str]:
    """Build auth headers for any credential type.

    OAuth2 uses the cached access token until 60 seconds before expiry, then
    requests a new token with the client-credentials grant. ``force_refresh``
    skips the cache (used after a 401 response).
    """
    if credential.auth_type != "oauth2":
        return resolve_auth_headers(credential)
    token = None if force_refresh else _cached_oauth2_token(credential)
    if token is None:
        token = await _fetch_oauth2_token(db, credential, http_client=http_client)
    return {"Authorization": f"Bearer {token}"}


async def auth_headers_for_name(
    db: AsyncSession, tenant_id: int, name: str, force_refresh: bool = False
) -> dict[str, str]:
    """Resolve a credential by name within one tenant and return auth headers."""
    credential = await get_credential_by_name(db, tenant_id, name)
    if credential is None:
        raise CredentialValidationError(
            f"Credential '{name}' not found in the run tenant"
        )
    return await build_auth_headers(db, credential, force_refresh=force_refresh)
