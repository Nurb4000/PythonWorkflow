"""Regression: GET /auth/me must await list_member_tenants (it is async)."""
import uuid

import pytest
from sqlalchemy.orm import selectinload
from sqlalchemy import select

from app.api.auth import get_current_user_info
from app.models.auth import User
from app.services.auth_service import pwd_context


@pytest.mark.asyncio
async def test_auth_me_returns_serialisable_tenants(db_session):
    uname = f"me-{uuid.uuid4().hex[:8]}"
    u = User(
        username=uname, email=f"{uname}@me.test", full_name="Me",
        password_hash=pwd_context.hash("strongpassword123"),
        role="admin", is_active=True, is_verified=True,
    )
    db_session.add(u)
    await db_session.commit()
    loaded = (await db_session.execute(
        select(User).options(selectinload(User.groups)).where(User.id == u.id)
    )).scalar_one()

    info = await get_current_user_info(user=loaded, db=db_session)
    assert info["id"] == loaded.id
    assert info["username"] == uname
    assert isinstance(info["tenants"], list)
