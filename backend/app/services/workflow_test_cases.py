"""Sample-data test cases for workflows.

A test case saves an input set and expected output keys for one workflow.
Running it reuses the dry-run simulation (no side effects) and checks that the
workflow is valid and that every expected output key matches the final context.
Results are stored on the test case row for a quick pass/fail view.
"""
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow_testing import WorkflowTestCase
from app.services.workflow_dry_run import dry_run_workflow

logger = logging.getLogger(__name__)


def _compare_expected(
    expected: Any, actual: Any, path: str = ""
) -> list[dict[str, Any]]:
    """Return mismatches between expected (subset) and actual values."""
    mismatches: list[dict[str, Any]] = []
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [{"path": path or "$", "expected": expected, "actual": actual}]
        for key, value in expected.items():
            child = f"{path}.{key}" if path else str(key)
            if key not in actual:
                mismatches.append(
                    {"path": child, "expected": value, "actual": None, "missing": True}
                )
            else:
                mismatches.extend(_compare_expected(value, actual[key], child))
        return mismatches
    if expected != actual:
        mismatches.append({"path": path or "$", "expected": expected, "actual": actual})
    return mismatches


def case_response(case: WorkflowTestCase) -> dict[str, Any]:
    return {
        "id": case.id,
        "workflow_id": case.workflow_id,
        "name": case.name,
        "description": case.description or "",
        "input_data": case.input_data or {},
        "expected_output": case.expected_output or {},
        "enabled": bool(case.enabled),
        "created_by": case.created_by,
        "created_at": case.created_at,
        "updated_at": case.updated_at,
        "last_run_at": case.last_run_at,
        "last_run_passed": case.last_run_passed,
        "last_run_result": case.last_run_result,
    }


def _validate_case_fields(
    name: str | None,
    input_data: dict[str, Any] | None,
    expected_output: dict[str, Any] | None,
) -> None:
    if name is not None and not name.strip():
        raise ValueError("Test case name cannot be empty")
    if input_data is not None and not isinstance(input_data, dict):
        raise ValueError("input_data must be an object")
    if expected_output is not None and not isinstance(expected_output, dict):
        raise ValueError("expected_output must be an object")


async def list_test_cases(db: AsyncSession, workflow_id: int) -> list[WorkflowTestCase]:
    rows = (
        await db.execute(
            select(WorkflowTestCase)
            .where(WorkflowTestCase.workflow_id == workflow_id)
            .order_by(WorkflowTestCase.created_at.asc().nullsfirst(), WorkflowTestCase.id.asc())
        )
    ).scalars().all()
    return list(rows)


async def get_test_case(db: AsyncSession, workflow_id: int, case_id: int) -> WorkflowTestCase:
    case = (
        await db.execute(
            select(WorkflowTestCase).where(
                WorkflowTestCase.id == case_id,
                WorkflowTestCase.workflow_id == workflow_id,
            )
        )
    ).scalar_one_or_none()
    if case is None:
        raise ValueError("Test case not found")
    return case


async def create_test_case(
    db: AsyncSession,
    workflow_id: int,
    *,
    name: str,
    description: str = "",
    input_data: dict[str, Any] | None = None,
    expected_output: dict[str, Any] | None = None,
    enabled: bool = True,
    created_by: int | None = None,
    tenant_id: int | None = None,
) -> WorkflowTestCase:
    _validate_case_fields(name, input_data, expected_output)
    case = WorkflowTestCase(
        workflow_id=workflow_id,
        tenant_id=tenant_id,
        name=name.strip(),
        description=description or "",
        input_data=dict(input_data or {}),
        expected_output=dict(expected_output or {}),
        enabled=bool(enabled),
        created_by=created_by,
    )
    db.add(case)
    await db.commit()
    await db.refresh(case)
    return case


async def update_test_case(
    db: AsyncSession,
    workflow_id: int,
    case_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    input_data: dict[str, Any] | None = None,
    expected_output: dict[str, Any] | None = None,
    enabled: bool | None = None,
) -> WorkflowTestCase:
    _validate_case_fields(name, input_data, expected_output)
    case = await get_test_case(db, workflow_id, case_id)
    if name is not None:
        case.name = name.strip()
    if description is not None:
        case.description = description
    if input_data is not None:
        case.input_data = dict(input_data)
    if expected_output is not None:
        case.expected_output = dict(expected_output)
    if enabled is not None:
        case.enabled = bool(enabled)
    await db.commit()
    await db.refresh(case)
    return case


async def delete_test_case(db: AsyncSession, workflow_id: int, case_id: int) -> None:
    case = await get_test_case(db, workflow_id, case_id)
    await db.delete(case)
    await db.commit()


async def run_test_case(
    db: AsyncSession,
    workflow_id: int,
    case: WorkflowTestCase,
) -> dict[str, Any]:
    """Run one saved case through the dry-run simulation and record the result."""
    report = await dry_run_workflow(db, workflow_id, case.input_data or {})
    mismatches = _compare_expected(
        case.expected_output or {}, report.get("final_context") or {}
    )
    errors = list(report.get("errors") or [])
    for mismatch in mismatches:
        if mismatch.get("missing"):
            errors.append(f"Expected output '{mismatch['path']}' is missing")
        else:
            errors.append(
                f"Expected output '{mismatch['path']}' = {mismatch['expected']!r}, "
                f"got {mismatch['actual']!r}"
            )
    passed = bool(report.get("valid")) and not mismatches
    result = {
        "test_case_id": case.id,
        "name": case.name,
        "passed": passed,
        "errors": errors,
        "mismatches": mismatches,
        "warnings": list(report.get("warnings") or []),
        "final_context": report.get("final_context") or {},
        "steps": [
            {
                "step_id": step.get("step_id"),
                "title": step.get("title"),
                "step_type": step.get("step_type"),
                "status": step.get("status"),
            }
            for step in report.get("steps") or []
        ],
        "at": datetime.now(UTC).isoformat(),
    }
    case.last_run_at = datetime.now(UTC)
    case.last_run_passed = passed
    case.last_run_result = result
    await db.commit()
    await db.refresh(case)
    return result


async def run_test_case_by_id(
    db: AsyncSession, workflow_id: int, case_id: int
) -> dict[str, Any]:
    case = await get_test_case(db, workflow_id, case_id)
    return await run_test_case(db, workflow_id, case)


async def run_all_test_cases(db: AsyncSession, workflow_id: int) -> dict[str, Any]:
    cases = await list_test_cases(db, workflow_id)
    results = []
    skipped = 0
    for case in cases:
        if not case.enabled:
            skipped += 1
            continue
        results.append(await run_test_case(db, workflow_id, case))
    passed = sum(1 for item in results if item["passed"])
    failed = len(results) - passed
    return {
        "workflow_id": workflow_id,
        "total": len(cases),
        "run": len(results),
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "results": results,
    }
