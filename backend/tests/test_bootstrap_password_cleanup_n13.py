"""N13: the persisted bootstrap admin password is retired after first change."""
import uuid

import pytest
from sqlalchemy import select

from app.api.auth import _clear_bootstrap_password, change_password
from app.api.system_settings import get_setting, set_setting
from app.models.auth import User
from app.services.auth_service import pwd_context
from app.utils.secret_encryption import decrypt_secret

KEY = "bootstrap_admin_password"


async def _make_user(db, is_bootstrap=False):
    user = User(
        username=f"boot-{uuid.uuid4().hex[:10]}",
        email=f"boot-{uuid.uuid4().hex[:10]}@n13.test",
        password_hash=pwd_context.hash("strongpassword123"),
        role="admin",
        is_active=True,
        is_verified=True,
        custom_data={"bootstrap": True} if is_bootstrap else {},
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


@pytest.mark.asyncio
async def test_change_password_clears_bootstrap_password_setting(db_session):
    admin = await _make_user(db_session, is_bootstrap=True)
    await set_setting(db_session, KEY, "old-bootstrap-secret")
    assert decrypt_secret(await get_setting(db_session, KEY, "")) == "old-bootstrap-secret"

    await change_password(
        {"old_password": "strongpassword123", "new_password": "BrandNewPass999"},
        current_user=admin,
        db=db_session,
    )

    await db_session.refresh(admin)
    assert await get_setting(db_session, KEY, "") == ""
    assert "bootstrap" not in (admin.custom_data or {})


@pytest.mark.asyncio
async def test_non_bootstrap_user_change_does_not_touch_setting(db_session):
    # A second, non-bootstrap user changing their password must not wipe the
    # stored bootstrap password (only the bootstrapped account's change does).
    admin = await _make_user(db_session, is_bootstrap=True)
    other = await _make_user(db_session, is_bootstrap=False)
    await set_setting(db_session, KEY, "old-bootstrap-secret")

    await change_password(
        {"old_password": "strongpassword123", "new_password": "BrandNewPass999"},
        current_user=other,
        db=db_session,
    )

    assert decrypt_secret(await get_setting(db_session, KEY, "")) == "old-bootstrap-secret"
    assert await _clear_bootstrap_password(db_session, admin) is True
    assert await get_setting(db_session, KEY, "") == ""
    # Clearing twice is a harmless no-op.
    assert await _clear_bootstrap_password(db_session, admin) is False
