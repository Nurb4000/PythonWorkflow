"""N1 follow-on: workflow detail/mutation/version/step/export routes must be tenant-gated."""
import os
import tempfile

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.auth import get_current_user, get_current_developer
from app.api.workflows import router as workflows_router
from app.api.workflow_import_export import router as import_export_router
from app.models.auth import User
from app.models.tenancy import Tenant
from app.models.schemas import Workflow, WorkflowStep, WorkflowVersion
from app.schemas.workflow import WorkflowCreate
from app.services.workflow_engine import WorkflowEngine


@pytest_asyncio.fixture()
async def ctx():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        acme = Tenant(name="Acme", slug="acme", is_active=True)
        globex = Tenant(name="Globex", slug="globex", is_active=True)
        s.add_all([acme, globex])
        await s.commit()
        await s.refresh(acme)
        await s.refresh(globex)
        acme_user = User(username="acme-dev", email="a@acme.test", password_hash="x",
                         role="developer", is_active=True, is_verified=True, tenant_id=acme.id)
        globex_user = User(username="globex-dev", email="g@globex.test", password_hash="x",
                           role="developer", is_active=True, is_verified=True, tenant_id=globex.id)
        s.add_all([acme_user, globex_user])
        await s.commit()
        await s.refresh(acme_user)
        await s.refresh(globex_user)

        acme_wf = Workflow(name="Acme WF", tenant_id=acme.id, created_by=acme_user.id)
        globex_wf = Workflow(name="Globex WF", tenant_id=globex.id, created_by=globex_user.id)
        s.add_all([acme_wf, globex_wf])
        await s.commit()
        await s.refresh(acme_wf)
        await s.refresh(globex_wf)

        g_step = WorkflowStep(workflow_id=globex_wf.id, step_type="delay", definition={},
                              position=0, tenant_id=globex.id)
        a_step = WorkflowStep(workflow_id=acme_wf.id, step_type="delay", definition={},
                              position=0, tenant_id=acme.id)
        s.add_all([g_step, a_step])
        await s.commit()
        await s.refresh(g_step)
        await s.refresh(a_step)
        s.add(WorkflowVersion(workflow_id=globex_wf.id, version_number=1, snapshot={}))
        await s.commit()

    class Ctx:
        pass

    c = Ctx()
    c.engine = eng
    c.factory = factory
    c.acme = acme
    c.globex = globex
    c.acme_user = acme_user
    c.globex_user = globex_user
    c.acme_wf = acme_wf
    c.globex_wf = globex_wf
    c.globex_step = g_step
    c.acme_step = a_step
    yield c
    await eng.dispose()
    os.unlink(path)


def _client(ctx, user):
    async def _get_db():
        async with ctx.factory() as s:
            yield s

    async def _get_user():
        return user

    app = FastAPI()
    app.include_router(workflows_router)
    app.include_router(import_export_router, prefix="/workflow-io")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _get_user
    app.dependency_overrides[get_current_developer] = _get_user
    return TestClient(app)


def test_cross_tenant_workflow_routes_are_forbidden(ctx):
    client = _client(ctx, ctx.acme_user)  # Acme developer
    gid = ctx.globex_wf.id
    gstep = ctx.globex_step.id
    cases = [
        ("get", f"/{gid}", None),
        ("put", f"/{gid}", {"name": "hijacked"}),
        ("delete", f"/{gid}", None),
        ("get", f"/{gid}/versions", None),
        ("get", f"/{gid}/versions/1", None),
        ("post", f"/{gid}/versions/1/restore", None),
        ("get", f"/{gid}/associated-forms", None),
        ("put", f"/{gid}/permissions", []),
        ("post", f"/{gid}/steps", {"step_type": "delay", "definition": {}}),
        ("put", f"/{gid}/steps/{gstep}", {"title": "hijacked"}),
        ("delete", f"/{gid}/steps/{gstep}", None),
        ("get", f"/workflow-io/{gid}/export", None),
        ("post", f"/workflow-io/{gid}/duplicate", None),
    ]
    for method, url, body in cases:
        resp = getattr(client, method)(url, json=body) if body is not None else getattr(client, method)(url)
        assert resp.status_code == 403, f"{method.upper()} {url} -> {resp.status_code}: {resp.text}"


def test_own_tenant_workflow_routes_still_work(ctx):
    client = _client(ctx, ctx.acme_user)
    wid = ctx.acme_wf.id
    assert client.get(f"/{wid}").status_code == 200
    assert client.get(f"/{wid}/versions").status_code == 200
    assert client.get(f"/{wid}/associated-forms").status_code == 200
    assert client.put(f"/{wid}", json={"description": "ok"}).status_code == 200
    assert client.post(f"/{wid}/steps", json={"step_type": "delay", "definition": {}}).status_code == 200
    assert client.get(f"/workflow-io/{wid}/export", params={"fmt": "json"}).status_code == 200


@pytest.mark.asyncio
async def test_duplicate_name_check_is_per_tenant(ctx):
    engine = WorkflowEngine()
    async with ctx.factory() as s:
        wf = await engine.create_workflow(
            s, WorkflowCreate(name="Shared Name", steps=[]), created_by=ctx.acme_user.id
        )
        assert wf.tenant_id == ctx.acme.id
    async with ctx.factory() as s:
        # Another tenant may reuse the same workflow name.
        wf2 = await engine.create_workflow(
            s, WorkflowCreate(name="Shared Name", steps=[]), created_by=ctx.globex_user.id
        )
        assert wf2.tenant_id == ctx.globex.id
    async with ctx.factory() as s:
        with pytest.raises(ValueError, match="already exists"):
            await engine.create_workflow(
                s, WorkflowCreate(name="shared name", steps=[]), created_by=ctx.acme_user.id
            )
