# ruff: noqa: B008
"""API endpoints for workflow debug mode and workflow test cases."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user, user_can_access_workflow
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.models.schemas import Workflow
from app.schemas.workflow_testing import (
    DebugStartRequest,
    DebugStepRequest,
    TestCaseCreate,
    TestCaseUpdate,
)
from app.services import workflow_debug as debug_service
from app.services import workflow_test_cases as case_service

router = APIRouter()


async def _require_access(db: AsyncSession, user: User, workflow_id: int) -> Workflow:
    wf = (
        await db.execute(
            select(Workflow)
            .options(selectinload(Workflow.steps))
            .where(Workflow.id == workflow_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await user_can_access_workflow(db, user, workflow_id):
        raise HTTPException(status_code=403, detail="You do not have permission to access this workflow")
    return wf


# --- Debug mode ------------------------------------------------------------

@router.post("/{workflow_id}/debug/sessions")
async def start_debug_session(
    workflow_id: int,
    payload: DebugStartRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    payload = payload or DebugStartRequest()
    wf = await _require_access(db, current_user, workflow_id)
    try:
        session = await debug_service.start_debug_session(
            db,
            workflow_id,
            payload.input_data,
            start_step_id=payload.start_step_id,
            breakpoints_before=payload.breakpoints_before,
            breakpoints_after=payload.breakpoints_after,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return debug_service.session_response(session, sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id)))


@router.get("/{workflow_id}/debug/sessions/{session_id}")
async def get_debug_session(
    workflow_id: int,
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wf = await _require_access(db, current_user, workflow_id)
    try:
        session = await debug_service.get_debug_session(db, workflow_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return debug_service.session_response(session, sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id)))


@router.post("/{workflow_id}/debug/sessions/{session_id}/step")
async def step_debug_session(
    workflow_id: int,
    session_id: int,
    payload: DebugStepRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    payload = payload or DebugStepRequest()
    wf = await _require_access(db, current_user, workflow_id)
    try:
        session = await debug_service.step_debug_session(
            db, workflow_id, session_id, payload.context_patch
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return debug_service.session_response(session, sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id)))


@router.post("/{workflow_id}/debug/sessions/{session_id}/continue")
async def continue_debug_session(
    workflow_id: int,
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wf = await _require_access(db, current_user, workflow_id)
    try:
        session = await debug_service.continue_debug_session(db, workflow_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return debug_service.session_response(session, sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id)))


@router.post("/{workflow_id}/debug/sessions/{session_id}/stop")
async def stop_debug_session(
    workflow_id: int,
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wf = await _require_access(db, current_user, workflow_id)
    try:
        session = await debug_service.stop_debug_session(db, workflow_id, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return debug_service.session_response(session, sorted(wf.steps or [], key=lambda s: (s.position or 0, s.id)))


# --- Test cases ------------------------------------------------------------

@router.get("/{workflow_id}/test-cases")
async def list_test_cases(
    workflow_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_access(db, current_user, workflow_id)
    cases = await case_service.list_test_cases(db, workflow_id)
    return paginate_sequence([case_service.case_response(c) for c in cases], page, page_size)


@router.post("/{workflow_id}/test-cases")
async def create_test_case(
    workflow_id: int,
    payload: TestCaseCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wf = await _require_access(db, current_user, workflow_id)
    try:
        case = await case_service.create_test_case(
            db,
            workflow_id,
            name=payload.name,
            description=payload.description,
            input_data=payload.input_data,
            expected_output=payload.expected_output,
            enabled=payload.enabled,
            created_by=current_user.id,
            tenant_id=wf.tenant_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Test case created", "test_case": case_service.case_response(case)}


@router.put("/{workflow_id}/test-cases/{case_id}")
async def update_test_case(
    workflow_id: int,
    case_id: int,
    payload: TestCaseUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_access(db, current_user, workflow_id)
    try:
        case = await case_service.update_test_case(
            db,
            workflow_id,
            case_id,
            name=payload.name,
            description=payload.description,
            input_data=payload.input_data,
            expected_output=payload.expected_output,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return {"message": "Test case updated", "test_case": case_service.case_response(case)}


@router.delete("/{workflow_id}/test-cases/{case_id}")
async def delete_test_case(
    workflow_id: int,
    case_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_access(db, current_user, workflow_id)
    try:
        await case_service.delete_test_case(db, workflow_id, case_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"message": "Test case deleted"}


@router.post("/{workflow_id}/test-cases/run")
async def run_all_test_cases(
    workflow_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_access(db, current_user, workflow_id)
    return await case_service.run_all_test_cases(db, workflow_id)


@router.post("/{workflow_id}/test-cases/{case_id}/run")
async def run_test_case(
    workflow_id: int,
    case_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_access(db, current_user, workflow_id)
    try:
        return await case_service.run_test_case_by_id(db, workflow_id, case_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
