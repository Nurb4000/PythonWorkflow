"""T1.4: CMDB relationship editing API.

Covers the relationship UI contract:
  * create/list responses include is_active, description and CI type names,
  * PUT /cmdb/relationships/{id} updates type and description,
  * duplicate active relationships return 409, soft-deleted ones can be re-created,
  * cross-tenant updates return 404.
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
from app.api.auth import get_current_cmdb_manager
from app.api.cmdb import router as cmdb_router
from app.models.auth import User
from app.models.cmdb import CIType, ConfigurationItem, CIRelationship
from app.models.tenancy import Tenant
@pytest_asyncio.fixture()
async def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        acme = Tenant(name="Acme", slug="acme", is_active=True)
        other = Tenant(name="Other", slug="other", is_active=True)
        s.add_all([acme, other])
        await s.commit()
        await s.refresh(acme)
        await s.refresh(other)
        acme_u = User(username="acme-mgr", email="m@acme.test", password_hash="x", role="admin",
                      is_active=True, is_verified=True, tenant_id=acme.id)
        other_u = User(username="other-mgr", email="m@other.test", password_hash="x", role="admin",
                       is_active=True, is_verified=True, tenant_id=other.id)
        s.add_all([acme_u, other_u])
        await s.commit()
        await s.refresh(acme_u)
        await s.refresh(other_u)
        t_acme = CIType(tenant_id=acme.id, name="Server", key="server")
        t_other = CIType(tenant_id=other.id, name="Server Other", key="server_other")
        s.add_all([t_acme, t_other])
        await s.commit()
        await s.refresh(t_acme)
        await s.refresh(t_other)
        a1 = ConfigurationItem(tenant_id=acme.id, type_id=t_acme.id, name="web-01")
        a2 = ConfigurationItem(tenant_id=acme.id, type_id=t_acme.id, name="db-01")
        o1 = ConfigurationItem(tenant_id=other.id, type_id=t_other.id, name="other-01")
        s.add_all([a1, a2, o1])
        await s.commit()
        await s.refresh(a1)
        await s.refresh(a2)
        await s.refresh(o1)

        app = FastAPI()
        app.include_router(cmdb_router, prefix="/cmdb")

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        holder = {"user": acme_u}
        app.dependency_overrides[get_current_cmdb_manager] = lambda: holder["user"]

        def client(user):
            holder["user"] = user
            return TestClient(app)

        yield {
            "acme": lambda: client(acme_u),
            "other": lambda: client(other_u),
            "a1": a1.id,
            "a2": a2.id,
            "other_ci": o1.id,
        }
    await eng.dispose()
    os.unlink(path)


def test_create_list_include_description_is_active_and_type_names(env):
    acme = env["acme"]()
    r = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"],
        "relationship_type": "depends_on", "description": "web uses db",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["is_active"] is True
    assert body["description"] == "web uses db"
    assert body["source_name"] == "web-01"
    assert body["target_name"] == "db-01"
    assert body["source_type_name"] == "Server"
    assert body["target_type_name"] == "Server"

    r = acme.get(f"/cmdb/items/{env['a1']}/relationships")
    assert r.status_code == 200
    rels = r.json()["items"]
    assert len(rels) == 1
    assert rels[0]["description"] == "web uses db"
    assert rels[0]["is_active"] is True
    assert rels[0]["target_type_name"] == "Server"


def test_update_relationship_type_and_description(env):
    acme = env["acme"]()
    rel = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"],
        "relationship_type": "depends_on",
    }).json()

    r = acme.put(f"/cmdb/relationships/{rel['id']}", json={
        "relationship_type": "connects_to", "description": "updated note",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["relationship_type"] == "connects_to"
    assert body["description"] == "updated note"
    assert body["source_type_name"] == "Server"
    assert body["is_active"] is True

    # Partial update keeps fields that were not sent.
    r = acme.put(f"/cmdb/relationships/{rel['id']}", json={"description": "only note"})
    assert r.status_code == 200
    assert r.json()["relationship_type"] == "connects_to"
    assert r.json()["description"] == "only note"

    # Blank type is rejected.
    r = acme.put(f"/cmdb/relationships/{rel['id']}", json={"relationship_type": "   "})
    assert r.status_code == 400


def test_duplicate_rules_and_soft_delete_recreate(env):
    acme = env["acme"]()
    rel1 = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"], "relationship_type": "depends_on",
    }).json()
    rel2 = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"], "relationship_type": "monitors",
    }).json()
    assert rel2["id"] != rel1["id"]

    # Duplicate active create.
    r = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"], "relationship_type": "monitors",
    })
    assert r.status_code == 409

    # Duplicate via update.
    r = acme.put(f"/cmdb/relationships/{rel2['id']}", json={"relationship_type": "depends_on"})
    assert r.status_code == 409

    # Soft delete, then re-create the same type succeeds and old row cannot be updated.
    assert acme.delete(f"/cmdb/relationships/{rel1['id']}").status_code == 200
    assert acme.put(f"/cmdb/relationships/{rel1['id']}", json={"description": "x"}).status_code == 404
    r = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"], "relationship_type": "depends_on",
    })
    assert r.status_code == 201, r.text

    # Updating a relationship to the same type it already has is allowed.
    r = acme.put(f"/cmdb/relationships/{rel2['id']}", json={"relationship_type": "monitors"})
    assert r.status_code == 200


def test_update_is_tenant_isolated(env):
    acme = env["acme"]()
    rel = acme.post("/cmdb/relationships", json={
        "source_ci_id": env["a1"], "target_ci_id": env["a2"], "relationship_type": "depends_on",
    }).json()

    other = env["other"]()
    r = other.put(f"/cmdb/relationships/{rel['id']}", json={"description": "hijack"})
    assert r.status_code == 404
    assert acme.put("/cmdb/relationships/999999", json={"description": "x"}).status_code == 404
