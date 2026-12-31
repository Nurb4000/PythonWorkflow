"""Task escalation rules.

Admin-managed rules that the scheduler applies to active human tasks:
reminder before the deadline, auto-reassign, escalate to a manager, and
auto-approve or auto-deny when the deadline expires.
"""
from sqlalchemy import (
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


class TaskEscalationRule(Base):
    __tablename__ = "task_escalation_rules"
    __table_args__ = (
        Index("idx_task_escalation_rules_tenant", "tenant_id", "enabled"),
        Index("idx_task_escalation_rules_workflow", "workflow_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    workflow_id = Column(Integer, ForeignKey("workflows.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(200), nullable=False, server_default="")
    description = Column(Text, nullable=False, default="", server_default="")
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    # before_due: fire offset_minutes before the due time
    # on_due: fire at due time + offset_minutes
    # after_due: fire offset_minutes after the due time
    trigger_type = Column(String(30), nullable=False, default="before_due", server_default="before_due")
    offset_minutes = Column(Integer, nullable=False, default=0, server_default="0")
    # Optional deadline when a task has no OLA closure target/expires_at.
    fallback_hours = Column(Integer, nullable=True)
    # remind, reassign, escalate_manager, auto_approve, auto_deny
    action = Column(String(30), nullable=False, default="remind", server_default="remind")
    target_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    target_group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    message = Column(Text, nullable=False, default="", server_default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    workflow = relationship("Workflow")
    target_user = relationship("User", foreign_keys=[target_user_id])
    target_group = relationship("Group", foreign_keys=[target_group_id])
