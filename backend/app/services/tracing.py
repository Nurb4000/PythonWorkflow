"""OpenTelemetry tracing and per-step metrics for workflow runs.

Tracing is off by default. When ``OTEL_TRACING_ENABLED=true`` the app builds a
``TracerProvider`` and emits one ``workflow.run`` span per run execution and one
``workflow.step`` child span per step attempt. Spans go to the OTLP/HTTP
endpoint from ``OTEL_EXPORTER_OTLP_ENDPOINT``; when that is empty they print to
stdout (ConsoleSpanExporter) for local debugging.

Per-step metrics are always recorded in the in-memory Prometheus registry
(``workflow_steps_total`` and ``workflow_step_duration_seconds``), even when
tracing is disabled.
"""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from app.core.config import settings
from app.services.metrics import metrics_registry

logger = logging.getLogger(__name__)

_TRACER_NAME = "instant_workflow"
_tracer = trace.get_tracer(_TRACER_NAME)
_provider = None


def configure_tracing(
    config=None, exporter: Any = None, simple_processor: bool = False
):
    """Set up the tracer provider from settings (or a test exporter).

    Returns the provider when tracing is enabled, else ``None``. ``exporter``
    and ``simple_processor`` are test hooks; production uses the OTLP exporter
    when an endpoint is configured, otherwise the console exporter.
    """
    global _tracer, _provider
    cfg = config or settings
    enabled = bool(getattr(cfg, "otel_tracing_enabled", False)) or exporter is not None
    if not enabled:
        _tracer = trace.get_tracer(_TRACER_NAME)
        logger.info("OpenTelemetry tracing is disabled")
        return None

    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )

    service_name = (
        getattr(cfg, "otel_service_name", "") or "instant-workflow"
    ).strip() or "instant-workflow"
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))

    if exporter is None:
        endpoint = (getattr(cfg, "otel_exporter_otlp_endpoint", "") or "").strip()
        if endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            exporter = OTLPSpanExporter(endpoint=endpoint)
            logger.info("OpenTelemetry tracing enabled; exporting to %s", endpoint)
        else:
            exporter = ConsoleSpanExporter()
            logger.info("OpenTelemetry tracing enabled; exporting spans to stdout")

    processor = (
        SimpleSpanProcessor(exporter)
        if simple_processor
        else BatchSpanProcessor(exporter)
    )
    provider.add_span_processor(processor)
    _provider = provider
    _tracer = provider.get_tracer(_TRACER_NAME)
    return provider


def shutdown_tracing() -> None:
    """Flush and stop the active tracer provider, if any."""
    global _provider, _tracer
    if _provider is not None:
        try:
            _provider.shutdown()
        except Exception:  # best-effort on shutdown
            logger.exception("Failed to shut down OpenTelemetry tracer provider")
    _provider = None
    _tracer = trace.get_tracer(_TRACER_NAME)


def is_tracing_enabled() -> bool:
    return _provider is not None


@contextmanager
def run_span(run_id: int) -> Iterator[Any]:
    """Start a ``workflow.run`` span for one run execution attempt."""
    with _tracer.start_as_current_span(
        "workflow.run",
        attributes={"workflow.run.id": int(run_id)},
    ) as span:
        try:
            yield span
        except Exception as exc:
            _record_error(span, exc)
            raise


def annotate_run_span(
    workflow_id: Optional[int],
    workflow_name: Optional[str] = None,
    tenant_id: Optional[int] = None,
) -> None:
    """Add workflow/tenant attributes to the current run span."""
    span = trace.get_current_span()
    if span is None or not span.is_recording():
        return
    if workflow_id is not None:
        span.set_attribute("workflow.id", int(workflow_id))
        span.update_name(f"workflow.run {workflow_id}")
    if workflow_name:
        span.set_attribute("workflow.name", str(workflow_name))
    if tenant_id is not None:
        span.set_attribute("tenant.id", int(tenant_id))


def set_run_span_status(status: Optional[str]) -> None:
    """Record the final run status on the current run span."""
    span = trace.get_current_span()
    if span is None or not span.is_recording() or not status:
        return
    span.set_attribute("workflow.run.status", str(status))
    if status in ("failed", "timeout"):
        span.set_status(Status(StatusCode.ERROR, f"run {status}"))
    elif status in ("completed", "cancelled", "paused", "waiting"):
        span.set_status(Status(StatusCode.OK))


class StepSpan:
    """Handle yielded inside :func:`step_span` so callers can set the outcome."""

    def __init__(self, span: Any, step_type: str) -> None:
        self.span = span
        self.step_type = step_type or "unknown"
        self.status = "completed"

    def set_status(self, status: str) -> None:
        self.status = status or "unknown"
        if self.span is not None and self.span.is_recording():
            self.span.set_attribute("workflow.step.status", self.status)


@contextmanager
def step_span(
    run_id: int,
    step: Any,
    instance: Any = None,
    attempt: int = 0,
) -> Iterator[StepSpan]:
    """Trace one step attempt and record its duration/failure metric."""
    step_type = (
        getattr(step, "step_type", "")
        or getattr(instance, "step_type", "")
        or "unknown"
    )
    attrs = {
        "workflow.run.id": int(run_id),
        "workflow.step.id": getattr(step, "id", None),
        "workflow.step.type": step_type,
        "workflow.step.title": getattr(step, "title", "") or "",
        "workflow.step.attempt": int(attempt),
        "workflow.step.instance.id": getattr(instance, "id", None),
    }
    attrs = {k: v for k, v in attrs.items() if v is not None}
    started = time.monotonic()
    handle: Optional[StepSpan] = None
    try:
        with _tracer.start_as_current_span("workflow.step", attributes=attrs) as span:
            handle = StepSpan(span, step_type)
            try:
                yield handle
            except Exception as exc:
                handle.set_status("failed")
                _record_error(span, exc)
                raise
            else:
                if span.is_recording():
                    span.set_attribute("workflow.step.status", handle.status)
                    if handle.status not in ("failed", "timeout", "cancelled"):
                        span.set_status(Status(StatusCode.OK))
    finally:
        status = handle.status if handle is not None else "failed"
        metrics_registry.record_workflow_step(
            step_type, status, time.monotonic() - started
        )


def _record_error(span: Any, exc: Exception) -> None:
    if span is None or not span.is_recording():
        return
    span.record_exception(exc)
    span.set_status(Status(StatusCode.ERROR, str(exc)[:200] or exc.__class__.__name__))
