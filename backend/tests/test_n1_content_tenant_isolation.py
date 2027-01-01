"""N1 phase 3: remaining content tables are tenant-scoped end to end.

Two tenants (Acme and Globex) with real rows for each content domain. Requests
are issued through the real FastAPI routers with auth dependencies overridden
to each tenant's admin, proving:
  * list/get/update/delete routes never expose the other tenant's rows,
  * create routes stamp the caller's tenant_id,
  * cross-tenant detail/mutation routes return 404.
"""
import os
import tempfile

import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 -- register all models
from app.core.database import Base, get_db
from app.api.auth import (
    get_current_user,
    get_current_admin,
    get_current_developer,
    get_current_cmdb_manager,
)
from app.api.cmdb import router as cmdb_router
from app.api.services import router as services_router
from app.api.knowledge_base import router as kb_router
from app.api.marketplace import router as marketplace_router
from app.api.reports import router as reports_router
from app.api.scheduled_reports import router as scheduled_router
from app.api.sql_views import router as sql_views_router
from app.api.field_library import router as field_library_router
from app.api.date_targets import router as date_targets_router
from app.api.data_fields import router as data_fields_router
from app.api.admin import router as admin_router
from app.api.auth import get_current_user, get_current_admin, get_current_developer, get_current_cmdb_manager
from app.models.auth import User
from app.models.tenancy import Tenant
from app.models.schemas import Workflow, WorkflowRun, Schedule
from app.models.reports import ReportDefinition, ScheduledReport, ScheduledReportRun
from app.models.marketplace import MarketplaceItem, SavedNodeTemplate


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

        acme_u = User(username="acme-a", email="a@acme.test", password_hash="x", role="admin",
                      is_active=True, is_verified=True, tenant_id=acme.id)
        globex_u = User(username="globex-a", email="a@globex.test", password_hash="x", role="admin",
                        is_active=True, is_verified=True, tenant_id=globex.id)
        s.add_all([acme_u, globex_u])
        await s.commit()
        await s.refresh(acme_u)
        await s.refresh(globex_u)

        a_wf = Workflow(name="Acme WF", tenant_id=acme.id, created_by=acme_u.id)
        g_wf = Workflow(name="Globex WF", tenant_id=globex.id, created_by=globex_u.id)
        s.add_all([a_wf, g_wf])
        await s.commit()
        await s.refresh(a_wf)
        await s.refresh(g_wf)

        a_run = WorkflowRun(tenant_id=acme.id, workflow_id=a_wf.id, status="pending")
        g_run = WorkflowRun(tenant_id=globex.id, workflow_id=g_wf.id, status="pending")
        s.add_all([a_run, g_run])
        await s.commit()
        await s.refresh(a_run)
        await s.refresh(g_run)

        a_sched = Schedule(tenant_id=acme.id, workflow_id=a_wf.id, cron_expression="0 9 * * *", is_enabled=True)
        g_sched = Schedule(tenant_id=globex.id, workflow_id=g_wf.id, cron_expression="0 9 * * *", is_enabled=True)
        s.add_all([a_sched, g_sched])

        a_rd = ReportDefinition(tenant_id=acme.id, name="Acme Report", view_name="tasks", owner_user_id=acme_u.id)
        g_rd = ReportDefinition(tenant_id=globex.id, name="Globex Report", view_name="tasks", owner_user_id=globex_u.id)
        s.add_all([a_rd, g_rd])
        await s.commit()
        await s.refresh(a_rd)
        await s.refresh(g_rd)

        a_sr = ScheduledReport(tenant_id=acme.id, report_definition_id=a_rd.id, name="Acme SR",
                               cron_expression="0 9 * * *", recipients="a@acme.test", created_by=acme_u.id)
        g_sr = ScheduledReport(tenant_id=globex.id, report_definition_id=g_rd.id, name="Globex SR",
                               cron_expression="0 9 * * *", recipients="a@globex.test", created_by=globex_u.id)
        s.add_all([a_sr, g_sr])
        await s.commit()
        await s.refresh(a_sr)
        await s.refresh(g_sr)

        g_sr_run = ScheduledReportRun(tenant_id=globex.id, scheduled_report_id=g_sr.id, status="success")
        s.add(g_sr_run)

        node_json = '{"step_type": "delay", "definition": {}}'
        a_item = MarketplaceItem(tenant_id=acme.id, item_type="node", name="Acme Node",
                                 author_id=acme_u.id, content=node_json, content_format="json", status="published")
        g_item = MarketplaceItem(tenant_id=globex.id, item_type="node", name="Globex Node",
                                 author_id=globex_u.id, content=node_json, content_format="json", status="published")
        s.add_all([a_item, g_item])

        a_node = SavedNodeTemplate(tenant_id=acme.id, user_id=acme_u.id, step_type="delay",
                                   title="Acme Saved", definition="{}")
        g_node = SavedNodeTemplate(tenant_id=globex.id, user_id=globex_u.id, step_type="delay",
                                   title="Globex Saved", definition="{}")
        s.add_all([a_node, g_node])
        await s.commit()
        for obj in (a_sched, g_sched, a_sr, g_sr, g_sr_run, a_item, g_item, a_node, g_node):
            await s.refresh(obj)

    class Ctx:
        pass

    c = Ctx()
    c.engine = eng
    c.factory = factory
    c.acme, c.globex = acme, globex
    c.acme_user, c.globex_user = acme_u, globex_u
    c.acme_wf, c.globex_wf = a_wf, g_wf
    c.acme_run, c.globex_run = a_run, g_run
    c.acme_sched, c.globex_sched = a_sched, g_sched
    c.acme_rd, c.globex_rd = a_rd, g_rd
    c.acme_sr, c.globex_sr = a_sr, g_sr
    c.globex_sr_run = g_sr_run
    c.acme_item, c.globex_item = a_item, g_item
    c.acme_node, c.globex_node = a_node, g_node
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
    app.include_router(cmdb_router, prefix="/cmdb")
    app.include_router(services_router, prefix="/services")
    app.include_router(kb_router)
    app.include_router(marketplace_router, prefix="/marketplace")
    app.include_router(reports_router)
    app.include_router(scheduled_router)
    app.include_router(sql_views_router, prefix="/sql-views")
    app.include_router(field_library_router)
    app.include_router(date_targets_router, prefix="/date-targets")
    app.include_router(data_fields_router, prefix="/data-fields")
    app.include_router(admin_router, prefix="/admin")
    for dep in (get_db, get_current_user, get_current_admin, get_current_developer, get_current_cmdb_manager):
        app.dependency_overrides[dep] = _get_user if dep is not get_db else _get_db
    return TestClient(app)


def test_cmdb_routes_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    r = acme.post("/cmdb/types", json={"name": "Acme Servers", "key": "acme_servers", "field_schema": []})
    assert r.status_code == 201, r.text
    acme_type_id = r.json()["id"]
    r = globex.post("/cmdb/types", json={"name": "Globex Servers", "key": "globex_servers", "field_schema": []})
    assert r.status_code == 201, r.text
    globex_type_id = r.json()["id"]

    # Created type is scoped to its creator's tenant.
    assert acme.get(f"/cmdb/types/{acme_type_id}").status_code == 200
    assert acme.get(f"/cmdb/types/{globex_type_id}").status_code == 404
    assert acme.put(f"/cmdb/types/{globex_type_id}", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/cmdb/types/{globex_type_id}").status_code == 404
    list_names = [t["name"] for t in acme.get("/cmdb/types").json()["items"]]
    assert list_names == ["Acme Servers"]

    # CIs
    r = globex.post("/cmdb/items", json={"name": "globex-ci", "type_id": globex_type_id, "ci_data": {}})
    assert r.status_code == 201, r.text
    g_ci = r.json()["id"]
    r = acme.post("/cmdb/items", json={"name": "acme-ci", "type_id": acme_type_id, "ci_data": {}})
    assert r.status_code == 201, r.text
    a_ci = r.json()["id"]

    assert acme.get(f"/cmdb/items/{g_ci}").status_code == 404
    assert acme.put(f"/cmdb/items/{g_ci}", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/cmdb/items/{g_ci}").status_code == 404
    assert acme.get(f"/cmdb/items/{g_ci}/history").status_code == 404
    assert acme.get(f"/cmdb/items/{g_ci}/relationships").status_code == 404
    assert acme.get("/cmdb/items").json()["items"][0]["name"] == "acme-ci"

    # Relationship cannot cross tenants.
    r = acme.post("/cmdb/relationships", json={
        "source_ci_id": a_ci, "target_ci_id": g_ci, "relationship_type": "depends_on",
    })
    assert r.status_code == 404, r.text

    # Cross-tenant search/export are scoped too.
    assert [i["name"] for i in acme.get("/cmdb/search", params={"q": "ci"}).json()["items"]] == ["acme-ci"]


def test_services_and_kb_routes_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    assert acme.post("/services/categories", json={"name": "Acme Cat", "key": "acme_cat"}).status_code == 200
    r = globex.post("/services/categories", json={"name": "Globex Cat", "key": "globex_cat"})
    assert r.status_code == 200, r.text
    g_cat = r.json()["id"]
    assert [c["name"] for c in acme.get("/services/categories").json()["items"]] == ["Acme Cat"]
    assert acme.put(f"/services/categories/{g_cat}", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/services/categories/{g_cat}").status_code == 404

    r = acme.post("/services/services", json={"name": "Acme Svc", "key": "acme_svc"})
    assert r.status_code == 200, r.text
    a_svc = r.json()["id"]
    r = globex.post("/services/services", json={"name": "Globex Svc", "key": "globex_svc"})
    assert r.status_code == 200, r.text
    g_svc = r.json()["id"]
    assert [s["name"] for s in acme.get("/services/services").json()["items"]] == ["Acme Svc"]
    assert acme.get(f"/services/services/{g_svc}").status_code == 404
    assert acme.put(f"/services/services/{g_svc}", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/services/services/{g_svc}").status_code == 404
    assert acme.get(f"/services/services/{a_svc}").status_code == 200

    # KB articles + children
    r = acme.post("/kb-articles", params={"title": "Acme KB", "slug": "acme-kb", "content": "a"})
    assert r.status_code == 200, r.text
    a_art = r.json()["id"]
    r = globex.post("/kb-articles", params={"title": "Globex KB", "slug": "globex-kb", "content": "g"})
    assert r.status_code == 200, r.text
    g_art = r.json()["id"]

    assert [a["title"] for a in acme.get("/kb-articles").json()["items"]] == ["Acme KB"]
    assert acme.get(f"/kb-articles/{g_art}").status_code == 404
    assert acme.get("/kb-articles/slug/globex-kb").status_code == 404
    assert acme.put(f"/kb-articles/{g_art}", json={"title": "hijack"}).status_code == 404
    assert acme.delete(f"/kb-articles/{g_art}").status_code == 404
    assert acme.get(f"/kb-articles/{g_art}/revisions").status_code == 404
    assert acme.get(f"/kb-articles/{g_art}/comments").status_code == 404
    assert acme.post(f"/kb-articles/{g_art}/comments", params={"body": "hi"}).status_code == 404
    assert acme.post(f"/kb-articles/{g_art}/rating", params={"helpful": True}).status_code == 404
    assert acme.get(f"/kb-articles/{a_art}").status_code == 200
    # Comment on own article succeeds and carries the article's tenant.
    assert acme.post(f"/kb-articles/{a_art}/comments", params={"body": "own"}).status_code == 200


def test_marketplace_routes_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    items = acme.get("/marketplace/items").json()["items"]
    assert [i["name"] for i in items] == ["Acme Node"]
    assert acme.get(f"/marketplace/items/{ctx.globex_item.id}").status_code == 404
    assert acme.get(f"/marketplace/items/{ctx.globex_item.id}/package").status_code == 404
    assert acme.put(f"/marketplace/items/{ctx.globex_item.id}", params={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/marketplace/items/{ctx.globex_item.id}").status_code == 404
    assert acme.post(f"/marketplace/items/{ctx.globex_item.id}/install").status_code == 404
    assert acme.post(f"/marketplace/items/{ctx.globex_item.id}/preview").status_code == 404

    # Create stamps the caller's tenant; the other tenant cannot see it.
    r = acme.post("/marketplace/items", json={
        "item_type": "node", "name": "Acme Created",
        "content": '{"step_type": "delay", "definition": {"seconds": 1}}', "content_format": "json",
    })
    assert r.status_code == 200, r.text
    created_id = r.json()["id"]
    assert acme.get(f"/marketplace/items/{created_id}").status_code == 200
    assert globex.get(f"/marketplace/items/{created_id}").status_code == 404

    # Saved nodes visible only to their tenant.
    nodes = acme.get("/marketplace/my-nodes").json()["items"]
    assert [n["title"] for n in nodes] == ["Acme Saved"]
    assert acme.delete(f"/marketplace/my-nodes/{ctx.globex_node.id}").status_code == 404


def test_reports_and_scheduled_reports_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    reports = acme.get("/reports/").json()["items"]
    assert [r["name"] for r in reports] == ["Acme Report"]
    assert acme.get(f"/reports/{ctx.globex_rd.id}").status_code == 404
    assert acme.put(f"/reports/{ctx.globex_rd.id}", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/reports/{ctx.globex_rd.id}").status_code == 404
    assert acme.post(f"/reports/{ctx.globex_rd.id}/execute", json={}).status_code == 404

    r = acme.post("/reports/", json={"name": "Acme Created", "view_name": "tasks"})
    assert r.status_code == 201, r.text
    created_id = r.json()["id"]
    assert acme.get(f"/reports/{created_id}").status_code == 200
    assert globex.get(f"/reports/{created_id}").status_code == 404

    # Scheduled report delivery config + history
    scheduled = acme.get("/scheduled").json()["items"]
    assert [s["name"] for s in scheduled] == ["Acme SR"]
    assert acme.post(f"/{ctx.globex_rd.id}/schedule", json={
        "cron_expression": "0 9 * * *", "recipients": "x@y.test",
    }).status_code == 404
    assert acme.put(f"/{ctx.globex_rd.id}/schedule", json={"name": "hijack"}).status_code == 404
    assert acme.delete(f"/{ctx.globex_rd.id}/schedule").status_code == 404
    assert acme.post(f"/{ctx.globex_rd.id}/run-now").status_code == 404
    assert acme.get(f"/{ctx.globex_rd.id}/history").status_code == 404
    # Own history works.
    assert acme.get(f"/{ctx.acme_rd.id}/history").status_code == 200


def test_field_library_and_custom_fields_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    r = acme.post("/field-library/", json={"key": "acme_field", "label": "Acme Field"})
    assert r.status_code == 201, r.text
    a_fd = r.json()["id"]
    r = globex.post("/field-library/", json={"key": "globex_field", "label": "Globex Field"})
    assert r.status_code == 201, r.text
    g_fd = r.json()["id"]

    listed = acme.get("/field-library/").json()
    assert [f["key"] for f in listed["items"]] == ["acme_field"]
    assert acme.get(f"/field-library/{g_fd}").status_code == 404
    assert acme.put(f"/field-library/{g_fd}", json={"label": "hijack"}).status_code == 404
    assert acme.post(f"/field-library/{g_fd}/deprecate").status_code == 404
    assert acme.delete(f"/field-library/{g_fd}").status_code == 404
    assert acme.get(f"/field-library/{a_fd}").status_code == 200

    # Custom field definitions
    r = acme.post("/data-fields/", json={
        "field_key": "acme_cf", "label": "Acme CF", "field_type": "string", "target_table": "tasks",
    })
    assert r.status_code == 200, r.text
    a_cf = r.json()["id"]
    r = globex.post("/data-fields/", json={
        "field_key": "globex_cf", "label": "Globex CF", "field_type": "string", "target_table": "tasks",
    })
    assert r.status_code == 200, r.text
    g_cf = r.json()["id"]

    assert [f["field_key"] for f in acme.get("/data-fields/").json()["items"]] == ["acme_cf"]
    assert acme.get(f"/data-fields/{g_cf}").status_code == 404
    assert acme.put(f"/data-fields/{g_cf}", json={"label": "hijack"}).status_code == 404
    assert acme.delete(f"/data-fields/{g_cf}").status_code == 404
    assert acme.get(f"/data-fields/{a_cf}").status_code == 200


def test_sql_views_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    r = acme.post("/sql-views/", params={"name": "acme_view", "definition_sql": "SELECT 1 AS x"})
    assert r.status_code == 200, r.text
    a_id = r.json()["id"]
    r = globex.post("/sql-views/", params={"name": "globex_view", "definition_sql": "SELECT 1 AS x"})
    assert r.status_code == 200, r.text
    g_id = r.json()["id"]

    assert [v["name"] for v in acme.get("/sql-views/").json()["items"]] == ["acme_view"]
    assert acme.put(f"/sql-views/{g_id}", params={"description": "hijack"}).status_code == 404
    assert acme.delete(f"/sql-views/{g_id}").status_code == 404
    assert acme.put(f"/sql-views/{a_id}", params={"description": "ok"}).status_code == 200


def test_date_targets_and_schedules_are_tenant_isolated(ctx):
    acme = _client(ctx, ctx.acme_user)
    globex = _client(ctx, ctx.globex_user)

    # Date targets
    r = globex.post("/date-targets", json={
        "workflow_run_id": ctx.globex_run.id, "target_key": "go-live",
        "target_datetime": "2027-01-01T00:00:00Z",
    })
    assert r.status_code == 200, r.text
    g_target = r.json()["id"]
    # Cross-tenant run cannot be targeted.
    assert acme.post("/date-targets", json={
        "workflow_run_id": ctx.globex_run.id, "target_key": "x",
        "target_datetime": "2027-01-01T00:00:00Z",
    }).status_code == 404
    assert acme.get("/date-targets").json()["items"] == []
    assert acme.patch(f"/date-targets/{g_target}", json={"status": "met"}).status_code == 404
    assert acme.delete(f"/date-targets/{g_target}").status_code == 404
    r = acme.post("/date-targets", json={
        "workflow_run_id": ctx.acme_run.id, "target_key": "go-live",
        "target_datetime": "2027-01-01T00:00:00Z",
    })
    assert r.status_code == 200, r.text
    assert [t["target_key"] for t in acme.get("/date-targets").json()["items"]] == ["go-live"]

    # Schedules
    schedules = acme.get("/admin/schedules").json()["items"]
    assert [s["id"] for s in schedules] == [ctx.acme_sched.id]
    assert acme.put(f"/admin/schedules/{ctx.globex_sched.id}", json={"is_enabled": False}).status_code == 404
    assert acme.delete(f"/admin/schedules/{ctx.globex_sched.id}").status_code == 404
    assert acme.post(f"/admin/schedules/{ctx.globex_sched.id}/test").status_code == 404
    # Creating a schedule for another tenant's workflow is rejected.
    assert acme.post("/admin/schedules", json={
        "workflow_id": ctx.globex_wf.id, "cron_expression": "0 9 * * *",
    }).status_code == 404


def test_all_remaining_content_models_carry_tenant_id():
    """Every table in migration z6a7b8c9d0e1 has a tenant_id column on the ORM model."""
    from app.models.cmdb import CIType, ConfigurationItem, CIRelationship, CIHistory
    from app.models.services import (
        Category, Service, KnowledgeBaseArticle, KnowledgeBaseArticleRevision,
        KnowledgeBaseArticleComment, KnowledgeBaseArticleRating,
    )
    from app.models.marketplace import MarketplaceItem, SavedNodeTemplate
    from app.models.reports import ReportDefinition, ScheduledReport, ScheduledReportRun
    from app.models.sql_views import SQLView
    from app.models.field_library import FieldDefinition
    from app.models.custom_fields import CustomFieldDefinition
    from app.models.schemas import Schedule
    from app.models.date_targets import DateTarget
    from app.models.email_trigger import EmailProcessingLog

    models = [
        CIType, ConfigurationItem, CIRelationship, CIHistory,
        Category, Service, KnowledgeBaseArticle, KnowledgeBaseArticleRevision,
        KnowledgeBaseArticleComment, KnowledgeBaseArticleRating,
        MarketplaceItem, SavedNodeTemplate,
        ReportDefinition, ScheduledReport, ScheduledReportRun,
        SQLView, FieldDefinition, CustomFieldDefinition,
        Schedule, DateTarget, EmailProcessingLog,
    ]
    for model in models:
        assert "tenant_id" in model.__table__.columns, f"{model.__name__} is missing tenant_id"
