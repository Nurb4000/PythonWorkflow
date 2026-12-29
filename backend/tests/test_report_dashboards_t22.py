"""T2.2: saved report dashboards with KPI cards.

Covers:
  * CRUD + tenant scope + role checks (developer can edit, viewer cannot),
  * card validation (missing name, bad metric, missing/invalid field, unknown
    or cross-tenant report),
  * executing cards (count/sum/avg/min/max/first/last) and per-card error
    isolation for broken reports,
  * route resolution: /reports/dashboards is not shadowed by /reports/{id}.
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
from app.api.auth import get_current_developer, get_current_user
from app.api.report_dashboards import router as dash_router
from app.api.reports import router as reports_router
from app.models.auth import User
from app.models.reports import ReportDefinition
from app.models.tenancy import Tenant


@pytest_asyncio.fixture()
async def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.exec_driver_sql(
            "CREATE TABLE dash_src (id INTEGER PRIMARY KEY, name TEXT, amount INTEGER)"
        )
        await conn.exec_driver_sql(
            "INSERT INTO dash_src (id, name, amount) VALUES "
            "(1, 'alpha', 10), (2, 'beta', 20), (3, 'gamma', 30)"
        )
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        acme = Tenant(name="Acme", slug="acme", is_active=True)
        other = Tenant(name="Other", slug="other", is_active=True)
        s.add_all([acme, other])
        await s.commit()
        await s.refresh(acme)
        await s.refresh(other)
        acme_u = User(username="acme-admin", email="a@acme.test", password_hash="x", role="admin",
                      is_active=True, is_verified=True, tenant_id=acme.id)
        dev_u = User(username="acme-dev", email="d@acme.test", password_hash="x", role="developer",
                     is_active=True, is_verified=True, tenant_id=acme.id)
        viewer_u = User(username="acme-user", email="v@acme.test", password_hash="x", role="user",
                        is_active=True, is_verified=True, tenant_id=acme.id)
        other_u = User(username="other-admin", email="o@other.test", password_hash="x", role="admin",
                       is_active=True, is_verified=True, tenant_id=other.id)
        s.add_all([acme_u, dev_u, viewer_u, other_u])
        await s.commit()
        for u in (acme_u, dev_u, viewer_u, other_u):
            await s.refresh(u)

        acme_report = ReportDefinition(
            tenant_id=acme.id, name="Orders", view_name="dash_src", sort_by="id",
            columns=[{"field": "name", "label": "name"}, {"field": "amount", "label": "amount"}],
        )
        other_report = ReportDefinition(
            tenant_id=other.id, name="Other Orders", view_name="dash_src", sort_by="id",
        )
        broken_report = ReportDefinition(
            tenant_id=acme.id, name="Broken", view_name="missing_view", sort_by="id",
        )
        s.add_all([acme_report, other_report, broken_report])
        await s.commit()
        for r in (acme_report, other_report, broken_report):
            await s.refresh(r)

        app = FastAPI()
        # Same order as app.main: dashboards first, then the generic /reports routes.
        app.include_router(dash_router)
        app.include_router(reports_router)

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        holder = {"user": acme_u}

        async def fake_user():
            return holder["user"]

        async def fake_developer():
            u = holder["user"]
            if u.role not in ("admin", "developer"):
                from fastapi import HTTPException
                raise HTTPException(status_code=403, detail="Developer access required")
            return u

        app.dependency_overrides[get_current_user] = fake_user
        app.dependency_overrides[get_current_developer] = fake_developer

        def client(user):
            holder["user"] = user
            return TestClient(app)

        yield {
            "admin": lambda: client(acme_u),
            "dev": lambda: client(dev_u),
            "viewer": lambda: client(viewer_u),
            "other": lambda: client(other_u),
            "report_id": acme_report.id,
            "other_report_id": other_report.id,
            "broken_report_id": broken_report.id,
        }
    await eng.dispose()
    os.unlink(path)


def _payload(report_id, **overrides):
    body = {
        "name": "Ops Overview",
        "description": "Daily numbers",
        "cards": [
            {"title": "Total orders", "report_id": report_id, "metric": "count", "format": "number"},
            {"title": "Revenue", "report_id": report_id, "metric": "sum", "field": "amount", "format": "number"},
        ],
    }
    body.update(overrides)
    return body


def test_crud_tenant_scope_and_role_checks(env):
    admin = env["admin"]()
    r = admin.post("/reports/dashboards", json=_payload(env["report_id"]))
    assert r.status_code == 201, r.text
    body = r.json()
    dash_id = body["id"]
    assert body["name"] == "Ops Overview"
    assert len(body["cards"]) == 2
    assert body["cards"][0]["metric"] == "count"
    assert body["cards"][0]["id"]

    # List and get (route /reports/dashboards is not shadowed by /reports/{id}).
    listing = admin.get("/reports/dashboards")
    assert listing.status_code == 200, listing.text
    assert [d["id"] for d in listing.json()["items"]] == [dash_id]
    assert admin.get(f"/reports/dashboards/{dash_id}").status_code == 200

    # Another tenant cannot see, change or delete it.
    other = env["other"]()
    assert other.get("/reports/dashboards").json()["total"] == 0
    assert other.get(f"/reports/dashboards/{dash_id}").status_code == 404
    assert other.put(f"/reports/dashboards/{dash_id}", json={"name": "X"}).status_code == 404
    assert other.delete(f"/reports/dashboards/{dash_id}").status_code == 404

    # Developer can edit; plain user cannot write but can read and execute.
    dev = env["dev"]()
    upd = dev.put(
        f"/reports/dashboards/{dash_id}",
        json={"name": "Renamed", "cards": [
            {"report_id": env["report_id"], "metric": "avg", "field": "amount"},
        ]},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["name"] == "Renamed"
    assert upd.json()["cards"][0]["title"] == "Orders"  # falls back to report name
    viewer = env["viewer"]()
    assert viewer.get(f"/reports/dashboards/{dash_id}").status_code == 200
    assert viewer.post("/reports/dashboards", json=_payload(env["report_id"])).status_code == 403
    assert viewer.delete(f"/reports/dashboards/{dash_id}").status_code == 403

    assert env["dev"]().delete(f"/reports/dashboards/{dash_id}").status_code == 200
    assert admin.get(f"/reports/dashboards/{dash_id}").status_code == 404


def test_card_validation_errors(env):
    admin = env["admin"]()
    rid = env["report_id"]

    assert admin.post("/reports/dashboards", json={"cards": []}).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(rid, cards="nope")).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(rid, cards=[
        {"report_id": rid, "metric": "median", "field": "amount"},
    ])).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(rid, cards=[
        {"report_id": rid, "metric": "sum"},
    ])).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(rid, cards=[
        {"report_id": rid, "metric": "sum", "field": "amount; DROP TABLE dash_src"},
    ])).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(rid, cards=[
        {"report_id": rid, "metric": "count", "format": "pdf"},
    ])).status_code == 400
    assert admin.post("/reports/dashboards", json=_payload(999999)).status_code == 400
    # Cross-tenant report is not accepted as a card source.
    assert admin.post("/reports/dashboards", json=_payload(env["other_report_id"])).status_code == 400


def test_execute_aggregates_metrics_and_isolates_errors(env):
    admin = env["admin"]()
    rid = env["report_id"]
    cards = [
        {"title": "Rows", "report_id": rid, "metric": "count"},
        {"title": "Sum", "report_id": rid, "metric": "sum", "field": "amount"},
        {"title": "Avg", "report_id": rid, "metric": "avg", "field": "amount", "format": "decimal"},
        {"title": "Min", "report_id": rid, "metric": "min", "field": "amount"},
        {"title": "Max", "report_id": rid, "metric": "max", "field": "amount"},
        {"title": "First", "report_id": rid, "metric": "first", "field": "name", "format": "text"},
        {"title": "Last", "report_id": rid, "metric": "last", "field": "name", "format": "text"},
        {"title": "Broken", "report_id": env["broken_report_id"], "metric": "count"},
    ]
    created = admin.post("/reports/dashboards", json=_payload(rid, cards=cards))
    assert created.status_code == 201, created.text
    dash_id = created.json()["id"]

    r = admin.post(f"/reports/dashboards/{dash_id}/execute")
    assert r.status_code == 200, r.text
    out = r.json()
    values = {c["title"]: c["value"] for c in out["cards"]}
    assert values["Rows"] == 3
    assert values["Sum"] == 60
    assert values["Avg"] == 20
    assert values["Min"] == 10
    assert values["Max"] == 30
    assert values["First"] == "alpha"
    assert values["Last"] == "gamma"

    broken = next(c for c in out["cards"] if c["title"] == "Broken")
    assert broken["error"]
    assert broken["report_name"] == "Broken"
    assert broken["value"] is None
    # Healthy cards still returned after the failing one.
    assert next(c for c in out["cards"] if c["title"] == "Rows")["error"] is None

    # Other tenant cannot execute this dashboard.
    assert env["other"]().post(f"/reports/dashboards/{dash_id}/execute").status_code == 404
