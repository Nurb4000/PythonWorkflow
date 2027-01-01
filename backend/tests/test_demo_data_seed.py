"""Regression tests for POST /admin/seed-demo-data.

The endpoint used to return HTTP 500 on a migrated database: seeded content
rows (categories, services, CMDB types/items, KB articles) were inserted
without a tenant_id after multi-tenancy phase 3 made that column NOT NULL.
"""
import os
import tempfile

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.admin import router as admin_router
from app.api.auth import get_current_admin
from app.models.auth import Group, User
from app.models.cmdb import CIType, ConfigurationItem
from app.models.forms import Form
from app.models.schemas import Workflow, WorkflowStep
from app.models.services import Category, KnowledgeBaseArticle, Service
from app.models.tenancy import Tenant


@pytest_asyncio.fixture()
async def ctx():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="Acme", slug="acme", is_active=True)
        s.add(tenant)
        await s.commit()
        await s.refresh(tenant)

        admin = User(
            username="acme-admin",
            email="admin@acme.test",
            password_hash="x",
            role="admin",
            is_active=True,
            is_verified=True,
            tenant_id=tenant.id,
        )
        s.add(admin)
        await s.commit()
        await s.refresh(admin)

    class Ctx:
        pass

    c = Ctx()
    c.engine = eng
    c.factory = factory
    c.tenant = tenant
    c.admin = admin
    yield c
    await eng.dispose()
    os.unlink(path)


def _client(ctx):
    async def _get_db():
        async with ctx.factory() as s:
            yield s

    async def _get_admin():
        return ctx.admin

    app = FastAPI()
    app.include_router(admin_router, prefix="/admin")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_admin] = _get_admin
    return TestClient(app)


def test_seed_demo_data_endpoint_sets_tenant_id(ctx):
    client = _client(ctx)

    r = client.post("/admin/seed-demo-data")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert body["details"]["categories"] == 2
    assert body["details"]["services"] == 3
    assert body["details"]["groups"] == 10
    assert body["details"]["ci_types"] == 3
    assert body["details"]["kb_articles_created"] == 2
    assert body["details"]["demo_form_id"]
    assert body["details"]["demo_portal_workflow_id"]

    # Idempotent: a second call creates nothing new and still returns 200.
    r2 = client.post("/admin/seed-demo-data")
    assert r2.status_code == 200, r2.text
    assert r2.json()["details"]["kb_articles_created"] == 0
    assert r2.json()["details"]["demo_portal_workflow_id"] == body["details"]["demo_portal_workflow_id"]

    import asyncio

    async def check():
        async with ctx.factory() as s:
            for model in (Category, Service, KnowledgeBaseArticle, CIType, ConfigurationItem, Form):
                total = (await s.execute(select(func.count()).select_from(model))).scalar_one()
                assert total > 0, f"{model.__name__} has no seeded rows"
                wrong = (
                    await s.execute(
                        select(func.count()).select_from(model).where(model.tenant_id != ctx.tenant.id)
                    )
                ).scalar_one()
                assert wrong == 0, f"{model.__name__} has rows with the wrong tenant_id"
            group_total = (await s.execute(select(func.count()).select_from(Group))).scalar_one()
            assert group_total == 10
            group_wrong = (
                await s.execute(
                    select(func.count()).select_from(Group).where(Group.tenant_id != ctx.tenant.id)
                )
            ).scalar_one()
            assert group_wrong == 0

            # Demo portal workflow is published, visible on the portal, and uses
            # the demo form as its entry form.
            wf = (
                await s.execute(select(Workflow).where(Workflow.name == "Report an Incident"))
            ).scalar_one_or_none()
            assert wf is not None
            assert wf.is_active and wf.is_published
            assert wf.portal_visible and wf.show_in_portal
            assert wf.entry_form_id == body["details"]["demo_form_id"]
            assert wf.portal_icon == "incident"
            assert wf.tenant_id == ctx.tenant.id
            steps = (
                await s.execute(select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id))
            ).scalars().all()
            assert len(steps) == 1
            assert wf.config.get("start_step_ids") == [steps[0].id]

    asyncio.run(check())


@pytest.mark.asyncio
async def test_startup_marketplace_demo_seed_sets_tenant(ctx, monkeypatch):
    """Startup demo seeding must assign the admin's tenant to every item."""
    import app.main as main
    from app.models.marketplace import MarketplaceItem

    monkeypatch.setattr(main, "async_session_factory", ctx.factory)
    monkeypatch.setattr(main, "_demo_seeded", False)
    await main.seed_marketplace_demos()

    async with ctx.factory() as session:
        items = (await session.execute(select(MarketplaceItem))).scalars().all()
    assert items
    assert all(item.tenant_id == ctx.tenant.id for item in items)
