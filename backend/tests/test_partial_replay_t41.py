"""T4.1: partial replay from a failed step.

A failed run can be replayed from its failed step: earlier completed steps keep
their state and are NOT executed again, the failed step is reset to pending and
the run continues (linear and graph mode). Runs whose completed steps were
actually undone by SAGA compensation are rejected, and only failed steps of a
failed run can be replayed.
"""

import asyncio

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.workflow_engine as we_module
from app.api.workflow_runs import ReplayRequest, replay_failed_run as replay_endpoint
from app.models.auth import User
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services.step_executors import BaseExecutor
from app.services.workflow_engine import WorkflowEngine


def _bind_engine(db_engine, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession as AS, async_sessionmaker as maker

    factory = maker(db_engine, class_=AS, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


async def wait_run(session, run_id, timeout=10.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.05)
        run = await session.get(WorkflowRun, run_id)
        if run is not None:
            await session.refresh(run)
            if run.status in ("completed", "failed", "waiting"):
                return run
    raise AssertionError(f"run {run_id} did not finish in time")


class _FlakyExecutor(BaseExecutor):
    """Records executions. A step fails while its name is in ``failing``."""

    def __init__(self):
        self.executed = []
        self.failing = set()
        self.compensated = []
        self.real_compensation = False

    async def execute(self, input_data, step_definition, db=None):
        name = step_definition.get("name", "step")
        self.executed.append(name)
        if name in self.failing:
            raise ValueError(f"{name} blew up")
        return {"step": name}

    async def compensate(self, input_data, step_definition, output_data, db=None):
        name = step_definition.get("name", "step")
        self.compensated.append(name)
        if self.real_compensation:
            return {"compensated": True, "step": name}
        return {"compensated": False, "note": "no-op"}


class TestPartialReplay:
    @pytest.fixture(autouse=True)
    def _register(self, db_engine, monkeypatch):
        self.engine = _bind_engine(db_engine, monkeypatch)
        self.fake = _FlakyExecutor()
        monkeypatch.setattr(self.engine, "step_executors", {"comp": self.fake})

    async def _steps(self, session, run_id):
        session.expunge_all()
        stmt = (
            select(StepInstance)
            .where(StepInstance.workflow_run_id == run_id)
            .order_by(StepInstance.position)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def test_linear_replay_runs_only_failed_step_and_rest(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="replay-linear", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
                {"step_type": "comp", "definition": {"name": "C"}},
            ], config={}),
        )
        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate(input_data={"x": 1}))
        run = await wait_run(session, run.id)
        assert run.status == "failed"
        assert self.fake.executed == ["A", "B"]
        # Let the post-failure compensation audit commit.
        for _ in range(60):
            await session.refresh(run)
            if (run.custom_data or {}).get("compensations"):
                break
            await asyncio.sleep(0.05)

        insts = await self._steps(session, run.id)
        assert [i.status for i in insts] == ["completed", "failed", "pending"]

        self.fake.failing = set()
        replayed = await self.engine.replay_failed_run(session, run.id, replayed_by="tester")
        assert replayed.status in ("pending", "running")
        assert replayed.error_message == ""
        assert replayed.custom_data["replays"][0]["step_id"] == insts[1].step_id
        assert replayed.custom_data["replays"][0]["replayed_by"] == "tester"

        run = await wait_run(session, run.id)
        assert run.status == "completed"
        # A was NOT executed again; B was retried and C continued.
        assert self.fake.executed == ["A", "B", "B", "C"]

        insts = await self._steps(session, run.id)
        assert [i.status for i in insts] == ["completed", "completed", "completed"]
        assert all(i.error_message in ("", None) for i in insts)
        assert run.input_data.get("step") == "C"

    async def test_graph_replay_skips_completed_branches(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="replay-graph", steps=[
                {"step_type": "comp", "title": "A", "definition": {"name": "A"}},
                {"step_type": "comp", "title": "B", "definition": {"name": "B"}},
                {"step_type": "comp", "title": "C", "definition": {"name": "C"}},
                {"step_type": "comp", "title": "D", "definition": {"name": "D"}},
            ], config={}),
        )
        wf = await session.get(Workflow, wf.id)
        await session.refresh(wf, attribute_names=["steps"])
        by = {s.title: s for s in wf.steps}
        # Graph edges reference real step row ids.
        by["A"].definition = {"name": "A", "next_step_ids": [by["B"].id, by["D"].id]}
        by["B"].definition = {"name": "B", "next_step_ids": [by["C"].id]}
        by["C"].definition = {"name": "C"}
        by["D"].definition = {"name": "D"}
        wf.config = {"start_step_ids": [by["A"].id]}
        await session.commit()

        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        run = await wait_run(session, run.id)
        assert run.status == "failed"
        # Wait until the sibling branch D finished and the run has no running step.
        for _ in range(100):
            await session.refresh(run)
            insts = await self._steps(session, run.id)
            if run.status == "failed" and all(i.status != "running" for i in insts):
                break
            await asyncio.sleep(0.05)

        assert "A" in self.fake.executed
        assert self.fake.executed.count("A") == 1
        status_by_step = {i.step_id: i.status for i in insts}
        assert status_by_step[by["B"].id] == "failed"
        assert status_by_step[by["C"].id] in ("pending", "skipped")
        assert status_by_step[by["A"].id] == "completed"
        # A sibling branch is stopped when another branch fails, so D must be
        # pending/skipped rather than completed.
        assert status_by_step[by["D"].id] in ("pending", "skipped")

        executed_before = len(self.fake.executed)
        self.fake.failing = set()
        await self.engine.replay_failed_run(session, run.id)
        run = await wait_run(session, run.id)
        assert run.status == "completed"

        after = self.fake.executed[executed_before:]
        assert "B" in after and "C" in after and "D" in after
        assert "A" not in after

        insts = await self._steps(session, run.id)
        assert all(i.status == "completed" for i in insts)

    async def test_replay_rejects_bad_targets_and_states(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="replay-guards", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
            ], config={}),
        )
        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        run = await wait_run(session, run.id)
        insts = await self._steps(session, run.id)

        # Completed step as explicit target is rejected.
        with pytest.raises(ValueError, match="not failed"):
            await self.engine.replay_failed_run(session, run.id, step_id=insts[0].step_id)
        # Unknown step id is rejected.
        with pytest.raises(ValueError, match="not part of this run"):
            await self.engine.replay_failed_run(session, run.id, step_id=987654)
        # A completed run cannot be replayed.
        self.fake.failing = set()
        await self.engine.replay_failed_run(session, run.id)
        run = await wait_run(session, run.id)
        assert run.status == "completed"
        with pytest.raises(ValueError, match="cannot be replayed"):
            await self.engine.replay_failed_run(session, run.id)

    async def test_replay_rejects_run_with_real_compensation(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="replay-compensated", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
            ], config={}),
        )
        self.fake.real_compensation = True
        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        run = await wait_run(session, run.id)
        for _ in range(60):
            await session.refresh(run)
            if (run.custom_data or {}).get("compensations"):
                break
            await asyncio.sleep(0.05)
        assert run.status == "failed"
        assert self.fake.compensated == ["A"]

        self.fake.failing = set()
        with pytest.raises(ValueError, match="compensation"):
            await self.engine.replay_failed_run(session, run.id)
        await session.refresh(run)
        assert run.status == "failed"


class TestReplayEndpoint:
    @pytest_asyncio.fixture
    async def env(self, session):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        wf = await WorkflowEngine().create_workflow(
            session,
            WorkflowCreate(name="replay-endpoint", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
            ], config={}),
        )
        admin = User(
            username="replay-admin", email="replay-admin@test.local",
            password_hash="x", role="admin", is_active=True, is_verified=True,
            tenant_id=wf.tenant_id,
        )
        session.add(admin)
        await session.commit()
        await session.refresh(admin)

        run = WorkflowRun(
            workflow_id=wf.id, status="failed", triggered_by="test",
            workflow_name=wf.name, input_data={}, error_message="boom",
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)
        return SimpleNamespace(session=session, admin=admin, wf=wf, run=run)

    async def test_endpoint_maps_errors_and_calls_engine(self, env, monkeypatch):
        from app.services import workflow_engine as we_mod

        # 404: unknown run
        with pytest.raises(HTTPException) as exc:
            await replay_endpoint(999999, ReplayRequest(), env.admin, env.session)
        assert exc.value.status_code == 404

        calls = {}
        state = {"refuse": True}

        async def _fake(self, db, run_id, step_id=None, replayed_by=None, replayed_by_user_id=None):
            calls.update(
                run_id=run_id, step_id=step_id, replayed_by=replayed_by,
                replayed_by_user_id=replayed_by_user_id,
            )
            if state["refuse"]:
                raise ValueError("Run cannot be replayed (status: completed)")
            return env.run

        monkeypatch.setattr(we_mod.WorkflowEngine, "replay_failed_run", _fake)

        # 400: engine refuses (e.g. run not failed)
        with pytest.raises(HTTPException) as exc:
            await replay_endpoint(env.run.id, ReplayRequest(), env.admin, env.session)
        assert exc.value.status_code == 400
        assert "cannot be replayed" in exc.value.detail

        # Success: passes step_id + user through and returns the run
        state["refuse"] = False
        calls.clear()
        resp = await replay_endpoint(env.run.id, ReplayRequest(step_id=42), env.admin, env.session)
        assert resp.id == env.run.id
        assert calls == {
            "run_id": env.run.id, "step_id": 42, "replayed_by": env.admin.username,
            "replayed_by_user_id": env.admin.id,
        }
