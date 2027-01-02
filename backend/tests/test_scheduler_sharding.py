"""Scheduler sharding: split scheduled jobs across N scheduler processes.

A shard owns tenants where ``tenant_id % SCHEDULER_SHARD_COUNT ==
SCHEDULER_SHARD_INDEX``. Each shard uses its own APScheduler job-store table
and its own leader lock. Global monitors run on shard 0 only.
"""
from types import SimpleNamespace

import pytest
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import scheduled_reports
from app.core.config import scheduler_shard, settings, tenant_in_scheduler_shard
from app.models.reports import ReportDefinition, ScheduledReport
from app.models.schemas import Schedule, Workflow
from app.models.tenancy import Tenant
from app.services.scheduler import SchedulerService
from app.services.scheduler_leader import SchedulerLeader, leader_lock_key_for_shard


def _cfg(index, count):
    return SimpleNamespace(scheduler_shard_index=index, scheduler_shard_count=count)


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
def test_default_shard_includes_every_tenant():
    cfg = _cfg(0, 1)
    assert scheduler_shard(cfg) == (0, 1)
    for tenant_id in (None, 0, 1, 2, 99):
        assert tenant_in_scheduler_shard(tenant_id, cfg) is True


def test_tenant_shard_uses_modulo_of_tenant_id():
    cfg = _cfg(1, 3)
    assert scheduler_shard(cfg) == (1, 3)
    assert tenant_in_scheduler_shard(1, cfg) is True
    assert tenant_in_scheduler_shard(4, cfg) is True
    assert tenant_in_scheduler_shard(2, cfg) is False
    assert tenant_in_scheduler_shard(3, cfg) is False
    # No-tenant rows belong to shard 0.
    assert tenant_in_scheduler_shard(None, cfg) is False


def test_invalid_shard_settings_are_rejected():
    with pytest.raises(Exception):
        settings.__class__(scheduler_shard_count=0)
    with pytest.raises(Exception):
        settings.__class__(scheduler_shard_index=2, scheduler_shard_count=2)


def test_each_shard_uses_its_own_job_store_table(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_shard_count", 3)
    monkeypatch.setattr(settings, "scheduler_shard_index", 2)
    svc = SchedulerService()
    store = list(svc.scheduler._jobstores.values())[0]
    assert isinstance(store, SQLAlchemyJobStore)
    assert store.jobs_t.name == "apscheduler_jobs_shard_2"


def test_default_job_store_table_unchanged(monkeypatch):
    monkeypatch.setattr(settings, "scheduler_shard_count", 1)
    monkeypatch.setattr(settings, "scheduler_shard_index", 0)
    svc = SchedulerService()
    store = list(svc.scheduler._jobstores.values())[0]
    assert store.jobs_t.name == "apscheduler_jobs"


def test_leader_lock_key_differs_per_shard(monkeypatch):
    assert leader_lock_key_for_shard(0) != leader_lock_key_for_shard(1)
    monkeypatch.setattr(settings, "scheduler_shard_count", 2)
    monkeypatch.setattr(settings, "scheduler_shard_index", 1)
    leader = SchedulerLeader()
    assert leader._lock_key == leader_lock_key_for_shard(1)


# --------------------------------------------------------------------------- #
# Scheduler initialization filters jobs by shard
# --------------------------------------------------------------------------- #
async def _seed_schedules(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        db.add_all([
            Tenant(id=1, name="Tenant 1", slug="tenant-1", is_active=True),
            Tenant(id=2, name="Tenant 2", slug="tenant-2", is_active=True),
        ])
        await db.flush()
        db.add_all([
            Workflow(id=1, tenant_id=1, name="WF 1"),
            Workflow(id=2, tenant_id=2, name="WF 2"),
        ])
        await db.flush()
        db.add_all([
            Schedule(id=1, tenant_id=1, workflow_id=1, cron_expression="0 1 * * *", is_enabled=True),
            Schedule(id=2, tenant_id=2, workflow_id=2, cron_expression="0 2 * * *", is_enabled=True),
        ])
        await db.commit()
    return factory


@pytest.mark.asyncio
async def test_initialize_registers_only_this_shards_schedules(db_engine, monkeypatch):
    factory = await _seed_schedules(db_engine)
    monkeypatch.setattr(settings, "scheduler_shard_count", 2)
    monkeypatch.setattr(settings, "scheduler_shard_index", 1)
    svc = SchedulerService()
    svc.scheduler = svc._build_scheduler("sqlite:///:memory:")
    try:
        await svc.initialize(factory)
        ids = {j.id for j in svc.scheduler.get_jobs()}
        # tenant 1 -> 1 % 2 == shard 1; tenant 2 belongs to shard 0.
        assert "schedule_1" in ids
        assert "schedule_2" not in ids
        assert "scheduler_db_sync" in ids
        # Global monitors run on shard 0 only.
        assert "sla_breach_monitor" not in ids
        assert "run_history_retention" not in ids
    finally:
        if svc.scheduler.running:
            svc.scheduler.shutdown(wait=False)


@pytest.mark.asyncio
async def test_shard_zero_owns_tenants_and_global_monitors(db_engine, monkeypatch):
    factory = await _seed_schedules(db_engine)
    monkeypatch.setattr(settings, "scheduler_shard_count", 2)
    monkeypatch.setattr(settings, "scheduler_shard_index", 0)
    svc = SchedulerService()
    svc.scheduler = svc._build_scheduler("sqlite:///:memory:")
    try:
        await svc.initialize(factory)
        ids = {j.id for j in svc.scheduler.get_jobs()}
        assert "schedule_2" in ids
        assert "schedule_1" not in ids
        assert {"sla_breach_monitor", "date_target_breach_monitor",
                "date_target_due_soon_monitor", "run_history_retention"} <= ids
    finally:
        if svc.scheduler.running:
            svc.scheduler.shutdown(wait=False)


class _FakeScheduler:
    def __init__(self):
        self.jobs = {}

    def get_jobs(self):
        return [SimpleNamespace(id=job_id) for job_id in self.jobs]

    def get_job(self, job_id):
        return SimpleNamespace(id=job_id) if job_id in self.jobs else None

    def remove_job(self, job_id):
        self.jobs.pop(job_id, None)

    def add_job(self, func, trigger, id, **kwargs):
        self.jobs[id] = kwargs


@pytest.mark.asyncio
async def test_scheduled_reports_register_only_this_shards_reports(db_engine, monkeypatch):
    factory = await _seed_schedules(db_engine)
    async with factory() as db:
        db.add_all([
            ReportDefinition(id=1, tenant_id=1, name="R1", view_name="v1"),
            ReportDefinition(id=2, tenant_id=2, name="R2", view_name="v2"),
        ])
        await db.flush()
        db.add_all([
            ScheduledReport(id=1, tenant_id=1, report_definition_id=1,
                            cron_expression="0 1 * * *", enabled=True),
            ScheduledReport(id=2, tenant_id=2, report_definition_id=2,
                            cron_expression="0 2 * * *", enabled=True),
        ])
        await db.commit()

    fake = _FakeScheduler()
    monkeypatch.setattr(scheduled_reports.scheduler_service, "scheduler", fake)
    monkeypatch.setattr(settings, "scheduler_shard_count", 2)
    monkeypatch.setattr(settings, "scheduler_shard_index", 1)
    async with factory() as db:
        await scheduled_reports.register_all_schedules(db)
    assert "scheduled_report_1" in fake.jobs
    assert "scheduled_report_2" not in fake.jobs

    # Switching shard removes the job from the old shard and adds the new one.
    monkeypatch.setattr(settings, "scheduler_shard_index", 0)
    async with factory() as db:
        await scheduled_reports.register_all_schedules(db)
    assert "scheduled_report_1" not in fake.jobs
    assert "scheduled_report_2" in fake.jobs
