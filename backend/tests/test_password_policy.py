"""Regression tests for findings T3.5: configurable password-policy enforcement.

Covers three layers:
- the pure validator (no DB): every rule, combined violations, and input
  sanitisation via ``normalize_policy``;
- persistence: the policy round-trips through ``system_settings`` and degrades
  to defaults on a missing/malformed row;
- enforcement end to end: ``create_user`` / ``update_user`` reject weak passwords,
  the ``change_password`` endpoint returns 400 on a weak new password, and the
  GET/PUT ``/settings/password-policy`` endpoints read and update the policy.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.database import get_db
from app.models.auth import User
from app.models.system_settings import SystemSetting
from app.services.auth_service import auth_service, pwd_context
from app.services.password_policy import (
    DEFAULT_PASSWORD_POLICY,
    POLICY_STORAGE_KEY,
    PasswordPolicyError,
    default_password_policy,
    normalize_policy,
    load_password_policy,
    save_password_policy,
    validate_password,
)
from app.api.auth import change_password
from app.api.system_settings import get_password_policy, update_password_policy


# --- pure validator (no database) -------------------------------------------

def test_default_policy_accepts_strong_password():
    assert validate_password("StrongPass1") is None


@pytest.mark.parametrize("pw", ["short", "a", ""])
def test_rejects_under_minimum_length(pw):
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(pw)
    assert "at least 8 characters" in str(exc.value)


def test_rejects_missing_lowercase():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("STRONGPASS1", {"min_length": 8, "require_lowercase": True})
    assert "lowercase letter" in str(exc.value)


def test_rejects_missing_uppercase_when_required():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("strongpass1", {
            "min_length": 8, "require_lowercase": True, "require_uppercase": True,
            "require_digit": True,
        })
    assert "uppercase letter" in str(exc.value)


def test_rejects_missing_digit_when_required():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("StrongPass", {
            "min_length": 8, "require_lowercase": True, "require_uppercase": True,
            "require_digit": True,
        })
    assert "digit" in str(exc.value)


def test_reports_all_violations_not_just_first():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("abc", {
            "min_length": 8, "require_lowercase": True, "require_uppercase": True,
            "require_digit": True, "require_special": True,
        })
    msg = str(exc.value)
    assert "at least 8 characters" in msg
    assert "uppercase letter" in msg
    assert "digit" in msg


def test_require_special_is_off_by_default():
    # A purely alphanumeric password passes the default policy.
    assert validate_password("StrongPass1") is None


def test_normalize_policy_ignores_unknown_keys_and_coerces_types():
    norm = normalize_policy({
        "min_length": "12",       # string -> int
        "require_digit": "false",  # string -> bool
        "bogus_key": True,         # dropped
        "require_special": 1,      # int -> bool
    })
    assert norm["min_length"] == 12
    assert norm["require_digit"] is False
    assert norm["require_special"] is True
    assert "bogus_key" not in norm


def test_normalize_policy_falls_back_on_bad_input():
    assert normalize_policy(None) == default_password_policy()
    assert normalize_policy("not-json{") == default_password_policy()
    assert normalize_policy([1, 2, 3]) == default_password_policy()


# --- persistence (database) -------------------------------------------------

async def test_load_defaults_when_no_row(db_session):
    assert await load_password_policy(db_session) == default_password_policy()


async def test_save_then_load_round_trips(db_session):
    custom = {"min_length": 12, "require_special": True}
    saved = await save_password_policy(db_session, custom)
    assert saved["min_length"] == 12
    assert saved["require_special"] is True
    # Defaults preserved for keys we did not override.
    assert saved["require_lowercase"] is True
    assert (await db_session.execute(
        select(SystemSetting.value).where(SystemSetting.key == POLICY_STORAGE_KEY)
    )).scalar_one_or_none()  # persisted as a JSON string


async def test_load_degrades_on_malformed_row(db_session):
    db_session.add(SystemSetting(key=POLICY_STORAGE_KEY, value="totally-not-json"))
    await db_session.commit()
    assert await load_password_policy(db_session) == default_password_policy()


# --- enforcement at the service layer ---------------------------------------

async def test_create_user_rejects_weak_password(db_session):
    with pytest.raises(PasswordPolicyError):
        await auth_service.create_user(
            db_session, "weakuser", "weak@example.com", "weak",
        )


async def test_create_user_accepts_strong_password(db_session):
    user = await auth_service.create_user(
        db_session, "gooduser", "good@example.com", "StrongPass1",
    )
    assert user.username == "gooduser"


async def test_update_user_rejects_weak_reset(db_session):
    user = await auth_service.create_user(
        db_session, "resetme", "reset@example.com", "StrongPass1",
    )
    from app.services.password_policy import PasswordPolicyError
    with pytest.raises(PasswordPolicyError):
        await auth_service.update_user(db_session, user.id, password="weak")


# --- enforcement at the endpoint layer --------------------------------------

async def test_change_password_endpoint_rejects_weak_new_password(db_session):
    user = User(username="cp", email="cp@cp.test",
                password_hash=pwd_context.hash("strongpassword123"),
                role="user", is_active=True)
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    with pytest.raises(HTTPException) as exc:
        await change_password(
            {"old_password": "strongpassword123", "new_password": "weak"},
            current_user=user,
            db=db_session,
        )
    assert exc.value.status_code == 400


async def test_change_password_endpoint_accepts_strong_new_password(db_session):
    user = User(username="cp2", email="cp2@cp2.test", role="user", is_active=True)
    user.password_hash = pwd_context.hash("strongpassword123")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    result = await change_password(
        {"old_password": "strongpassword123", "new_password": "BrandNew9Pass"},
        current_user=user,
        db=db_session,
    )
    assert result == {"message": "Password changed successfully"}


# --- GET / PUT /settings/password-policy ------------------------------------

def _admin():
    return SimpleNamespace(id=1, role="admin", username="tester")


def _staffer():
    return SimpleNamespace(id=2, role="staff", username="staffer")


async def test_get_password_policy_returns_defaults(db_session):
    policy = await get_password_policy(current_user=_admin())
    assert policy["policy"] == default_password_policy()


async def test_update_password_policy_persists_and_is_admin_only(db_session):
    # Non-admin is rejected before any DB write.
    with pytest.raises(HTTPException) as exc:
        await update_password_policy(
            {"min_length": 4}, current_user=_staffer(), db=db_session,
        )
    assert exc.value.status_code == 403

    updated = await update_password_policy(
        {"min_length": 16, "require_special": True}, current_user=_admin(), db=db_session,
    )
    assert updated["policy"]["min_length"] == 16
    assert updated["policy"]["require_special"] is True

    # And it is actually loaded back for validation.
    loaded = await load_password_policy(db_session)
    assert loaded["min_length"] == 16
    with pytest.raises(PasswordPolicyError):
        validate_password("Short1A", loaded)
