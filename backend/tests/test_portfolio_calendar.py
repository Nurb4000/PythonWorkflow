"""Tests for the project portfolio rollup, calendar date ranges, and due-soon reminders."""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all models
from app.api.date_targets import list_date_targets
from app.api.portfolio import list_portfolio_projects
from app.models.auth import User
from app.models.date_targets import DateTarget
from app.models.schemas import Notification, Task, Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services.date_target_service import check_due_soon_date_targets


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


async def _seed_tenants(session):
    acme = Tenant(name="Acme", slug="acme-portfolio", is_active=True)
    globex = Tenant(name="Globex", slug="globex-portfolio", is_active=True)
    session.add_all([acme, globex])
    await session.flush()

    acme_admin = User(
        username="acme-portfolio-admin", email="admin@acme-portfolio.test",
        password_hash="x", role="admin", is_active=True, is_verified=True,
        tenant_id=acme.id,
    )
    globex_admin = User(
        username="globex-portfolio-admin", email="admin@globex-portfolio.test",
        password_hash="x", role="admin", is_active=True, is_verified=True,
        tenant_id=globex.id,
    )
    session.add_all([acme_admin, globex_admin])
    await session.flush()
    return acme, globex, acme_admin, globex_admin


class TestPortfolio:
    @pytest.mark.asyncio
    async def test_portfolio_rollup_filters_and_summary(self, session):
        acme, globex, acme_admin, _ = await _seed_tenants(session)
        wf = Workflow(
            tenant_id=acme.id, name="Project Intake and Management",
            created_by=acme_admin.id, owner_user_id=acme_admin.id,
        )
        session.add(wf)
        await session.flush()

        run_one = WorkflowRun(
            tenant_id=acme.id, workflow_id=wf.id, workflow_name=wf.name,
            status="waiting", triggered_by="manual",
            input_data={
                "project_title": "Website Refresh",
                "requester_name": "Alice Example",
                "department": "Operations",
                "sponsor_name": "Pat Sponsor",
                "project_type": "Product / Customer",
                "project_tier": "Tier 3 — Strategic",
                "business_priority": "2-High",
                "estimated_budget": "120000",
                "approved_budget": 100000,
                "budget_spent": 45000,
                "currency": "usd",
                "percent_complete": "50",
                "target_start_date": "2027-02-01T09:00:00Z",
                "target_end_date": "2027-06-30T17:00:00Z",
            },
        )
        run_two = WorkflowRun(
            tenant_id=acme.id, workflow_id=wf.id, workflow_name=wf.name,
            status="completed", triggered_by="manual",
            input_data={
                "project_title": "Office Move",
                "requester_name": "Bob Builder",
                "department": "Facilities",
                "project_tier": "Tier 1 — Small",
                "estimated_budget": 50000,
                "actual_cost": 55000,
                "currency": "EUR",
            },
        )
        non_project = WorkflowRun(
            tenant_id=acme.id, workflow_id=wf.id, workflow_name=wf.name,
            status="completed", triggered_by="manual", input_data={"foo": "bar"},
        )
        globex_run = WorkflowRun(
            tenant_id=globex.id, status="waiting", triggered_by="manual",
            input_data={"project_title": "Globex Secret Project", "estimated_budget": 999999},
        )
        session.add_all([run_one, run_two, non_project, globex_run])
        await session.flush()

        task_open = Task(
            tenant_id=acme.id, workflow_run_id=run_one.id, title="Task: Sponsor Approval",
            status="open", is_active=True,
        )
        task_done = Task(
            tenant_id=acme.id, workflow_run_id=run_one.id, title="Task: Old Task",
            status="completed", is_active=True,
        )
        target = DateTarget(
            tenant_id=acme.id, workflow_run_id=run_one.id,
            target_key="project_target_completion",
            target_datetime=datetime.now(timezone.utc) + timedelta(days=10),
            status="pending",
        )
        session.add_all([task_open, task_done, target])
        await session.commit()

        result = await list_portfolio_projects(
            workflow_id=None, status=None, search=None, page=1, page_size=50,
            db=session, current_user=acme_admin,
        )
        assert result["total"] == 2
        titles = {item["project_title"] for item in result["items"]}
        assert titles == {"Website Refresh", "Office Move"}
        assert "Globex Secret Project" not in titles

        by_title = {item["project_title"]: item for item in result["items"]}
        first = by_title["Website Refresh"]
        assert first["run_id"] == run_one.id
        assert first["workflow_name"] == "Project Intake and Management"
        assert first["status"] == "waiting"
        assert first["requester_name"] == "Alice Example"
        assert first["project_tier"] == "Tier 3 — Strategic"
        assert first["estimated_budget"] == 120000.0
        assert first["approved_budget"] == 100000.0
        assert first["budget_spent"] == 45000.0
        assert first["actual_cost"] is None
        assert first["currency"] == "USD"
        assert first["percent_complete"] == 50.0
        assert first["current_task"] == "Task: Sponsor Approval"
        assert len(first["date_targets"]) == 1
        assert first["date_targets"][0]["target_key"] == "project_target_completion"
        assert first["date_targets"][0]["status"] == "pending"

        summary = result["summary"]
        assert summary["project_count"] == 2
        assert summary["by_status"] == {"waiting": 1, "completed": 1}
        assert summary["by_tier"] == {"Tier 3 — Strategic": 1, "Tier 1 — Small": 1}
        usd = summary["budgets"]["USD"]
        assert usd["estimated_budget"] == 120000.0
        assert usd["approved_budget"] == 100000.0
        assert usd["budget_spent"] == 45000.0
        assert usd["actual_cost"] == 0.0
        assert usd["actual_vs_estimated"] == -120000.0
        eur = summary["budgets"]["EUR"]
        assert eur["estimated_budget"] == 50000.0
        assert eur["actual_cost"] == 55000.0
        assert eur["actual_vs_estimated"] == 5000.0

        # Search and empty-result summary.
        filtered = await list_portfolio_projects(
            workflow_id=None, status=None, search="office", page=1, page_size=50,
            db=session, current_user=acme_admin,
        )
        assert [item["project_title"] for item in filtered["items"]] == ["Office Move"]
        empty = await list_portfolio_projects(
            workflow_id=None, status=None, search="does-not-exist", page=1, page_size=50,
            db=session, current_user=acme_admin,
        )
        assert empty["items"] == []
        assert empty["total"] == 0
        assert empty["summary"]["project_count"] == 0
        assert empty["summary"]["budgets"] == {}

    @pytest.mark.asyncio
    async def test_portfolio_is_tenant_scoped(self, session):
        acme, globex, acme_admin, globex_admin = await _seed_tenants(session)
        acme_run = WorkflowRun(
            tenant_id=acme.id, status="waiting",
            input_data={"project_title": "Acme Project", "estimated_budget": 1000},
        )
        globex_run = WorkflowRun(
            tenant_id=globex.id, status="waiting",
            input_data={"project_title": "Globex Project", "estimated_budget": 2000},
        )
        session.add_all([acme_run, globex_run])
        await session.commit()

        acme_result = await list_portfolio_projects(
            workflow_id=None, status=None, search=None, page=1, page_size=50,
            db=session, current_user=acme_admin,
        )
        assert [i["project_title"] for i in acme_result["items"]] == ["Acme Project"]
        globex_result = await list_portfolio_projects(
            workflow_id=None, status=None, search=None, page=1, page_size=50,
            db=session, current_user=globex_admin,
        )
        assert [i["project_title"] for i in globex_result["items"]] == ["Globex Project"]


class TestDateTargetRange:
    @pytest.mark.asyncio
    async def test_range_filters_and_validation(self, session):
        acme, _, admin, _ = await _seed_tenants(session)
        run = WorkflowRun(tenant_id=acme.id, status="waiting", input_data={})
        session.add(run)
        await session.flush()

        base = datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)
        for key, offset in (("past", -2), ("soon", 1), ("later", 10)):
            session.add(
                DateTarget(
                    tenant_id=acme.id, workflow_run_id=run.id, target_key=key,
                    target_datetime=base + timedelta(days=offset), status="pending",
                )
            )
        await session.commit()

        result = await list_date_targets(
            run_id=None, run_ids=None, status=None, target_key=None,
            from_date=(base - timedelta(hours=1)).isoformat(),
            to_date=(base + timedelta(days=2)).isoformat(),
            page=1, page_size=50, db=session, current_user=admin,
        )
        assert [t["target_key"] for t in result["items"]] == ["soon"]

        with pytest.raises(HTTPException) as exc:
            await list_date_targets(
                run_id=None, run_ids=None, status=None, target_key=None,
                from_date="not-a-date", to_date=None,
                page=1, page_size=50, db=session, current_user=admin,
            )
        assert exc.value.status_code == 400

        with pytest.raises(HTTPException) as exc2:
            await list_date_targets(
                run_id=None, run_ids=None, status=None, target_key=None,
                from_date=base.isoformat(),
                to_date=(base - timedelta(days=1)).isoformat(),
                page=1, page_size=50, db=session, current_user=admin,
            )
        assert exc2.value.status_code == 400


class TestDueSoonNotifications:
    @pytest.mark.asyncio
    async def test_due_soon_notifies_once_and_respects_horizon(self, session):
        acme, _, admin, _ = await _seed_tenants(session)
        wf = Workflow(tenant_id=acme.id, name="Project Intake", created_by=admin.id, owner_user_id=admin.id)
        session.add(wf)
        await session.flush()
        run = WorkflowRun(
            tenant_id=acme.id, workflow_id=wf.id, workflow_name=wf.name,
            status="waiting", triggered_by="manual",
            custom_data={"triggered_by_user_id": admin.id},
            input_data={"project_title": "Due Soon Project"},
        )
        session.add(run)
        await session.flush()

        now = datetime(2027, 4, 1, 12, 0, tzinfo=timezone.utc)
        due_soon = DateTarget(
            tenant_id=acme.id, workflow_run_id=run.id, target_key="project_milestone_uat",
            target_datetime=now + timedelta(hours=2), status="pending", custom_data={},
        )
        too_far = DateTarget(
            tenant_id=acme.id, workflow_run_id=run.id, target_key="project_target_completion",
            target_datetime=now + timedelta(hours=40), status="pending", custom_data={},
        )
        already_met = DateTarget(
            tenant_id=acme.id, workflow_run_id=run.id, target_key="met_target",
            target_datetime=now + timedelta(hours=1), status="met", custom_data={},
        )
        already_notified = DateTarget(
            tenant_id=acme.id, workflow_run_id=run.id, target_key="notified_target",
            target_datetime=now + timedelta(hours=3), status="pending",
            custom_data={"due_soon_notified_at": "2027-04-01T00:00:00+00:00"},
        )
        past_due = DateTarget(
            tenant_id=acme.id, workflow_run_id=run.id, target_key="past_target",
            target_datetime=now - timedelta(hours=1), status="pending", custom_data={},
        )
        session.add_all([due_soon, too_far, already_met, already_notified, past_due])
        await session.commit()

        count = await check_due_soon_date_targets(session, horizon_hours=24, now=now)
        assert count == 1

        notifications = (
            await session.execute(select(Notification).where(Notification.user_id == admin.id))
        ).scalars().all()
        assert len(notifications) == 1
        note = notifications[0]
        assert note.type == "date_target_due_soon"
        assert note.related_entity_type == "date_target"
        assert note.related_entity_id == due_soon.id
        assert "project_milestone_uat" in note.title
        assert note.tenant_id == acme.id

        await session.refresh(due_soon)
        assert due_soon.custom_data.get("due_soon_notified_at")
        await session.refresh(too_far)
        assert not too_far.custom_data.get("due_soon_notified_at")

        # A second run must not create duplicate reminders.
        count_again = await check_due_soon_date_targets(session, horizon_hours=24, now=now)
        assert count_again == 0
        notifications_again = (
            await session.execute(select(Notification).where(Notification.user_id == admin.id))
        ).scalars().all()
        assert len(notifications_again) == 1


@pytest.mark.asyncio
async def test_due_soon_scheduler_job_registered(db_engine):
    from app.services.scheduler import SchedulerService

    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    svc = SchedulerService()
    svc.db_session_factory = factory
    svc.scheduler = svc._build_scheduler("sqlite:///:memory:")
    try:
        await svc.initialize(factory)
        jobs = {j.id: j for j in svc.scheduler.get_jobs()}
        assert "date_target_due_soon_monitor" in jobs
        job = jobs["date_target_due_soon_monitor"]
        assert job.misfire_grace_time > 0
        assert job.coalesce is True
    finally:
        if svc.scheduler.running:
            svc.scheduler.shutdown(wait=False)
