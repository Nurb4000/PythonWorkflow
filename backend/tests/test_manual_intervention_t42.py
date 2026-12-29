"""T4.2: run-level manual intervention (pause, resume, skip step, force-complete).

Operators can pause a running run at the next step boundary, resume it, skip a
pending step of a paused run, or force-complete a pending/failed step with
operator output. All actions are audited in ``custom_data.interventions``.
"""

import asyncio

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.workflow_engine as we_module
from app.api.workflow_runs import (
    ForceCompleteRequest,
    cancel_run,
    force_complete_run_step,
    pause_run,
    resume_run,
    skip_run_step,
)
from app.models.auth import User
from app.models.schemas import StepInstance, Workflow, WorkflowRun
from app.schemas.workflow import WorkflowCreate, WorkflowRunCreate
from app.services.step_executors import BaseExecutor
from app.services.workflow_engine import WorkflowEngine


def _bind_engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


class _HookedExecutor(BaseExecutor):
    """Records executions and calls ``hook(name, input_data)`` before returning."""

    def __init__(self):
        self.executed = []
        self.inputs = {}
        self.failing = set()
        self.compensated = []
        self.real_compensation = False
        self.hook = None

    async def execute(self, input_data, step_definition, db=None):
        name = step_definition.get("name", "step")
        self.executed.append(name)
        self.inputs[name] = dict(input_data or {})
        if self.hook:
            await self.hook(name, input_data)
        if name in self.failing:
            raise ValueError(f"{name} blew up")
        return {"step": name}

    async def compensate(self, input_data, step_definition, output_data, db=None):
        name = step_definition.get("name", "step")
        self.compensated.append(name)
        if self.real_compensation:
            return {"compensated": True, "step": name}
        return {"compensated": False, "note": "no-op"}


class TestManualIntervention:
    @pytest.fixture(autouse=True)
    def _register(self, db_engine, monkeypatch):
        self.db_engine = db_engine
        self.engine = _bind_engine(db_engine, monkeypatch)
        self.fake = _HookedExecutor()
        monkeypatch.setattr(self.engine, "step_executors", {"comp": self.fake})

    def _pause_after(self, name):
        async def _hook(step_name, input_data):
            if step_name != name:
                return
            run_id = input_data.get("_workflow_run_id")
            factory = async_sessionmaker(
                self.db_engine, class_=AsyncSession, expire_on_commit=False
            )
            async with factory() as s:
                await self.engine.request_pause(s, run_id, requested_by="tester")

        self.fake.hook = _hook

    async def _steps(self, session, run_id):
        session.expunge_all()
        stmt = (
            select(StepInstance)
            .where(StepInstance.workflow_run_id == run_id)
            .order_by(StepInstance.position)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def _wait(self, session, run_id, status, timeout=10.0):
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(0.05)
            session.expunge_all()
            run = await session.get(WorkflowRun, run_id)
            if run is None:
                continue
            await session.refresh(run)
            insts = await self._steps(session, run_id)
            if run.status == status and all(i.status != "running" for i in insts):
                return run, insts
        raise AssertionError(f"run {run_id} did not reach {status} in time")

    async def _linear_workflow(self, session, name):
        return await self.engine.create_workflow(
            session,
            WorkflowCreate(name=name, steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
                {"step_type": "comp", "definition": {"name": "C"}},
            ], config={}),
        )

    async def test_pause_then_resume_linear(self, session):
        wf = await self._linear_workflow(session, "pause-linear")
        self._pause_after("A")
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        paused, insts = await self._wait(session, run.id, "paused")

        assert self.fake.executed == ["A"]
        assert [i.status for i in insts] == ["completed", "pending", "pending"]
        assert paused.completed_at is None
        assert (paused.custom_data or {}).get("interventions")[0]["type"] == "pause"
        assert (paused.custom_data or {}).get("paused_at")

        resumed = await self.engine.resume_run(session, run.id, resumed_by="tester")
        assert resumed.status in ("pending", "running")

        done, insts = await self._wait(session, run.id, "completed")
        assert self.fake.executed == ["A", "B", "C"]
        assert [i.status for i in insts] == ["completed"] * 3
        types = [e["type"] for e in (done.custom_data or {}).get("interventions") or []]
        assert types == ["pause", "resume"]
        assert done.custom_data["interventions"][1]["by"] == "tester"

    async def test_skip_pending_step_linear(self, session):
        wf = await self._linear_workflow(session, "skip-linear")
        self._pause_after("A")
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        paused, insts = await self._wait(session, run.id, "paused")
        step_b = insts[1].step_id

        skipped = await self.engine.skip_step(session, run.id, step_b, skipped_by="tester")
        assert skipped.status == "skipped"
        assert skipped.output_data == {"skipped_reason": "manual_skip"}

        await self.engine.resume_run(session, run.id, resumed_by="tester")
        done, insts = await self._wait(session, run.id, "completed")
        assert self.fake.executed == ["A", "C"]
        assert [i.status for i in insts] == ["completed", "skipped", "completed"]
        entries = done.custom_data["interventions"]
        assert [e["type"] for e in entries] == ["pause", "skip", "resume"]
        assert entries[1]["step_id"] == step_b
        assert entries[1]["by"] == "tester"

    async def test_force_complete_step_linear(self, session):
        wf = await self._linear_workflow(session, "force-linear")
        self._pause_after("A")
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        paused, insts = await self._wait(session, run.id, "paused")
        step_b = insts[1].step_id

        updated = await self.engine.force_complete_step(
            session, run.id, step_b, output_data={"forced": True}, completed_by="tester"
        )
        assert updated.status == "paused"

        await self.engine.resume_run(session, run.id, resumed_by="tester")
        done, insts = await self._wait(session, run.id, "completed")
        assert self.fake.executed == ["A", "C"]
        assert insts[1].status == "completed"
        assert insts[1].output_data == {"forced": True}
        assert self.fake.inputs["C"].get("forced") is True
        entries = done.custom_data["interventions"]
        assert [e["type"] for e in entries] == ["pause", "force_complete", "resume"]
        assert entries[1]["output_keys"] == ["forced"]
        assert entries[1]["by"] == "tester"

    async def test_force_complete_failed_step_restarts_run(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="force-failed", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
                {"step_type": "comp", "definition": {"name": "C"}},
            ], config={}),
        )
        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        failed, insts = await self._wait(session, run.id, "failed")
        assert [i.status for i in insts] == ["completed", "failed", "pending"]
        step_b = insts[1].step_id

        self.fake.failing = set()
        updated = await self.engine.force_complete_step(
            session, run.id, step_b, output_data={"ok": True}, completed_by="tester"
        )
        assert updated.status in ("pending", "running")

        done, insts = await self._wait(session, run.id, "completed")
        assert self.fake.executed == ["A", "B", "C"]
        assert [i.status for i in insts] == ["completed"] * 3
        assert insts[1].output_data == {"ok": True}
        assert self.fake.inputs["C"].get("ok") is True
        assert done.custom_data["interventions"][-1]["step_id"] == step_b

    async def test_graph_pause_and_resume(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="pause-graph", steps=[
                {"step_type": "comp", "title": "A", "definition": {"name": "A"}},
                {"step_type": "comp", "title": "B", "definition": {"name": "B"}},
                {"step_type": "comp", "title": "C", "definition": {"name": "C"}},
            ], config={}),
        )
        wf = await session.get(Workflow, wf.id)
        await session.refresh(wf, attribute_names=["steps"])
        by = {s.title: s for s in wf.steps}
        by["A"].definition = {"name": "A", "next_step_ids": [by["B"].id]}
        by["B"].definition = {"name": "B", "next_step_ids": [by["C"].id]}
        by["C"].definition = {"name": "C"}
        wf.config = {"start_step_ids": [by["A"].id]}
        await session.commit()

        self._pause_after("A")
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        paused, insts = await self._wait(session, run.id, "paused")

        assert self.fake.executed == ["A"]
        status_by_step = {i.step_id: i.status for i in insts}
        assert status_by_step[by["A"].id] == "completed"
        assert status_by_step[by["B"].id] == "pending"
        assert status_by_step[by["C"].id] == "pending"

        await self.engine.resume_run(session, run.id, resumed_by="tester")
        done, insts = await self._wait(session, run.id, "completed")
        assert self.fake.executed == ["A", "B", "C"]
        assert all(i.status == "completed" for i in insts)

    async def test_guards(self, session):
        wf = await self._linear_workflow(session, "intervention-guards")
        self._pause_after("A")
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        paused, insts = await self._wait(session, run.id, "paused")
        step_a, step_b = insts[0].step_id, insts[1].step_id

        # Pause on an already paused run is refused; resume works only when paused.
        with pytest.raises(ValueError, match="cannot be paused"):
            await self.engine.request_pause(session, run.id)
        with pytest.raises(ValueError, match="not part of this run"):
            await self.engine.skip_step(session, run.id, 987654)
        with pytest.raises(ValueError, match="cannot be skipped"):
            await self.engine.skip_step(session, run.id, step_a)

        await self.engine.force_complete_step(session, run.id, step_b, output_data={})
        with pytest.raises(ValueError, match="cannot be force-completed"):
            await self.engine.force_complete_step(session, run.id, step_b, output_data={})
        with pytest.raises(ValueError, match="not part of this run"):
            await self.engine.force_complete_step(session, run.id, 987654, output_data={})

        await self.engine.resume_run(session, run.id)
        done, _ = await self._wait(session, run.id, "completed")
        assert done.status == "completed"

        # On a completed run every intervention is refused.
        with pytest.raises(ValueError, match="cannot be paused"):
            await self.engine.request_pause(session, run.id)
        with pytest.raises(ValueError, match="cannot be resumed"):
            await self.engine.resume_run(session, run.id)
        with pytest.raises(ValueError, match="Pause the run"):
            await self.engine.skip_step(session, run.id, step_a)
        with pytest.raises(ValueError, match="Pause the run"):
            await self.engine.force_complete_step(session, run.id, step_a, output_data={})

    async def test_force_complete_rejects_real_compensation(self, session):
        wf = await self.engine.create_workflow(
            session,
            WorkflowCreate(name="force-compensated", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
            ], config={}),
        )
        self.fake.real_compensation = True
        self.fake.failing = {"B"}
        run = await self.engine.trigger_workflow(session, wf.id, WorkflowRunCreate())
        for _ in range(60):
            await session.refresh(run)
            if (run.custom_data or {}).get("compensations"):
                break
            await asyncio.sleep(0.05)
        assert run.status == "failed"
        assert self.fake.compensated == ["A"]

        self.fake.failing = set()
        insts = await self._steps(session, run.id)
        with pytest.raises(ValueError, match="compensation"):
            await self.engine.force_complete_step(
                session, run.id, insts[1].step_id, output_data={"ok": True}
            )
        run = await session.get(WorkflowRun, run.id)
        await session.refresh(run)
        assert run.status == "failed"


class TestInterventionEndpoints:
    @pytest_asyncio.fixture
    async def env(self, session):
        from types import SimpleNamespace

        wf = await WorkflowEngine().create_workflow(
            session,
            WorkflowCreate(name="intervention-endpoint", steps=[
                {"step_type": "comp", "definition": {"name": "A"}},
                {"step_type": "comp", "definition": {"name": "B"}},
            ], config={}),
        )
        admin = User(
            username="intervention-admin", email="intervention-admin@test.local",
            password_hash="x", role="admin", is_active=True, is_verified=True,
            tenant_id=wf.tenant_id,
        )
        session.add(admin)
        await session.commit()
        await session.refresh(admin)

        run = WorkflowRun(
            workflow_id=wf.id, status="paused", triggered_by="test",
            workflow_name=wf.name, input_data={},
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)

        inst = StepInstance(
            workflow_run_id=run.id, step_id=None, status="pending",
            step_type="comp", step_title="A", input_data={}, output_data={},
        )
        session.add(inst)
        await session.commit()
        await session.refresh(inst)
        return SimpleNamespace(session=session, admin=admin, wf=wf, run=run, inst=inst)

    async def test_endpoints_map_errors_and_passthrough(self, env, monkeypatch):
        # 404 unknown run on every endpoint
        with pytest.raises(HTTPException) as exc:
            await pause_run(999999, env.admin, env.session)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await resume_run(999999, env.admin, env.session)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await skip_run_step(999999, 1, env.admin, env.session)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await force_complete_run_step(999999, 1, ForceCompleteRequest(), env.admin, env.session)
        assert exc.value.status_code == 404

        calls = {}
        state = {"refuse": True}

        async def _pause(self, db, run_id, requested_by=None):
            calls.update(kind="pause", run_id=run_id, by=requested_by)
            if state["refuse"]:
                raise ValueError("Run cannot be paused (status: completed)")
            return env.run

        async def _resume(self, db, run_id, resumed_by=None):
            calls.update(kind="resume", run_id=run_id, by=resumed_by)
            if state["refuse"]:
                raise ValueError("Run cannot be resumed (status: running)")
            return env.run

        async def _skip(self, db, run_id, step_id, skipped_by=None):
            calls.update(kind="skip", run_id=run_id, step_id=step_id, by=skipped_by)
            if state["refuse"]:
                raise ValueError("Pause the run before skipping steps (status: running)")
            return env.inst

        async def _force(self, db, run_id, step_id, output_data=None, completed_by=None):
            calls.update(kind="force", run_id=run_id, step_id=step_id,
                         output_data=output_data, by=completed_by)
            if state["refuse"]:
                raise ValueError("Step 7 cannot be force-completed (status: running)")
            return env.run

        monkeypatch.setattr(we_module.WorkflowEngine, "request_pause", _pause)
        monkeypatch.setattr(we_module.WorkflowEngine, "resume_run", _resume)
        monkeypatch.setattr(we_module.WorkflowEngine, "skip_step", _skip)
        monkeypatch.setattr(we_module.WorkflowEngine, "force_complete_step", _force)

        # 400: engine refuses, detail passed through
        with pytest.raises(HTTPException) as exc:
            await pause_run(env.run.id, env.admin, env.session)
        assert exc.value.status_code == 400
        assert "cannot be paused" in exc.value.detail
        with pytest.raises(HTTPException) as exc:
            await resume_run(env.run.id, env.admin, env.session)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            await skip_run_step(env.run.id, 7, env.admin, env.session)
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException) as exc:
            await force_complete_run_step(
                env.run.id, 7, ForceCompleteRequest(output_data={"x": 1}), env.admin, env.session
            )
        assert exc.value.status_code == 400

        # Success: passes ids, output and user through
        state["refuse"] = False
        resp = await pause_run(env.run.id, env.admin, env.session)
        assert resp.id == env.run.id
        assert calls["kind"] == "pause" and calls["by"] == "intervention-admin"
        resp = await resume_run(env.run.id, env.admin, env.session)
        assert calls["kind"] == "resume"
        resp = await skip_run_step(env.run.id, 7, env.admin, env.session)
        assert calls["kind"] == "skip"
        assert calls["run_id"] == env.run.id and calls["step_id"] == 7
        assert calls["by"] == "intervention-admin"
        assert resp.id == env.inst.id
        resp = await force_complete_run_step(
            env.run.id, 7, ForceCompleteRequest(output_data={"x": 1}), env.admin, env.session
        )
        assert calls["kind"] == "force"
        assert calls["step_id"] == 7
        assert calls["output_data"] == {"x": 1}
        assert calls["by"] == "intervention-admin"

    async def test_paused_run_can_be_cancelled(self, env):
        resp = await cancel_run(env.wf.id, env.run.id, env.admin, env.session)
        assert "cancelled" in resp["message"].lower()
        await env.session.refresh(env.run)
        assert env.run.status == "cancelled"
