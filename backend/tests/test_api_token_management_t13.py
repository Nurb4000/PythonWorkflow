"""Tests for T1.3 API token management: list and revoke endpoints.

Self-contained (in-memory SQLite) so they run without a live PostgreSQL.
Covers the service methods and the route functions in ``app.api.auth``.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.core.database import Base
from app.models.auth import APIToken, User
from app.services.auth_service import auth_service, pwd_context
from app.api import auth as auth_api


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _make_user(db, uid="a", role="user"):
    email = f"{uid}@it.test"
    db.add(User(username=f"it{uid}", email=email,
                password_hash=pwd_context.hash("strongpassword123"),
                role=role, is_active=True))
    await db.commit()
    return (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()


async def _issue(db, user, name="ci", perms=("cmdb_read",)):
    res = await auth_service.create_api_token(db, user.id, name=name, permissions=list(perms))
    return res["token"], res["api_token"]


@pytest.mark.asyncio
async def test_list_returns_metadata_newest_first_without_secrets(db):
    user = await _make_user(db)
    await _issue(db, user, name="first", perms=("cmdb_read",))
    await _issue(db, user, name="second", perms=("cmdb_read", "cmdb_write"))

    tokens = await auth_service.list_api_tokens(db, user.id)
    assert [t.name for t in tokens] == ["second", "first"]

    res = await auth_api.list_api_tokens(user_id=user.id, admin_user=user, db=db)
    assert len(res["items"]) == 2
    for item in res["items"]:
        assert set(item) == {
            "id", "user_id", "name", "permissions", "workflow_ids", "is_active",
            "is_expired", "expires_at", "last_used_at", "created_at",
        }
        assert "token" not in item and "token_hash" not in item and "token_index" not in item
    assert res["items"][0]["name"] == "second"
    assert res["items"][0]["permissions"] == ["cmdb_read", "cmdb_write"]
    assert res["items"][0]["is_active"] is True
    assert res["items"][0]["is_expired"] is False


@pytest.mark.asyncio
async def test_list_unknown_user_is_404(db):
    admin = await _make_user(db, uid="admin", role="admin")
    with pytest.raises(HTTPException) as exc:
        await auth_api.list_api_tokens(user_id=9999, admin_user=admin, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_revoke_deactivates_token_and_stops_verification(db):
    user = await _make_user(db)
    raw, api_token = await _issue(db, user)
    api_token.expires_at = None
    await db.commit()

    res = await auth_api.revoke_api_token(user_id=user.id, token_id=api_token.id,
                                          admin_user=user, db=db)
    assert res["token"]["is_active"] is False

    refreshed = (await db.execute(select(APIToken).where(APIToken.id == api_token.id))).scalar_one()
    assert refreshed.is_active is False
    assert await auth_service.verify_api_token(db, raw) is None

    # Revoking an already-revoked token is idempotent.
    res2 = await auth_api.revoke_api_token(user_id=user.id, token_id=api_token.id,
                                           admin_user=user, db=db)
    assert res2["token"]["is_active"] is False


@pytest.mark.asyncio
async def test_revoke_cannot_touch_another_users_token(db):
    alice = await _make_user(db, uid="alice")
    bob = await _make_user(db, uid="bob")
    _, bob_token = await _issue(db, bob, name="bob-token")

    with pytest.raises(HTTPException) as exc:
        await auth_api.revoke_api_token(user_id=alice.id, token_id=bob_token.id,
                                        admin_user=alice, db=db)
    assert exc.value.status_code == 404

    still = (await db.execute(select(APIToken).where(APIToken.id == bob_token.id))).scalar_one()
    assert still.is_active is True


@pytest.mark.asyncio
async def test_revoke_unknown_token_is_404(db):
    user = await _make_user(db)
    with pytest.raises(HTTPException) as exc:
        await auth_api.revoke_api_token(user_id=user.id, token_id=12345,
                                        admin_user=user, db=db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_create_requires_name_and_permissions(db):
    user = await _make_user(db)
    with pytest.raises(HTTPException) as exc:
        await auth_api.create_api_token(user_id=user.id, name="   ", permissions=["cmdb_read"],
                                        admin_user=user, db=db)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        await auth_api.create_api_token(user_id=user.id, name="ci", permissions=[],
                                        admin_user=user, db=db)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_create_strips_name_and_lists_new_token(db):
    user = await _make_user(db)
    res = await auth_api.create_api_token(user_id=user.id, name="  ci token  ",
                                          permissions=["cmdb_read"],
                                          admin_user=user, db=db)
    assert res["token"]
    listed = await auth_api.list_api_tokens(user_id=user.id, admin_user=user, db=db)
    assert listed["items"][0]["name"] == "ci token"
