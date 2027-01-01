"""Per-tenant run quotas and fair use.

Tenants can set four optional limits (0 = no tenant-specific limit):

* ``max_concurrent_runs``: maximum pending + running runs for the tenant.
* ``max_run_duration_seconds``: maximum run timeout; larger requested timeouts
  are capped to this value and a zero timeout gets capped too.
* ``max_steps_per_run``: maximum number of workflow steps a run may contain.
* ``max_run_input_bytes``: maximum UTF-8 JSON size of the run input.

Checks run before any run row is created. ``RunQuotaExceededError`` subclasses
``ValueError`` so existing trigger callers keep their bad-request handling; the
HTTP trigger endpoint maps it to HTTP 429.
"""

import json
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant


class RunQuotaExceededError(ValueError):
    """Raised when a run would exceed a tenant run quota."""

    def __init__(self, message: str, quota: str, limit: int) -> None:
        super().__init__(message)
        self.quota = quota
        self.limit = limit


@dataclass(frozen=True)
class TenantRunQuotas:
    max_concurrent_runs: int = 0
    max_run_duration_seconds: int = 0
    max_steps_per_run: int = 0
    max_run_input_bytes: int = 0


def _quota_int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _payload_size_bytes(value) -> int:
    try:
        encoded = json.dumps(
            value, default=str, ensure_ascii=False, separators=(",", ":")
        )
    except (TypeError, ValueError):
        encoded = str(value)
    return len(encoded.encode("utf-8", errors="replace"))


async def load_tenant_run_quotas(
    db: AsyncSession, tenant_id: int | None
) -> TenantRunQuotas:
    """Load the quota values for a tenant; missing tenant or unset values are 0."""
    if tenant_id is None:
        return TenantRunQuotas()
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        return TenantRunQuotas()
    return TenantRunQuotas(
        max_concurrent_runs=_quota_int(getattr(tenant, "max_concurrent_runs", 0)),
        max_run_duration_seconds=_quota_int(
            getattr(tenant, "max_run_duration_seconds", 0)
        ),
        max_steps_per_run=_quota_int(getattr(tenant, "max_steps_per_run", 0)),
        max_run_input_bytes=_quota_int(getattr(tenant, "max_run_input_bytes", 0)),
    )


async def apply_tenant_run_quotas(
    db: AsyncSession,
    workflow: Workflow,
    steps,
    run_data,
) -> int:
    """Check tenant quotas before a run is created and return the effective timeout.

    Raises ``RunQuotaExceededError`` when a limit is exceeded.
    """
    quotas = await load_tenant_run_quotas(db, workflow.tenant_id)
    tenant_id = workflow.tenant_id

    if quotas.max_steps_per_run > 0:
        step_count = len(steps)
        if step_count > quotas.max_steps_per_run:
            raise RunQuotaExceededError(
                f"Tenant run quota exceeded: workflow has {step_count} steps, "
                f"limit is {quotas.max_steps_per_run}",
                "max_steps_per_run",
                quotas.max_steps_per_run,
            )

    if quotas.max_run_input_bytes > 0:
        size = _payload_size_bytes(run_data.input_data or {})
        if size > quotas.max_run_input_bytes:
            raise RunQuotaExceededError(
                f"Tenant run quota exceeded: run input is {size} bytes, "
                f"limit is {quotas.max_run_input_bytes} bytes",
                "max_run_input_bytes",
                quotas.max_run_input_bytes,
            )

    if quotas.max_concurrent_runs > 0 and tenant_id is not None:
        active = (
            await db.execute(
                select(func.count())
                .select_from(WorkflowRun)
                .where(
                    WorkflowRun.tenant_id == tenant_id,
                    WorkflowRun.status.in_(("pending", "running")),
                )
            )
        ).scalar_one()
        if active >= quotas.max_concurrent_runs:
            raise RunQuotaExceededError(
                f"Tenant run quota exceeded: tenant has {active} active runs, "
                f"limit is {quotas.max_concurrent_runs}",
                "max_concurrent_runs",
                quotas.max_concurrent_runs,
            )

    timeout = _quota_int(getattr(run_data, "timeout_seconds", 0))
    if quotas.max_run_duration_seconds > 0:
        if timeout <= 0 or timeout > quotas.max_run_duration_seconds:
            timeout = quotas.max_run_duration_seconds
    return timeout
