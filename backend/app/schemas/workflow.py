"""
Pydantic schemas for request/response validation
"""
import json
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# L4: Centralized status enums to replace hardcoded strings
class WorkflowRunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepInstanceStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CLOSED = "closed"


# FG4: Max payload size for workflow run input (1 MB)
MAX_RUN_INPUT_BYTES = 1_000_000


# Step Schemas
class StepCreate(BaseModel):
    step_type: str
    definition: Dict[str, Any]
    position: int = 0
    condition_expr: str = ""
    is_enabled: bool = True


class StepResponse(BaseModel):
    id: int
    workflow_id: int
    step_type: str
    definition: Dict[str, Any]
    position: int
    condition_expr: str
    is_enabled: bool
    created_at: datetime

    class Config:
        from_attributes = True


# Workflow Schemas
class WorkflowCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    steps: List[Dict[str, Any]] = []
    config: Dict[str, Any] = {}
    allowed_group_ids: List[int] = []
    portal_icon: str = ""
    portal_order: int = 0
    portal_visible: bool = True
    show_in_portal: bool = True
    entry_form_id: Optional[int] = None  # P3.3: form to show before triggering
    owner_user_id: Optional[int] = None  # A3: explicit owner
    tags: List[str] = []  # A3: freeform tags


class WorkflowUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
    is_published: Optional[bool] = None
    environment: Optional[str] = None
    steps: Optional[List[Dict[str, Any]]] = None
    config: Optional[Dict[str, Any]] = None
    portal_icon: Optional[str] = None
    portal_order: Optional[int] = None
    portal_visible: Optional[bool] = None
    show_in_portal: Optional[bool] = None
    portal_link_url: Optional[str] = None
    entry_form_id: Optional[int] = None  # P3.3
    service_id: Optional[int] = None  # SERVICE_MANAGEMENT_PLAN Phase 1.4
    manual_version_increment: bool = False  # P7: Manual version bump
    version_label: Optional[str] = None  # §2.4: optional annotation captured in the version snapshot
    owner_user_id: Optional[int] = None  # A3: explicit owner
    tags: Optional[List[str]] = None  # A3: freeform tags
    is_deprecated: Optional[bool] = None  # E1: deprecation
    suggested_replacement_id: Optional[int] = None  # E1


class WorkflowResponse(BaseModel):
    id: int
    name: str
    description: str
    version: int
    is_active: bool
    config: Dict[str, Any] = {}
    steps: List[StepResponse] = []
    portal_icon: str = ""
    portal_order: int = 0
    portal_visible: bool = True
    show_in_portal: bool = True
    entry_form_id: Optional[int] = None  # P3.3
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class WorkflowListResponse(BaseModel):
    id: int
    name: str
    description: str
    is_active: bool
    steps_count: int
    runs_count: int
    created_at: datetime

    class Config:
        from_attributes = True


# Workflow Run Schemas
class WorkflowRunCreate(BaseModel):
    input_data: Optional[Dict[str, Any]] = {}
    triggered_by: str = "manual"
    # Engine items 6/9: id of the authenticated user who triggered this run.
    # Server endpoints set it from the authenticated user; engine stores it in
    # WorkflowRun.custom_data so executors can enforce per-user permissions.
    triggered_by_user_id: Optional[int] = None
    timeout_seconds: int = 0  # 0 means no timeout
    max_retries: int = 0  # Maximum retries per step
    failure_hooks: List[Dict[str, Any]] = []  # List of failure hook configurations
    retry_policy: Optional[Dict[str, Any]] = None  # Run-level automatic retry override
    priority: Optional[int] = None  # SERVICE_MANAGEMENT_PLAN Phase 3
    service_id: Optional[int] = None  # SERVICE_MANAGEMENT_PLAN Phase 4

    def __init__(self, **data):
        super().__init__(**data)
        # FG4: Validate input payload size
        if self.input_data:
            payload_size = len(json.dumps(self.input_data))
            if payload_size > MAX_RUN_INPUT_BYTES:
                raise ValueError(
                    f"input_data exceeds {MAX_RUN_INPUT_BYTES} bytes "
                    f"(actual: {payload_size})"
                )


class WorkflowRunResponse(BaseModel):
    id: int
    workflow_id: Optional[int] = None
    workflow_name: Optional[str] = None
    status: str
    triggered_by: str
    input_data: Dict[str, Any]
    output_data: Dict[str, Any]
    error_message: str
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    timeout_seconds: int = 0
    max_retries: int = 0
    retry_count: int = 0
    failure_hooks: List[Dict[str, Any]] = []
    created_at: datetime

    class Config:
        from_attributes = True


class WorkflowRunsListResponse(BaseModel):
    items: List[WorkflowRunResponse]
    total: int
    page: int
    page_size: int
    pages: int


class StepInstanceResponse(BaseModel):
    id: int
    workflow_run_id: int
    step_id: Optional[int] = None
    status: str
    step_type: str = ""
    title: str = ""
    description: str = ""
    input_data: Dict[str, Any]
    output_data: Dict[str, Any]
    error_message: str
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    duration_seconds: Optional[float] = None
    position: int = 0
    retry_count: int = 0
    max_retries: int = 0
    last_error: str = ""
    route_taken: List[int] = []
    custom_data: Dict[str, Any] = {}

    class Config:
        from_attributes = True


# Schedule Schemas
class ScheduleCreate(BaseModel):
    cron_expression: str
    is_enabled: bool = True


class ScheduleResponse(BaseModel):
    id: int
    workflow_id: int
    cron_expression: str
    is_enabled: bool
    last_run_at: Optional[datetime]
    next_run_at: Optional[datetime]
    created_at: datetime

    class Config:
        from_attributes = True


# Admin/Report Schemas
class RunStatsResponse(BaseModel):
    total_runs: int
    completed_runs: int
    failed_runs: int
    average_duration_seconds: float
    last_run_at: Optional[datetime]


class AuditLogEntry(BaseModel):
    timestamp: datetime
    action: str
    user: str
    details: Dict[str, Any]


# Task Schemas
class TaskCreate(BaseModel):
    workflow_run_id: Optional[int] = None
    step_id: Optional[int] = None
    title: str
    description: Optional[str] = ""
    assigned_to_user_id: Optional[int] = None
    assigned_group_id: Optional[int] = None
    form_id: Optional[int] = None
    task_data: Dict[str, Any] = {}


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    assigned_to_user_id: Optional[int] = None
    assigned_group_id: Optional[int] = None
    form_id: Optional[int] = None
    task_data: Optional[Dict[str, Any]] = None
    result_data: Optional[Dict[str, Any]] = None


class TaskResponse(BaseModel):
    id: int
    workflow_run_id: Optional[int]
    step_id: Optional[int]
    title: str
    description: str
    status: str
    assigned_to_user_id: Optional[int]
    assigned_group_id: Optional[int]
    form_id: Optional[int]
    task_data: Dict[str, Any]
    result_data: Dict[str, Any]
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    closed_at: Optional[datetime]

    class Config:
        from_attributes = True
