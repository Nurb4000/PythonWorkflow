"""Regression test: GET /workflows/{id}/runs/ serializes runs instead of HTTP 500."""
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth import get_current_user
from app.api.workflow_runs import router as workflow_runs_router
from app.core.database import get_db
from app.models.auth import User
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant


@pytest.mark.asyncio
async def test_list_runs_returns_serialized_runs(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        tenant = Tenant(name="Runs Tenant", slug="runs-tenant")
        session.add(tenant)
        await session.flush()
        user = User(
            username="runs-admin",
            email="runs-admin@test.local",
            password_hash="x",
            role="admin",
            is_active=True,
            tenant_id=tenant.id,
        )
        workflow = Workflow(name="Runs Workflow", tenant_id=tenant.id, is_active=True)
        session.add_all([user, workflow])
        await session.flush()
        run_one = WorkflowRun(
            tenant_id=tenant.id,
            workflow_id=workflow.id,
            status="completed",
            triggered_by="manual",
            workflow_name="Runs Workflow",
            input_data={"a": 1},
            output_data={"b": 2},
            error_message="",
        )
        run_two = WorkflowRun(
            tenant_id=tenant.id,
            workflow_id=workflow.id,
            status="failed",
            triggered_by="api",
            workflow_name="Runs Workflow",
            input_data={"c": 3},
            output_data={},
            error_message="boom",
        )
        session.add_all([run_one, run_two])
        await session.commit()
        workflow_id = workflow.id
        expected_ids = {run_one.id, run_two.id}

    async def _get_db():
        async with factory() as session:
            yield session

    async def _get_user():
        return User(
            id=user.id,
            username=user.username,
            email=user.email,
            role="admin",
            is_active=True,
            tenant_id=tenant.id,
        )

    app = FastAPI()
    app.include_router(workflow_runs_router, prefix="/workflows/{workflow_id}/runs")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _get_user

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/workflows/{workflow_id}/runs/")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == 2
        assert body["page"] == 1
        assert body["page_size"] == 50
        assert body["pages"] == 1
        assert {run["id"] for run in body["items"]} == expected_ids
        by_id = {run["id"]: run for run in body["items"]}
        assert by_id[run_one.id]["input_data"] == {"a": 1}
        assert by_id[run_one.id]["output_data"] == {"b": 2}
        assert by_id[run_two.id]["status"] == "failed"

        filtered = await client.get(
            f"/workflows/{workflow_id}/runs/", params={"status": "failed"}
        )
        assert filtered.status_code == 200, filtered.text
        filtered_body = filtered.json()
        assert filtered_body["total"] == 1
        assert [run["id"] for run in filtered_body["items"]] == [run_two.id]
