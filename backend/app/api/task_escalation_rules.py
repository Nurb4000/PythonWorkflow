# ruff: noqa: B008
"""API endpoints for task escalation rules (admin/developer)."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.schemas.task_escalation import EscalationRuleCreate, EscalationRuleUpdate
from app.services import task_escalation_service as service

router = APIRouter()


@router.get("/escalation-rules")
async def list_escalation_rules(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    rules = await service.list_rules(db, current_user.tenant_id)
    return paginate_sequence([service.rule_response(r) for r in rules], page, page_size)


@router.post("/escalation-rules")
async def create_escalation_rule(
    payload: EscalationRuleCreate,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    try:
        rule = await service.create_rule(
            db,
            tenant_id=current_user.tenant_id,
            name=payload.name,
            description=payload.description,
            enabled=payload.enabled,
            workflow_id=payload.workflow_id,
            trigger_type=payload.trigger_type,
            offset_minutes=payload.offset_minutes,
            fallback_hours=payload.fallback_hours,
            action=payload.action,
            target_user_id=payload.target_user_id,
            target_group_id=payload.target_group_id,
            message=payload.message,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Escalation rule created", "rule": service.rule_response(rule)}


@router.put("/escalation-rules/{rule_id}")
async def update_escalation_rule(
    rule_id: int,
    payload: EscalationRuleUpdate,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    fields = payload.model_dump(exclude_unset=True)
    try:
        rule = await service.update_rule(
            db, rule_id, tenant_id=current_user.tenant_id, **fields
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return {"message": "Escalation rule updated", "rule": service.rule_response(rule)}


@router.delete("/escalation-rules/{rule_id}")
async def delete_escalation_rule(
    rule_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    try:
        await service.delete_rule(db, rule_id, current_user.tenant_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"message": "Escalation rule deleted"}
