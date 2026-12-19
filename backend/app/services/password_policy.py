"""Configurable password-policy enforcement (findings T3.5).

The platform previously enforced only a hard-coded ``len(password) >= 8`` check on
the change-password route, and nothing at all when an admin creates or resets a
user's password. This module centralises that logic behind a *configurable*
policy so admins can tune strength without code changes.

Design notes:
- The policy is persisted as a JSON document in the ``system_settings`` table
  (key ``password_policy``) and re-loaded on demand. Non-secret, so it is stored
  in cleartest like the other system settings.
- ``validate_password`` is a pure function (no DB) that raises
  :class:`PasswordPolicyError` (a ``ValueError`` subclass) listing *every*
  violation, so callers can surface an actionable message and tests can assert on
  it without a database.
- The default policy is intentionally conservative: 8+ characters plus lower- and
  upper-case and at least one digit. It rejects the trivially weak passwords the
  finding calls out while remaining compatible with realistic existing secrets.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_settings import SystemSetting

# Storage key in the system_settings table.
POLICY_STORAGE_KEY = "password_policy"

# Keys accepted in a policy document, with their defaults and type/range guards.
DEFAULT_PASSWORD_POLICY: Dict[str, Any] = {
    "min_length": 8,
    "max_length": 128,
    "require_lowercase": True,
    "require_uppercase": True,
    "require_digit": True,
    "require_special": False,
}

# Ordered so error messages read naturally (length first, then composition).
_POLICY_KEYS = (
    "min_length",
    "max_length",
    "require_lowercase",
    "require_uppercase",
    "require_digit",
    "require_special",
)


class PasswordPolicyError(ValueError):
    """Raised when a password violates the configured policy.

    Subclasses ``ValueError`` so existing ``except ValueError`` handlers keep
    working, but callers that want a clean 400 (rather than a 500/404) can catch
    this type specifically.
    """


def _to_bool(value: Any) -> bool:
    """Coerce ints/strings/bools to bool, treating 'false'/'0' as False."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def default_password_policy() -> Dict[str, Any]:
    """Return a fresh copy of the built-in default policy."""
    return dict(DEFAULT_PASSWORD_POLICY)


def normalize_policy(raw: Optional[Any]) -> Dict[str, Any]:
    """Coerce arbitrary input into a validated policy document.

    Accepts a dict, a JSON string, or ``None`` (→ defaults). Unknown keys are
    ignored, types are coerced, and booleans/ints are range-checked so a malformed
    stored value can never raise on read — it degrades to the safe default.
    """
    policy = dict(DEFAULT_PASSWORD_POLICY)
    if raw is None:
        return policy
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return policy
    if not isinstance(raw, dict):
        return policy

    for key in _POLICY_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key in ("min_length", "max_length"):
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            value = max(0, value)
        else:
            value = _to_bool(value)
        policy[key] = value
    return policy


def validate_password(password: str, policy: Optional[Dict[str, Any]] = None) -> None:
    """Validate ``password`` against ``policy`` (defaults applied when omitted).

    Raises :class:`PasswordPolicyError` listing every violated rule. Returns
    ``None`` on success.
    """
    if policy is None:
        policy = default_password_policy()
    else:
        policy = normalize_policy(policy)

    if not isinstance(password, str):
        raise PasswordPolicyError("Password must be a string")

    violations: list[str] = []
    length = len(password)
    min_len = policy["min_length"]
    max_len = policy["max_length"]

    if length < min_len:
        violations.append(f"password must be at least {min_len} characters")
    if length > max_len:
        violations.append(f"password must be at most {max_len} characters")
    if policy["require_lowercase"] and not any(c.islower() for c in password):
        violations.append("password must contain a lowercase letter")
    if policy["require_uppercase"] and not any(c.isupper() for c in password):
        violations.append("password must contain an uppercase letter")
    if policy["require_digit"] and not any(c.isdigit() for c in password):
        violations.append("password must contain a digit")
    if policy["require_special"] and not any(not c.isalnum() for c in password):
        violations.append("password must contain a special character")

    if violations:
        raise PasswordPolicyError("; ".join(violations))


async def load_password_policy(db: AsyncSession) -> Dict[str, Any]:
    """Load the persisted policy, falling back to defaults on any problem."""
    try:
        stmt = select(SystemSetting.value).where(SystemSetting.key == POLICY_STORAGE_KEY)
        result = await db.execute(stmt)
        raw = result.scalar_one_or_none()
    except Exception:
        # Never let a settings read break account creation / password changes.
        return default_password_policy()
    return normalize_policy(raw)


async def save_password_policy(db: AsyncSession, policy: Dict[str, Any]) -> Dict[str, Any]:
    """Persist ``policy`` (normalized) and return the stored document."""
    normalized = normalize_policy(policy)
    stmt = select(SystemSetting).where(SystemSetting.key == POLICY_STORAGE_KEY)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is not None:
        row.value = json.dumps(normalized)
    else:
        db.add(SystemSetting(key=POLICY_STORAGE_KEY, value=json.dumps(normalized)))
    await db.commit()
    return normalized
