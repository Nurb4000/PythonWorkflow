"""Workflow test cases and step-by-step debug sessions.

A test case stores a sample input set and expected outputs for one workflow so
designers can run it as a regression check after edits. A debug session stores
the cursor, pinned input and step context of a simulated step-by-step run.
"""
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import relationship

from app.core.database import Base


class WorkflowTestCase(Base):
    __tablename__ = "workflow_test_cases"
    __table_args__ = (
        Index("idx_workflow_test_cases_workflow", "workflow_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    workflow_id = Column(Integer, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(200), nullable=False, server_default="")
    description = Column(Text, nullable=False, default="", server_default="")
    input_data = Column(JSON, nullable=False, default=dict, server_default="{}")
    expected_output = Column(JSON, nullable=False, default=dict, server_default="{}")
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    last_run_passed = Column(Boolean, nullable=True)
    last_run_result = Column(JSON, nullable=True)

    workflow = relationship("Workflow")


class WorkflowDebugSession(Base):
    __tablename__ = "workflow_debug_sessions"
    __table_args__ = (
        Index("idx_workflow_debug_sessions_workflow", "workflow_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    workflow_id = Column(Integer, ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    status = Column(String(20), nullable=False, default="paused", server_default="paused")
    start_step_id = Column(Integer, nullable=True)
    input_data = Column(JSON, nullable=False, default=dict, server_default="{}")
    state = Column(JSON, nullable=False, default=dict, server_default="{}")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workflow = relationship("Workflow")
