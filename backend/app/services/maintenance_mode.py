"""Maintenance / read-only mode (findings T5.1).

A runtime switch that lets an operator take the platform read-only -- e.g. before a
schema migration or host maintenance -- without a full stop/start. When enabled the
``MaintenanceMiddleware`` answers every *write* (POST/PUT/DELETE/PATCH) with 503 while
reads keep flowing.

Design notes:
- The effective state lives in a module-level flag so the middleware can check it with
  no per-request DB hit. It is seeded from the ``system_settings`` table at startup
  (:func:`load_maintenance_mode`) and updated in place by the admin endpoint
  (:func:`set_maintenance_mode`), mirroring how SMTP/LDAP overrides are applied.
- The persisted value is a plain "true"/"false" string (non-secret), stored like the
  other system settings.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_settings import SystemSetting

logger = logging.getLogger(__name__)

# system_settings key holding the maintenance-mode flag.
MAINTENANCE_KEY = "maintenance_mode"


def _parse(value: Optional[str]) -> bool:
    """Interpret a persisted string as a boolean; empty/unknown means disabled."""
    return (value or "").strip().lower() in ("true", "1", "yes", "on")


# In-memory effective state. Defaults to disabled so a fresh install is unaffected
# until an operator (or the startup loader) explicitly enables it.
_enabled = False


def is_maintenance_mode() -> bool:
    """Return True when the platform is currently in read-only mode."""
    return _enabled


def set_maintenance_mode(value: bool) -> None:
    """Update the effective in-memory flag (called after persisting to the DB)."""
    global _enabled
    _enabled = bool(value)
    logger.info("Maintenance mode %s", "enabled" if _enabled else "disabled")


async def load_maintenance_mode(db: AsyncSession) -> bool:
    """Seed the in-memory flag from the persisted setting at startup.

    Falls back to disabled on any error so a settings read can never block startup.
    Returns the effective value.
    """
    try:
        stmt = select(SystemSetting.value).where(SystemSetting.key == MAINTENANCE_KEY)
        result = await db.execute(stmt)
        raw = result.scalar_one_or_none()
    except Exception as e:  # never block startup on config loading
        logger.error("Could not load maintenance_mode override: %s", e)
        set_maintenance_mode(False)
        return False

    value = _parse(raw)
    set_maintenance_mode(value)
    return value


async def get_persisted_maintenance_mode(db: AsyncSession) -> bool:
    """Read the persisted flag without touching the in-memory state."""
    try:
        stmt = select(SystemSetting.value).where(SystemSetting.key == MAINTENANCE_KEY)
        result = await db.execute(stmt)
        raw = result.scalar_one_or_none()
    except Exception as e:
        logger.error("Could not read maintenance_mode override: %s", e)
        return False
    return _parse(raw)


async def set_persisted_maintenance_mode(db: AsyncSession, value: bool) -> bool:
    """Persist the flag (as "true"/"false") and return the stored value."""
    text_value = "true" if value else "false"
    stmt = select(SystemSetting).where(SystemSetting.key == MAINTENANCE_KEY)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is not None:
        row.value = text_value
    else:
        db.add(SystemSetting(key=MAINTENANCE_KEY, value=text_value))
    await db.commit()
    set_maintenance_mode(value)
    return value
