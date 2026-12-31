"""Credentials vault service — encrypted, tenant-scoped named credentials."""
import base64
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credentials import Credential
from app.utils.secret_encryption import (
    decrypt_secret,
    encrypt_secret,
    inspect_secret_value,
)

VALID_AUTH_TYPES = ("bearer", "basic", "api_key")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
DEFAULT_API_KEY_HEADER = "X-API-Key"


class CredentialValidationError(ValueError):
    """A credential field is missing or invalid."""


class CredentialNameConflict(ValueError):
    """The credential name already exists in this tenant."""


def serialize_credential(credential: Credential) -> dict[str, Any]:
    """Return non-secret metadata for API responses and UI lists."""
    return {
        "id": credential.id,
        "tenant_id": credential.tenant_id,
        "name": credential.name,
        "description": credential.description or "",
        "auth_type": credential.auth_type,
        "username": credential.username or "",
        "header_name": credential.header_name or "",
        "has_secret": bool(credential.secret_encrypted),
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

    credential = Credential(
        tenant_id=tenant_id,
        name=name,
        description=str(data.get("description") or ""),
        auth_type=auth_type,
        username=username,
        header_name=header_name,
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
    secret = data.get("secret")
    if secret is not None and str(secret) != "":
        if not isinstance(secret, str) or not secret.strip():
            raise CredentialValidationError("secret cannot be empty")
        credential.secret_encrypted = encrypt_secret(secret)
        credential.last_rotated_at = datetime.now(UTC)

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


def resolve_auth_headers(credential: Credential) -> dict[str, str]:
    """Build the outbound auth header(s) for a credential."""
    stored = credential.secret_encrypted or ""
    if not stored:
        raise CredentialValidationError("Credential has no stored secret")
    if inspect_secret_value(stored) == "undecryptable":
        raise CredentialValidationError(
            "Credential secret cannot be decrypted with the configured SECRET_KEY"
        )
    secret = decrypt_secret(stored)
    if credential.auth_type == "bearer":
        return {"Authorization": f"Bearer {secret}"}
    if credential.auth_type == "basic":
        raw = f"{credential.username or ''}:{secret}".encode()
        return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}
    if credential.auth_type == "api_key":
        header = credential.header_name or DEFAULT_API_KEY_HEADER
        return {header: secret}
    raise CredentialValidationError(f"Unsupported auth_type: {credential.auth_type!r}")


async def auth_headers_for_name(
    db: AsyncSession, tenant_id: int, name: str
) -> dict[str, str]:
    """Resolve a credential by name within one tenant and return auth headers."""
    credential = await get_credential_by_name(db, tenant_id, name)
    if credential is None:
        raise CredentialValidationError(
            f"Credential '{name}' not found in the run tenant"
        )
    return resolve_auth_headers(credential)
