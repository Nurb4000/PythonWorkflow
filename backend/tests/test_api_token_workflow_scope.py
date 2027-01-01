"""Per-workflow scope for API tokens (workflow_ids)."""
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.api.webhooks as webhooks_module
from app.core.database import Base
from app.models.auth import User
from app.models.schemas import Workflow
from app.services.auth_service import (
    api_token_allows_workflow,
    api_token_workflow_ids,
    auth_service,
)


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        monkeypatch.setattr(webhooks_module, "_check_rate_limit", lambda key: None)
        yield session
    await engine.dispose()


class _FakeRun:
    def __init__(self, run_id):
        self.id = run_id


@pytest.fixture
async def fake_scheduler(monkeypatch):
    class _FakeScheduler:
        async def trigger_external_api(self, workflow_id, input_data, api_key=None):
            return _FakeRun(run_id=555)

    fake = _FakeScheduler()
    monkeypatch.setattr(webhooks_module, "scheduler_service", fake)
    return fake


async def _make_user(db, username="scope-user"):
    user = User(
        username=username,
        email=f"{username}@scope.test",
        password_hash="x",
        role="user",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _make_workflow(db, name):
    wf = Workflow(name=name, is_active=True)
    db.add(wf)
    await db.commit()
    await db.refresh(wf)
    return wf


async def _issue_token(db, user, permissions, workflow_ids=None):
    res = await auth_service.create_api_token(
        db, user.id, name="t", permissions=permissions, workflow_ids=workflow_ids
    )
    api_token = res["api_token"]
    api_token.expires_at = None
    await db.commit()
    return res["token"], api_token


async def _call(db, x_api_key, workflow_id):
    return await webhooks_module.external_trigger(
        workflow_id=workflow_id,
        input_data={},
        x_api_key=x_api_key,
        x_forwarded_for="1.2.3.4",
        request=None,
        db=db,
    )


def test_workflow_scope_parsing_and_wildcard():
    class _Tok:
        def __init__(self, workflow_ids):
            self.workflow_ids = workflow_ids

    assert api_token_workflow_ids(_Tok(None)) == set()
    assert api_token_workflow_ids(_Tok("")) == set()
    assert api_token_workflow_ids(_Tok("3, 7,3")) == {3, 7}
    assert api_token_workflow_ids(_Tok("bad,5")) == {5}
    # Empty scope allows any workflow id.
    assert api_token_allows_workflow(_Tok(None), 42)
    assert api_token_allows_workflow(_Tok("3,7"), 7)
    assert not api_token_allows_workflow(_Tok("3,7"), 8)


@pytest.mark.asyncio
async def test_scoped_token_triggers_only_scoped_workflow(db, fake_scheduler):
    user = await _make_user(db)
    wf_allowed = await _make_workflow(db, "scoped-allowed")
    wf_other = await _make_workflow(db, "scoped-other")
    token, api_token = await _issue_token(db, user, ["workflow_trigger"], [wf_allowed.id])

    assert api_token_workflow_ids(api_token) == {wf_allowed.id}
    result = await _call(db, token, wf_allowed.id)
    assert result["success"] is True
    assert result["run_id"] == 555
    assert result["workflow_id"] == wf_allowed.id

    with pytest.raises(HTTPException) as exc:
        await _call(db, token, wf_other.id)
    assert exc.value.status_code == 403
    assert "not allowed to trigger this workflow" in exc.value.detail


@pytest.mark.asyncio
async def test_unscoped_token_triggers_any_workflow(db, fake_scheduler):
    user = await _make_user(db, "unscoped-user")
    wf_a = await _make_workflow(db, "unscoped-a")
    wf_b = await _make_workflow(db, "unscoped-b")
    token, api_token = await _issue_token(db, user, ["workflow_trigger"])

    assert api_token_workflow_ids(api_token) == set()
    assert (await _call(db, token, wf_a.id))["success"] is True
    assert (await _call(db, token, wf_b.id))["success"] is True


@pytest.mark.asyncio
async def test_scoped_token_still_requires_workflow_trigger_permission(db, fake_scheduler):
    user = await _make_user(db, "scope-noperm")
    wf = await _make_workflow(db, "scope-noperm-wf")
    token, _ = await _issue_token(db, user, ["cmdb_read"], [wf.id])

    with pytest.raises(HTTPException) as exc:
        await _call(db, token, wf.id)
    assert exc.value.status_code == 403
    assert "workflow_trigger" in exc.value.detail


@pytest.mark.asyncio
async def test_created_token_scope_is_stored_and_serialized(db):
    from app.api.auth import _serialize_api_token

    user = await _make_user(db, "scope-serialize")
    _, api_token = await _issue_token(db, user, ["workflow_trigger"], [9, 4, 9])
    meta = _serialize_api_token(api_token)
    assert meta["workflow_ids"] == [4, 9]
    assert api_token.workflow_ids == "4,9"
