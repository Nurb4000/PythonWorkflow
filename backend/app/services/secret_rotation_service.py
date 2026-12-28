"""N13: secret rotation workflow.

Two operations:
  * ``reencrypt_stored_secrets(db)`` — re-encrypt every stored secret setting
    with the current SECRET_KEY. Run after changing SECRET_KEY with the old key
    listed in SECRET_KEY_PREVIOUS.
  * ``rotate_webhook_secret(db)`` — generate a new shared webhook signing secret,
    store it encrypted and apply it to the running process.
  * ``get_secrets_status(db)`` — non-secret view of the backend and per-key
    encryption state for operators and the admin endpoint.
"""
from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_settings import SystemSetting
from app.utils.secret_encryption import (
    EXTERNAL_SECRET_KEYS,
    SECRET_SETTING_KEYS,
    external_secret_backend,
    get_external_secret,
    inspect_secret_value,
    previous_keys_configured,
    reencrypt_secret,
    secret_key_fingerprint,
)


async def _secret_rows(db: AsyncSession) -> list[SystemSetting]:
    stmt = select(SystemSetting).where(SystemSetting.key.in_(SECRET_SETTING_KEYS))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def reencrypt_stored_secrets(db: AsyncSession) -> dict:
    """Re-encrypt stored secret settings with the current SECRET_KEY.

    Returns key names only (never values): ``rotated``, ``already_current``,
    ``failed`` and ``total``. Unreadable Fernet tokens are left untouched so a
    rotation with the wrong SECRET_KEY_PREVIOUS cannot corrupt them.
    """
    rows = await _secret_rows(db)
    rotated: list[str] = []
    already_current: list[str] = []
    failed: list[str] = []
    for row in rows:
        new_value, status = reencrypt_secret(row.value)
        if status == "rotated":
            row.value = new_value
            rotated.append(row.key)
        elif status == "current":
            already_current.append(row.key)
        elif status == "failed":
            failed.append(row.key)
    await db.commit()
    return {
        "rotated": sorted(rotated),
        "already_current": sorted(already_current),
        "failed": sorted(failed),
        "total": len(rows),
    }


async def rotate_webhook_secret(db: AsyncSession) -> str:
    """Generate and persist a new shared webhook signing secret.

    Returns the new plaintext secret (shown once). Stored encrypted at rest via
    ``set_setting`` and applied to the running settings object immediately.
    """
    from app.api.system_settings import set_setting
    from app.core.config import settings

    new_secret = secrets.token_urlsafe(32)
    await set_setting(db, "webhook_secret", new_secret)
    settings.webhook_secret = new_secret
    return new_secret


async def get_secrets_status(db: AsyncSession) -> dict:
    """Return non-secret status for the configured secret backend and keys."""
    rows = {row.key: row.value for row in await _secret_rows(db)}
    backend = external_secret_backend()
    items = []
    for key in sorted(SECRET_SETTING_KEYS):
        stored = rows.get(key, "")
        external = get_external_secret(key) if key in EXTERNAL_SECRET_KEYS else None
        if external is not None:
            source = "external"
        elif stored:
            source = "database"
        else:
            source = "unset"
        items.append({
            "key": key,
            "source": source,
            "encryption": inspect_secret_value(stored) if stored else "empty",
        })
    return {
        "secret_backend": backend,
        "secret_key_fingerprint": secret_key_fingerprint(),
        "previous_keys_configured": previous_keys_configured(),
        "secrets": items,
    }
