"""Credentials vault model — named, tenant-scoped secrets for outbound steps."""
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)

from app.core.database import Base


class Credential(Base):
    """A named outbound credential stored encrypted at rest.

    Workflow steps reference a credential by name only (``credential_name``),
    so the secret never enters workflow definitions, exports, marketplace items
    or version snapshots. The encrypted value is decrypted only when an API call
    step runs, inside the owning tenant.
    """

    __tablename__ = "credentials"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_credentials_tenant_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False, index=True)
    description = Column(Text, nullable=False, default="")
    auth_type = Column(String(30), nullable=False, default="bearer")  # bearer, basic, api_key, oauth2
    username = Column(String(255), nullable=False, default="")  # for basic auth
    header_name = Column(String(100), nullable=False, default="")  # for api_key auth
    token_url = Column(String(500), nullable=False, default="")  # for oauth2 auth
    client_id = Column(String(255), nullable=False, default="")  # for oauth2 auth
    scope = Column(String(500), nullable=False, default="")  # for oauth2 auth
    secret_encrypted = Column(Text, nullable=False)
    access_token_encrypted = Column(Text, nullable=True)
    access_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_rotated_at = Column(DateTime(timezone=True), nullable=True)
