"""Reusable workflow email templates and named recipient groups."""
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)

from app.core.database import Base


class EmailTemplate(Base):
    """A reusable subject/body template for email workflow steps."""

    __tablename__ = "email_templates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_email_templates_tenant_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(
        Integer, ForeignKey("tenants.id"), nullable=False, index=True
    )
    name = Column(String(200), nullable=False, index=True)
    description = Column(Text, default="")
    subject = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    is_active = Column(Boolean, default=True, server_default=text("true"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RecipientGroup(Base):
    """A named list of email addresses usable by workflow email steps."""

    __tablename__ = "recipient_groups"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_recipient_groups_tenant_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(
        Integer, ForeignKey("tenants.id"), nullable=False, index=True
    )
    name = Column(String(200), nullable=False, index=True)
    description = Column(Text, default="")
    emails = Column(Text, nullable=False, default="")
    is_active = Column(Boolean, default=True, server_default=text("true"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
