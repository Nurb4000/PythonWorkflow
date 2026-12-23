"""Tests for T3.2: scheduled pruning of old workflow run history.

Covers ``run_retention_service.prune_run_history`` -- the core of the feature:

* old ``workflow_runs`` are removed together with every strict-FK dependent
  (``step_instances``, ``tasks``, ``email_processing_log``, ``form_submissions``)
  in FK-safe order, inside one atomic transaction;
* ``webhook_logs`` (ondelete SET NULL) is left untouched;
* retention is keyed on ``coalesce(completed_at, created_at)`` so a stuck
  "running" run created long ago is still pruned;
* standalone tasks (no owning run) are pruned on their own last-activity time;
* the window is configurable and pruning is idempotent.

No scheduler or network is involved; ``prune_run_history`` is called directly.
Persistence uses the fresh-schema PostgreSQL ``db_engine`` fixture, and the
service's own session factory is patched onto that engine (as in test_webhook_logs).
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 -- register every model on Base.metadata
from app.models.email_trigger import EmailProcessingLog
from app.models.forms import Form, FormSubmission
from app.models.schemas import StepInstance, Task, WorkflowRun
from app.services import run_retention_service as retention


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def session(db_engine):
    """Committed-seed session on the test DB (data must be visible to the service)."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest.fixture
def patch_factory(monkeypatch, db_engine):
    """Point the retention service's own sessions at the test database."""
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(retention, "async_session_factory", factory)
    return factory


def _days_ago(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


async def _make_tenant(session):
    from app.models.tenancy import Tenant

    # Idempotent: several fixtures seed the same default tenant (id=1). Re-create
    # only if it is not already present so a second caller does not hit pkey dup.
    existing = await session.execute(select(Tenant).where(Tenant.id == 1))
    tenant = existing.scalar_one_or_none()
    if tenant is None:
        tenant = Tenant(id=1, name="Default", slug="default", is_active=True)
        session.add(tenant)
        await session.flush()
    return tenant


async def _make_run(session, *, age_days, completed=True, status="completed"):
    run = WorkflowRun(
        tenant_id=1,
        workflow_id=None,
        workflow_name=f"wf-{age_days}",
        status=status,
        input_data={},
        output_data={},
        created_at=_days_ago(age_days),
        started_at=_days_ago(age_days),
        completed_at=_days_ago(age_days) if completed else None,
    )
    session.add(run)
    await session.flush()
    return run


async def _make_step(session, run, *, age_days, completed=True):
    step = StepInstance(
        tenant_id=1,
        workflow_run_id=run.id,
        step_title=f"step-{age_days}",
        step_type="code",
        status="completed",
        started_at=_days_ago(age_days),
        completed_at=_days_ago(age_days) if completed else None,
    )
    session.add(step)
    await session.flush()
    return step


async def _make_task(session, *, run_id=None, age_days, closed=True):
    task = Task(
        tenant_id=1,
        workflow_run_id=run_id,
        title=f"task-{age_days}",
        status="closed" if closed else "open",
        created_at=_days_ago(age_days),
        updated_at=_days_ago(age_days),
        completed_at=_days_ago(age_days) if closed else None,
        closed_at=_days_ago(age_days) if closed else None,
    )
    session.add(task)
    await session.flush()
    return task


async def _make_email_log(session, *, run_id, age_days):
    log = EmailProcessingLog(
        email_uid=f"uid-{age_days}-{uuid.uuid4()}",
        workflow_id=None,
        run_id=run_id,
        status="processed",
        processed_at=_days_ago(age_days),
    )
    session.add(log)
    await session.flush()
    return log


async def _make_submission(session, *, form, run_id, age_days):
    sub = FormSubmission(
        tenant_id=1,
        form_id=form.id,
        submitted_by=None,
        data={"a": 1},
        status="submitted",
        workflow_run_id=run_id,
        created_at=_days_ago(age_days),
    )
    session.add(sub)
    await session.flush()
    return sub


# --------------------------------------------------------------------------- #
# Fixtures / tests
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def form(session):
    # Tenant must exist before the Form's NOT NULL tenant_id FK is inserted.
    await _make_tenant(session)
    f = Form(id=1, tenant_id=1, name="Survey", schema_json={"type": "object"})
    session.add(f)
    await session.flush()
    return f


@pytest_asyncio.fixture
async def seeded_run_tree(session, form, patch_factory):
    """One fully-populated OLD run + a recent run + standalone tasks. Returns ids."""
    await _make_tenant(session)
    old = await _make_run(session, age_days=100, completed=True)
    await _make_step(session, old, age_days=100)
    await _make_step(session, old, age_days=99)
    await _make_task(session, run_id=old.id, age_days=100, closed=True)
    await _make_email_log(session, run_id=old.id, age_days=100)
    await _make_submission(session, form=form, run_id=old.id, age_days=100)

    recent = await _make_run(session, age_days=2, completed=True)
    await _make_step(session, recent, age_days=2)
    await _make_task(session, run_id=recent.id, age_days=2, closed=True)

    old_inbound_only = await _make_run(session, age_days=100, completed=True)
    # webhook_logs references runs too but has ondelete SET NULL -- must survive.
    from app.models.webhook_log import WebhookLog

    wl = WebhookLog(
        id=999900001,
        direction="outgoing",
        event_type="webhook",
        status="failed",
        success=False,
        run_id=old_inbound_only.id,
        endpoint="https://example.com/hook",
    )
    session.add(wl)
    await session.flush()

    await _make_task(session, run_id=None, age_days=100, closed=True)  # standalone old
    await _make_task(session, run_id=None, age_days=2, closed=False)  # standalone recent

    await session.commit()
    return {"old": old.id, "recent": recent.id}


async def test_prunes_old_run_with_all_dependents_keeps_recent(
    session, patch_factory, seeded_run_tree, form
):
    ids = seeded_run_tree
    result = await retention.prune_run_history(older_than_days=90)

    # Two runs age past the window (``old`` and ``old_inbound_only``); the recent
    # run is kept. ``old_inbound_only`` is referenced only by a webhook_log, which
    # has ondelete SET NULL, so it prunes cleanly without touching that log.
    assert result["workflow_runs"] == 2
    assert result["step_instances"] == 2
    assert result["tasks"] == 2  # one tied to old run + one standalone old task
    assert result["email_logs"] == 1
    assert result["form_submissions"] == 1

    remaining_runs = {r.id for r in (await session.execute(select(WorkflowRun))).scalars().all()}
    assert ids["old"] not in remaining_runs
    assert ids["recent"] in remaining_runs  # recent run kept

    # Recent run's dependents survived.
    recent_steps = await session.execute(
        select(StepInstance).where(StepInstance.workflow_run_id == ids["recent"])
    )
    assert len(recent_steps.scalars().all()) == 1
    recent_tasks = await session.execute(
        select(Task).where(Task.workflow_run_id == ids["recent"])
    )
    assert len(recent_tasks.scalars().all()) == 1

    # Standalone old task pruned, standalone recent task kept. Seeded exactly two
    # standalone tasks (100d and 2d); only the recent one may survive the prune.
    remaining_standalone = await session.execute(
        select(Task).where(Task.workflow_run_id.is_(None))
    )
    standby = list(remaining_standalone.scalars().all())
    assert len(standby) == 1, f"expected 1 surviving standalone task, got {len(standby)}"
    assert standby[0].created_at > _days_ago(50), "surviving standalone task must be recent"


@pytest_asyncio.fixture
async def webhook_guard(session, patch_factory):
    await _make_tenant(session)
    old = await _make_run(session, age_days=100, completed=True)
    await session.commit()
    from app.models.webhook_log import WebhookLog

    wl = WebhookLog(
        id=999900002,
        direction="outgoing",
        event_type="webhook",
        status="failed",
        success=False,
        run_id=old.id,
        endpoint="https://example.com/hook",
    )
    session.add(wl)
    await session.flush()
    # Commit so the FK-check SHARE lock on the parent run is released before prune;
    # otherwise the prune's DELETE FROM workflow_runs blocks on that lock and hits
    # the 30s statement_timeout.
    await session.commit()
    return {"old_run": old.id, "wl_id": wl.id}


async def test_webhook_logs_survive_prune(session, patch_factory, webhook_guard):
    """webhook_logs.run_id has ondelete SET NULL, so prune must not touch it."""
    await retention.prune_run_history(older_than_days=90)
    # Pruning ran on a separate session; drop cached copies so get() re-reads DB.
    session.expire_all()
    from app.models.webhook_log import WebhookLog

    row = await session.get(WebhookLog, webhook_guard["wl_id"])
    assert row is not None  # not deleted
    assert row.run_id is None  # FK would have SET NULL; here it's just untouched-then-orphaned


@pytest_asyncio.fixture
async def stuck_run(session, patch_factory):
    await _make_tenant(session)
    run = await _make_run(session, age_days=120, completed=False, status="running")
    await session.commit()
    return run.id


async def test_stuck_running_run_pruned_by_created_at(session, patch_factory, stuck_run):
    # No completed_at -> retention falls back to created_at (120d ago) -> pruned.
    result = await retention.prune_run_history(older_than_days=90)
    assert result["workflow_runs"] == 1
    remaining = {r.id for r in (await session.execute(select(WorkflowRun))).scalars().all()}
    assert stuck_run not in remaining


async def test_configurable_window(session, patch_factory):
    await _make_tenant(session)
    thirty = await _make_run(session, age_days=30, completed=True)
    five = await _make_run(session, age_days=5, completed=True)
    await session.commit()

    result = await retention.prune_run_history(older_than_days=10)
    assert result["workflow_runs"] == 1
    remaining = {r.id for r in (await session.execute(select(WorkflowRun))).scalars().all()}
    assert thirty.id not in remaining
    assert five.id in remaining


async def test_idempotent_second_run(session, patch_factory, seeded_run_tree, form):
    first = await retention.prune_run_history(older_than_days=90)
    assert sum(first.values()) > 0
    second = await retention.prune_run_history(older_than_days=90)
    assert second == {
        "workflow_runs": 0,
        "step_instances": 0,
        "tasks": 0,
        "email_logs": 0,
        "form_submissions": 0,
    }


async def test_nothing_old_is_noop(session, patch_factory):
    await _make_tenant(session)
    await _make_run(session, age_days=1, completed=True)
    await _make_run(session, age_days=10, completed=True)
    await session.commit()

    result = await retention.prune_run_history(older_than_days=90)
    assert result == {
        "workflow_runs": 0,
        "step_instances": 0,
        "tasks": 0,
        "email_logs": 0,
        "form_submissions": 0,
    }


async def test_standalone_task_uses_last_activity(session, patch_factory):
    await _make_tenant(session)
    # created long ago but updated recently -> must be KEPT (coalesce picks updated_at).
    fresh = Task(
        tenant_id=1,
        workflow_run_id=None,
        title="still-active",
        status="owned",
        created_at=_days_ago(200),
        updated_at=_days_ago(1),
        completed_at=None,
        closed_at=None,
    )
    # everything old -> must be PRUNED.
    stale = Task(
        tenant_id=1,
        workflow_run_id=None,
        title="dead",
        status="closed",
        created_at=_days_ago(200),
        updated_at=_days_ago(200),
        completed_at=_days_ago(200),
        closed_at=_days_ago(200),
    )
    session.add_all([fresh, stale])
    await session.flush()
    fresh_id, stale_id = fresh.id, stale.id
    await session.commit()

    await retention.prune_run_history(older_than_days=90)
    # Pruning ran on a separate session; drop cached copies so get() re-reads DB.
    session.expire_all()

    fresh_row = await session.get(Task, fresh_id)
    stale_row = await session.get(Task, stale_id)
    assert fresh_row is not None  # kept: updated recently
    assert stale_row is None  # pruned: no recent activity


async def test_fk_consistency_after_prune(session, patch_factory, seeded_run_tree, form):
    """After pruning, no dependent row may reference a run that no longer exists."""
    await retention.prune_run_history(older_than_days=90)

    async with retention.async_session_factory() as db:
        orphan_steps = await db.execute(
            select(StepInstance).where(
                StepInstance.workflow_run_id.notin_(select(WorkflowRun.id))
            )
        )
        orphan_tasks = await db.execute(
            select(Task).where(Task.workflow_run_id.notin_(select(WorkflowRun.id)))
        )
        orphan_logs = await db.execute(
            select(EmailProcessingLog).where(
                EmailProcessingLog.run_id.notin_(select(WorkflowRun.id))
            )
        )
        orphan_subs = await db.execute(
            select(FormSubmission).where(
                FormSubmission.workflow_run_id.notin_(select(WorkflowRun.id))
            )
        )
        assert orphan_steps.scalars().all() == []
        assert orphan_tasks.scalars().all() == []
        assert orphan_logs.scalars().all() == []
        assert orphan_subs.scalars().all() == []
