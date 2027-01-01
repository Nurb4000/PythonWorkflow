"""Lightweight, dependency-free observability surface (T3.1).

Provides three things a production deployment needs and nothing more:

1. ``/liveness``  -- trivial liveness probe (always 200 while the process runs).
2. ``/readiness`` -- readiness probe that fails closed (503) when the database is
   unreachable, so orchestrators can route traffic only when the app can serve it.
3. ``/metrics``   -- a minimal Prometheus text-exposition endpoint backed by an
   in-memory registry, populated by :class:`MetricsMiddleware`.

The registry is intentionally stdlib-only (no ``prometheus_client`` dependency) so
it can be added without rebuilding the image or pulling third-party packages. It
exposes exactly the counters/gauges that are cheap to compute in-process:

* ``http_requests_total{method,path,status}`` -- counter
* ``http_request_duration_seconds_sum|count`` -- histogram
* ``active_requests{method}`` -- gauge
* ``app_uptime_seconds`` -- gauge
* ``app_info{version}`` -- constant info metric

All in-memory state is per-process. For a single-worker deployment this is accurate;
for multi-worker deployments each instance exposes its own numbers (the same limitation
as the existing in-memory rate limiter and scheduler job store).
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock
from typing import Awaitable, Callable, Dict, Iterable, Tuple

# Paths excluded from request counters (probes + the metrics endpoint itself) so the
# numbers reflect real user work rather than orchestrator heartbeat traffic.
METRICS_EXCLUDED = frozenset({"/health", "/liveness", "/readiness", "/metrics"})

# Latency buckets in seconds, tuned for this API's fast endpoints.
LATENCY_BUCKETS: Tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


def _normalize_path(path: str) -> str:
    """Collapse dynamic path segments so id-bearing paths share a single label.

    Raw paths would create one time series per id and exhaust label cardinality. Every
    pure-integer segment (``/workflows/123/steps/7``) is replaced with ``<id>`` while
    the path shape is preserved, so ``/workflows/1/steps/2`` and ``/workflows/9/steps/4``
    both normalize to ``/workflows/<id>/steps/<id>``.
    """
    parts = [p for p in path.strip("/").split("?")[0].split("/") if p]
    parts = ["<id>" if p.isdigit() else p for p in parts]
    return "/" + "/".join(parts) if parts else "/"


@dataclass
class _Histogram:
    sum_: float = 0.0
    count: int = 0
    buckets: Dict[float, int] = field(
        default_factory=lambda: {b: 0 for b in LATENCY_BUCKETS}
    )

    def observe(self, seconds: float) -> None:
        self.sum_ += seconds
        self.count += 1
        for bound in LATENCY_BUCKETS:
            if seconds <= bound:
                self.buckets[bound] += 1

    def rendered_buckets(self) -> Iterable[str]:
        """Return cumulative Prometheus bucket lines (label value already formatted).

        ``observe`` already increments every bound whose upper limit is >= the
        observation, so each raw bucket count is cumulative by construction -- we emit
        them directly rather than summing again (which would double-count).
        """
        out = []
        for bound in LATENCY_BUCKETS:
            out.append(f'{{bucket="{bound}"}} {self.buckets[bound]}')
        out.append(f'{{bucket="+Inf"}} {self.count}')
        return out


class MetricsRegistry:
    """Thread-safe, in-process metrics store rendered in Prometheus text format."""

    def __init__(self, version: str = "0.1.0") -> None:
        self._version = version
        self._start = time.monotonic()
        self._lock = Lock()
        self.requests: Dict[Tuple[str, str, str], int] = defaultdict(int)
        self.active: Dict[str, int] = defaultdict(int)
        self.latency: Dict[Tuple[str, str], _Histogram] = defaultdict(
            lambda: _Histogram()
        )
        # Workflow step metrics (finding: per-step duration and failure rate).
        self.workflow_steps: Dict[Tuple[str, str], int] = defaultdict(int)
        self.workflow_step_latency: Dict[Tuple[str, str], _Histogram] = defaultdict(
            lambda: _Histogram()
        )

    def record_request(
        self, method: str, path: str, status: int, duration_seconds: float
    ) -> None:
        norm = _normalize_path(path)
        with self._lock:
            self.requests[(method, norm, str(status))] += 1
            self.latency[(method, norm)].observe(duration_seconds)

    def record_workflow_step(
        self, step_type: str, status: str, duration_seconds: float
    ) -> None:
        """Count one workflow step execution and observe its duration."""
        key = (step_type or "unknown", status or "unknown")
        with self._lock:
            self.workflow_steps[key] += 1
            self.workflow_step_latency[key].observe(max(0.0, duration_seconds))

    def enter(self, method: str) -> None:
        with self._lock:
            self.active[method] += 1

    def exit(self, method: str) -> None:
        with self._lock:
            if self.active.get(method):
                self.active[method] -= 1

    def uptime(self) -> float:
        return time.monotonic() - self._start

    def render(self) -> str:
        with self._lock:
            lines = []
            for (method, path, status), value in sorted(self.requests.items()):
                lines.append(
                    f'http_requests_total{{method="{method}",path="{path}",status="{status}"}} {value}'
                )
            for (method, path), hist in sorted(self.latency.items()):
                labels = f'{{method="{method}",path="{path}"}}'
                for bl in hist.rendered_buckets():
                    lines.append(f'http_request_duration_seconds{labels}_bucket {bl}')
                lines.append(
                    f'http_request_duration_seconds{labels}_sum {hist.sum_:.6f}'
                )
                lines.append(
                    f'http_request_duration_seconds{labels}_count {hist.count}'
                )
            for (step_type, status), value in sorted(self.workflow_steps.items()):
                lines.append(
                    f'workflow_steps_total{{step_type="{step_type}",status="{status}"}} {value}'
                )
            for (step_type, status), hist in sorted(self.workflow_step_latency.items()):
                labels = f'{{step_type="{step_type}",status="{status}"}}'
                for bl in hist.rendered_buckets():
                    lines.append(f"workflow_step_duration_seconds{labels}_bucket {bl}")
                lines.append(
                    f"workflow_step_duration_seconds{labels}_sum {hist.sum_:.6f}"
                )
                lines.append(
                    f"workflow_step_duration_seconds{labels}_count {hist.count}"
                )
            for method, value in sorted(self.active.items()):
                lines.append(f'active_requests{{method="{method}"}} {value}')
            lines.append(f"app_uptime_seconds {self.uptime():.3f}")
            lines.append(f'app_info{{version="{self._version}"}} 1')
        return "\n".join(lines) + "\n"


# Process-wide singleton, mirroring existing singletons (scheduler_service, etc.).
metrics_registry = MetricsRegistry()


class MetricsMiddleware:
    """Populate :data:`metrics_registry` for every HTTP request.

    Added to the app in ``main.py``. Wraps ``send`` so it can read the final status
    code from the HTTP event stream (the reliable Starlette pattern), and records
    method/path/status + latency. Probe endpoints are excluded from the counters.
    """

    def __init__(self, app: Callable, registry: MetricsRegistry | None = None) -> None:
        self.app = app
        self.registry = registry or metrics_registry

    async def __call__(
        self, scope: dict, receive: object, send: object
    ) -> Awaitable[None]:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        from fastapi import Request

        request = Request(scope, receive=receive, send=send)
        method = request.method.upper()
        path = request.url.path
        excluded = _normalize_path(path) in METRICS_EXCLUDED

        self.registry.enter(method)
        started = time.monotonic()
        status_code = 200

        async def wrapped_send(event: dict) -> None:
            nonlocal status_code
            if event["type"] == "http.response.start":
                status_code = event["status"]
            await send(event)

        try:
            await self.app(scope, receive, wrapped_send)
        finally:
            self.registry.exit(method)
            duration = time.monotonic() - started
            if not excluded:
                self.registry.record_request(method, path, status_code, duration)


def is_excluded(path: str) -> bool:
    return _normalize_path(path) in METRICS_EXCLUDED
