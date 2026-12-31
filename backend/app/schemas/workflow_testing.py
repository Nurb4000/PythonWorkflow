"""Request and response schemas for workflow debug mode and test cases."""
from typing import Any

from pydantic import BaseModel, Field


class DebugStartRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)
    start_step_id: int | None = None
    breakpoints_before: list[int] = Field(default_factory=list)
    breakpoints_after: list[int] = Field(default_factory=list)


class DebugStepRequest(BaseModel):
    context_patch: dict[str, Any] = Field(default_factory=dict)


class TestCaseCreate(BaseModel):
    name: str
    description: str = ""
    input_data: dict[str, Any] = Field(default_factory=dict)
    expected_output: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class TestCaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    input_data: dict[str, Any] | None = None
    expected_output: dict[str, Any] | None = None
    enabled: bool | None = None
