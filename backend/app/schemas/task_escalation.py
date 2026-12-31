"""Request schemas for task escalation rules."""
from typing import Any

from pydantic import BaseModel


class EscalationRuleCreate(BaseModel):
    name: str
    description: str = ""
    enabled: bool = True
    workflow_id: int | None = None
    trigger_type: str = "before_due"
    offset_minutes: int = 0
    fallback_hours: int | None = None
    action: str = "remind"
    target_user_id: int | None = None
    target_group_id: int | None = None
    message: str = ""


class EscalationRuleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    enabled: bool | None = None
    workflow_id: int | None = None
    trigger_type: str | None = None
    offset_minutes: int | None = None
    fallback_hours: int | None = None
    action: str | None = None
    target_user_id: int | None = None
    target_group_id: int | None = None
    message: str | None = None


class EscalationRuleResponse(BaseModel):
    id: int
    tenant_id: int | None = None
    workflow_id: int | None = None
    name: str
    description: str = ""
    enabled: bool = True
    trigger_type: str
    offset_minutes: int
    fallback_hours: int | None = None
    action: str
    target_user_id: int | None = None
    target_group_id: int | None = None
    message: str = ""
    created_at: Any = None
    updated_at: Any = None
