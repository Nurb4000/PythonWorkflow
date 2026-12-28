"""T3.8: GDPR personal-data export and erasure endpoints."""
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.privacy import erase_user_data, export_user_data
from app.models.auth import APIToken, AuditLog, RefreshToken, User
from app.models.schemas import Notification, Task
from app.services.auth_service import pwd_context


async def _make_user(db, role="user", active=True):
    uname = f"t38-{uuid.uuid4().hex[:10]}"
    u = User(
        username=uname,
        email=f"{uname}@t38.test",
        full_name="Test Person",
        password_hash=pwd_context.hash("strongpassword123"),
        role=role,
        is_active=active,
        is_verified=True,
        custom_data={"note": "personal"},
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


@pytest.mark.asyncio
async def test_export_includes_personal_data_without_secrets(db_session):
    admin = await _make_user(db_session, role="admin")
    user = await _make_user(db_session, role="staff")

    db_session.add(APIToken(user_id=user.id, name="ci", token_hash="$2b$fakehash", is_active=True))
    db_session.add(RefreshToken(
        user_id=user.id, token_index=uuid.uuid4().hex, token_hash="$2b$fake",
        is_active=True,
        expires_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        + __import__("datetime").timedelta(days=1),
    ))
    db_session.add(Notification(user_id=user.id, title="Hello", message="World", type="task_assigned", is_read=False))
    task = Task(
        title="My task", status="owned", assigned_to_user_id=user.id,
        task_data={}, result_data={}, custom_data={}, is_active=True,
    )
    db_session.add(task)
    await db_session.commit()

    resp = await export_user_data(user.id, current_user=admin, db=db_session)
    body = json.loads(resp.body)
    assert "application/json" in resp.media_type
    assert "attachment" in resp.headers["content-disposition"]
    assert body["profile"]["username"] == user.username
    assert body["profile"]["email"] == user.email
    assert "password_hash" not in body["profile"]
    assert len(body["notifications"]) == 1
    assert body["notifications"][0]["title"] == "Hello"
    assert len(body["tasks"]) == 1 and body["tasks"][0]["title"] == "My task"
    assert len(body["api_tokens"]) == 1
    assert "token_hash" not in body["api_tokens"][0]
    assert len(body["sessions"]) == 1
    assert "token_hash" not in body["sessions"][0]
    assert body["export_meta"]["subject_user_id"] == user.id
    assert body["export_meta"]["exported_by_user_id"] == admin.id


@pytest.mark.asyncio
async def test_export_allows_self_but_blocks_other_users(db_session):
    alice = await _make_user(db_session)
    bob = await _make_user(db_session)

    resp = await export_user_data(alice.id, current_user=alice, db=db_session)
    assert json.loads(resp.body)["profile"]["id"] == alice.id

    with pytest.raises(HTTPException) as exc:
        await export_user_data(alice.id, current_user=bob, db=db_session)
    assert exc.value.status_code == 403

    admin = await _make_user(db_session, role="admin")
    with pytest.raises(HTTPException) as exc:
        await export_user_data(999999, current_user=admin, db=db_session)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_erase_anonymizes_revokes_and_unassigns(db_session):
    admin = await _make_user(db_session, role="admin")
    user = await _make_user(db_session, role="staff")
    old_username = user.username
    old_email = user.email

    db_session.add(APIToken(user_id=user.id, name="ci", token_hash="$2b$fakehash2", is_active=True))
    db_session.add(RefreshToken(
        user_id=user.id, token_index=uuid.uuid4().hex, token_hash="$2b$fake",
        is_active=True,
        expires_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        + __import__("datetime").timedelta(days=1),
    ))
    task = Task(
        title="Assigned work", status="owned", assigned_to_user_id=user.id,
        delegated_to_user_id=user.id, task_data={}, result_data={}, custom_data={}, is_active=True,
    )
    db_session.add(task)
    await db_session.commit()

    res = await erase_user_data(user.id, current_user=admin, db=db_session)
    assert res["message"] == "User data erased"
    assert res["tasks_unassigned"] == 1

    await db_session.refresh(user)
    assert user.is_active is False
    assert user.username != old_username
    assert user.email != old_email
    assert user.username.startswith("deleted-")
    assert user.full_name == "Deleted User"
    assert user.custom_data.get("erased") is True
    assert user.is_verified is False

    tokens = (await db_session.execute(
        select(APIToken).where(APIToken.user_id == user.id)
    )).scalars().all()
    assert all(t.is_active is False for t in tokens)
    sessions = (await db_session.execute(
        select(RefreshToken).where(RefreshToken.user_id == user.id)
    )).scalars().all()
    assert all(s.is_active is False for s in sessions)

    await db_session.refresh(task)
    assert task.assigned_to_user_id is None
    assert task.delegated_to_user_id is None

    audits = (await db_session.execute(
        select(AuditLog).where(AuditLog.action == "erase_user_data", AuditLog.resource_id == user.id)
    )).scalars().all()
    assert len(audits) == 1
    assert audits[0].user_id == admin.id


@pytest.mark.asyncio
async def test_erase_requires_admin_and_blocks_self(db_session):
    admin = await _make_user(db_session, role="admin")
    other = await _make_user(db_session, role="staff")

    with pytest.raises(HTTPException) as exc:
        await erase_user_data(other.id, current_user=other, db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await erase_user_data(admin.id, current_user=admin, db=db_session)
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        await erase_user_data(999999, current_user=admin, db=db_session)
    assert exc.value.status_code == 404
