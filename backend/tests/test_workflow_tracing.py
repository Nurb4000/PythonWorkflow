"""OpenTelemetry run/step tracing and per-step metrics.

Each workflow run execution emits a ``workflow.run`` span, and each step
attempt emits a ``workflow.step`` child span. Failed steps record the exception
and an ERROR status. Step counts and durations always go to the Prometheus
metrics registry, even when tracing is disabled.
"""

from types import SimpleNamespace
import uuid

import pytest
from opentelemetry.trace import StatusCode
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.schemas import StepInstance, Workflow, WorkflowRun, WorkflowStep
from app.services import tracing
from app.services import workflow_engine as we_module
from app.services.metrics import metrics_registry
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )() as s:
        yield s


@pytest.fixture
def engine(db_engine, monkeypatch):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(we_module, "async_session_factory", factory)
    return WorkflowEngine()


@pytest.fixture
def trace_exporter():
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    tracing.configure_tracing(
        config=SimpleNamespace(
            otel_tracing_enabled=True, otel_service_name="test-service"
        ),
        exporter=exporter,
        simple_processor=True,
    )
    try:
        yield exporter
    finally:
        tracing.shutdown_tracing()


class _OkExecutor:
    def __init__(self, output=None):
        self.output = output or {"ok": True}
        self.calls = 0

    async def execute(self, input_data, step_definition, db=None):
        self.calls += 1
        return dict(self.output)


class _FailExecutor:
    async def execute(self, input_data, step_definition, db=None):
        raise ValueError("boom")


async def _seed_run(session, step_type):
    suffix = uuid.uuid4().hex[:8]
    wf = Workflow(name=f"trace-{step_type}-{suffix}", config={})
    session.add(wf)
    await session.flush()

    step = WorkflowStep(
        workflow_id=wf.id,
        step_type=step_type,
        definition={},
        position=0,
        title="trace step",
        is_enabled=True,
    )
    session.add(step)
    await session.flush()

    run = WorkflowRun(
        workflow_id=wf.id,
        status="pending",
        workflow_name=wf.name,
        input_data={},
    )
    session.add(run)
    await session.flush()

    instance = StepInstance(
        workflow_run_id=run.id,
        step_id=step.id,
        step_title="trace step",
        step_type=step_type,
        step_definition={},
        status="pending",
        position=0,
        input_data={},
    )
    session.add(instance)
    await session.commit()
    return wf, run, step, instance


@pytest.mark.asyncio
async def test_run_and_step_spans_are_exported_with_parent_child(
    session, engine, trace_exporter
):
    step_type = f"fake_ok_{uuid.uuid4().hex[:6]}"
    executor = _OkExecutor({"value": 7})
    engine.step_executors[step_type] = executor
    wf, run, step, instance = await _seed_run(session, step_type)

    await engine._execute_workflow(run.id)

    await session.refresh(run)
    assert run.status == "completed"
    assert executor.calls == 1

    spans = trace_exporter.get_finished_spans()
    run_spans = [s for s in spans if s.name.startswith("workflow.run")]
    step_spans = [s for s in spans if s.name == "workflow.step"]
    assert len(run_spans) == 1
    assert len(step_spans) == 1

    run_span = run_spans[0]
    step_span = step_spans[0]
    assert run_span.context.trace_id == step_span.context.trace_id
    assert step_span.parent is not None
    assert step_span.parent.span_id == run_span.context.span_id
    assert run_span.attributes["workflow.run.id"] == run.id
    assert run_span.attributes["workflow.id"] == wf.id
    assert run_span.attributes["workflow.name"] == wf.name
    assert run_span.attributes["workflow.run.status"] == "completed"
    assert run_span.status.status_code == StatusCode.OK
    assert step_span.attributes["workflow.step.id"] == step.id
    assert step_span.attributes["workflow.step.type"] == step_type
    assert step_span.attributes["workflow.step.status"] == "completed"
    assert step_span.status.status_code == StatusCode.OK


@pytest.mark.asyncio
async def test_failed_step_span_records_error_and_run_status(
    session, engine, trace_exporter
):
    step_type = f"fake_fail_{uuid.uuid4().hex[:6]}"
    engine.step_executors[step_type] = _FailExecutor()
    wf, run, step, instance = await _seed_run(session, step_type)

    await engine._execute_workflow(run.id)

    await session.refresh(run)
    assert run.status == "failed"

    spans = trace_exporter.get_finished_spans()
    run_span = next(s for s in spans if s.name.startswith("workflow.run"))
    step_span = next(s for s in spans if s.name == "workflow.step")
    assert run_span.attributes["workflow.run.status"] == "failed"
    assert run_span.status.status_code == StatusCode.ERROR
    assert step_span.attributes["workflow.step.status"] == "failed"
    assert step_span.status.status_code == StatusCode.ERROR
    events = [event.name for event in step_span.events]
    assert "exception" in events


@pytest.mark.asyncio
async def test_step_metrics_count_completed_and_failed_steps(session, engine):
    ok_type = f"fake_metric_ok_{uuid.uuid4().hex[:6]}"
    fail_type = f"fake_metric_fail_{uuid.uuid4().hex[:6]}"
    engine.step_executors[ok_type] = _OkExecutor()
    engine.step_executors[fail_type] = _FailExecutor()

    _, ok_run, _, _ = await _seed_run(session, ok_type)
    await engine._execute_workflow(ok_run.id)
    _, fail_run, _, _ = await _seed_run(session, fail_type)
    await engine._execute_workflow(fail_run.id)

    ok_count = metrics_registry.workflow_steps[(ok_type, "completed")]
    fail_count = metrics_registry.workflow_steps[(fail_type, "failed")]
    assert ok_count >= 1
    assert fail_count >= 1
    rendered = metrics_registry.render()
    assert (
        f'workflow_steps_total{{step_type="{ok_type}",status="completed"}} {ok_count}'
        in rendered
    )
    assert (
        f'workflow_steps_total{{step_type="{fail_type}",status="failed"}} {fail_count}'
        in rendered
    )
    assert (
        f'workflow_step_duration_seconds{{step_type="{ok_type}",status="completed"}}_count {ok_count}'
        in rendered
    )


def test_tracing_is_disabled_by_default():
    assert (
        tracing.configure_tracing(config=SimpleNamespace(otel_tracing_enabled=False))
        is None
    )
    assert tracing.is_tracing_enabled() is False
