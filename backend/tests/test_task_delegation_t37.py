"""T3.7: task delegation, reassignment, comments, attachments, auto-escalation."""
import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.tasks import (
    add_task_comment,
    delegate_task,
    download_task_attachment,
    list_assignable_users,
    list_task_comments,
    reassign_task,
    upload_task_attachment,
)
from app.models.auth import Group, User
from app.models.schemas import Notification, Task, TaskComment
from app.services.auth_service import pwd_context
from app.services.scheduler import SchedulerService


async def _make_user(db, role="staff", username=None):
    username = username or f"t37-{uuid.uuid4().hex[:10]}"
    user = User(
        username=username,
        email=f"{username}@t37.test",
        password_hash=pwd_context.hash("strongpassword123"),
        role=role,
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    stmt = select(User).options(selectinload(User.groups)).where(User.id == user.id)
    return (await db.execute(stmt)).scalar_one()


async def _make_task(db, owner, **extra):
    task = Task(
        title="Delegation task",
        description="",
        status="owned",
        assigned_to_user_id=owner.id if owner else None,
        task_data={},
        result_data={},
        custom_data={},
        is_active=True,
    )
    for k, v in extra.items():
        setattr(task, k, v)
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


@pytest.mark.asyncio
async def test_delegate_reassigns_adds_note_and_notifies(db_session):
    owner = await _make_user(db_session)
    target = await _make_user(db_session)
    task = await _make_task(db_session, owner)

    res = await delegate_task(
        task.id, {"to_user_id": target.id, "note": "Please cover for me"},
        current_user=owner, db=db_session,
    )
    assert res["assigned_to_user_id"] == target.id
    await db_session.refresh(task)
    assert task.assigned_to_user_id == target.id
    assert task.delegated_to_user_id == target.id
    assert task.custom_data["delegation_history"][0]["from_user_id"] == owner.id

    comments = (await db_session.execute(
        select(TaskComment).where(TaskComment.task_id == task.id)
    )).scalars().all()
    assert len(comments) == 1
    assert comments[0].body == "Please cover for me"

    notes = (await db_session.execute(
        select(Notification).where(Notification.user_id == target.id)
    )).scalars().all()
    assert any(n.type == "task_assigned" for n in notes)


@pytest.mark.asyncio
async def test_delegate_requires_assignee_or_admin_and_rejects_self(db_session):
    owner = await _make_user(db_session)
    outsider = await _make_user(db_session)
    target = await _make_user(db_session)
    task = await _make_task(db_session, owner)

    with pytest.raises(HTTPException) as exc:
        await delegate_task(task.id, {"to_user_id": target.id}, current_user=outsider, db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await delegate_task(task.id, {"to_user_id": owner.id}, current_user=owner, db=db_session)
    assert exc.value.status_code == 400

    task.status = "completed"
    await db_session.commit()
    with pytest.raises(HTTPException) as exc:
        await delegate_task(task.id, {"to_user_id": target.id}, current_user=owner, db=db_session)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_reassign_user_and_group(db_session):
    admin = await _make_user(db_session, role="admin")
    owner = await _make_user(db_session)
    target = await _make_user(db_session)
    group = Group(name=f"g-{uuid.uuid4().hex[:8]}", description="", is_active=True)
    db_session.add(group)
    await db_session.commit()
    task = await _make_task(db_session, owner)

    res = await reassign_task(
        task.id, {"user_id": target.id, "group_id": group.id, "note": "Moved"},
        current_user=admin, db=db_session,
    )
    assert res["assigned_to_user_id"] == target.id
    assert res["assigned_group_id"] == group.id

    outsider = await _make_user(db_session)
    with pytest.raises(HTTPException) as exc:
        await reassign_task(task.id, {"user_id": outsider.id}, current_user=outsider, db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await reassign_task(task.id, {}, current_user=admin, db=db_session)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_comments_add_list_and_access_control(db_session):
    owner = await _make_user(db_session)
    outsider = await _make_user(db_session)
    task = await _make_task(db_session, owner)

    comment = await add_task_comment(task.id, {"body": "Working on it"}, current_user=owner, db=db_session)
    assert comment["body"] == "Working on it"
    assert comment["author"]["id"] == owner.id

    listed = await list_task_comments(task.id, current_user=owner, db=db_session)
    assert len(listed["comments"]) == 1

    with pytest.raises(HTTPException) as exc:
        await add_task_comment(task.id, {"body": "x"}, current_user=outsider, db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await add_task_comment(task.id, {"body": "  "}, current_user=owner, db=db_session)
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        await list_task_comments(task.id, current_user=outsider, db=db_session)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_attachment_upload_list_download(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr("app.core.config.settings.data_dir", str(tmp_path))
    owner = await _make_user(db_session)
    outsider = await _make_user(db_session)
    task = await _make_task(db_session, owner)

    upload = UploadFile(filename="notes.txt", file=io.BytesIO(b"hello attachment"))
    att = await upload_task_attachment(task.id, file=upload, current_user=owner, db=db_session)
    assert att["filename"] == "notes.txt"
    assert att["size_bytes"] == len(b"hello attachment")

    from app.api.tasks import list_task_attachments
    listed = await list_task_attachments(task.id, current_user=owner, db=db_session)
    assert len(listed["attachments"]) == 1

    resp = await download_task_attachment(task.id, att["id"], current_user=owner, db=db_session)
    assert resp.path and resp.filename == "notes.txt"

    with pytest.raises(HTTPException) as exc:
        await upload_task_attachment(
            task.id, file=UploadFile(filename="x.txt", file=io.BytesIO(b"x")),
            current_user=outsider, db=db_session,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_assignable_users_lists_active_users(db_session):
    u = await _make_user(db_session)
    res = await list_assignable_users(current_user=u, db=db_session)
    ids = [x["id"] for x in res["users"]]
    assert u.id in ids


@pytest.mark.asyncio
async def test_escalation_breaches_ola_once_and_reassigns(db_session):
    admin = await _make_user(db_session, role="admin")
    owner = await _make_user(db_session)
    escalator = await _make_user(db_session)
    task = await _make_task(
        db_session, owner,
        status="open",
        ola_pickup_target_hours=1,
        ola_closure_target_hours=4,
        custom_data={"escalation_user_id": escalator.id},
    )
    old = datetime.now(timezone.utc) - timedelta(hours=10)
    task.created_at = old
    await db_session.commit()

    scheduler = SchedulerService()
    escalated = await scheduler._check_task_escalations(db_session, datetime.now(timezone.utc))
    assert escalated == 1

    await db_session.refresh(task)
    assert task.escalation_level == 1
    assert task.escalated_at is not None
    assert task.ola_pickup_met is False
    assert task.ola_closure_met is False
    assert task.assigned_to_user_id == escalator.id
    assert task.custom_data["escalations"][0]["reasons"]

    notes = (await db_session.execute(
        select(Notification).where(Notification.related_entity_id == task.id)
    )).scalars().all()
    assert any(n.user_id == escalator.id and n.type == "task_escalated" for n in notes)
    assert any(n.user_id == admin.id for n in notes)

    # Second pass does not escalate or notify again.
    again = await scheduler._check_task_escalations(db_session, datetime.now(timezone.utc))
    assert again == 0


@pytest.mark.asyncio
async def test_no_escalation_within_target_or_when_completed(db_session):
    owner = await _make_user(db_session)
    task = await _make_task(
        db_session, owner, status="open",
        ola_closure_target_hours=4,
    )
    task.created_at = datetime.now(timezone.utc) - timedelta(hours=1)
    done = await _make_task(
        db_session, owner, status="completed",
        ola_closure_target_hours=1,
    )
    done.created_at = datetime.now(timezone.utc) - timedelta(hours=10)
    await db_session.commit()

    scheduler = SchedulerService()
    assert await scheduler._check_task_escalations(db_session, datetime.now(timezone.utc)) == 0
