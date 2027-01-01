"""
User authentication and authorization models
"""
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Table,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base

# Association tables for many-to-many relationships
user_groups = Table(
    'user_groups',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id'), primary_key=True),
    Column('group_id', Integer, ForeignKey('groups.id'), primary_key=True)
)

workflow_permissions = Table(
    'workflow_permissions',
    Base.metadata,
    Column('workflow_id', Integer, ForeignKey('workflows.id'), primary_key=True),
    Column('group_id', Integer, ForeignKey('groups.id'), primary_key=True)
)

kb_article_permissions = Table(
    'kb_article_permissions',
    Base.metadata,
    Column('article_id', Integer, ForeignKey('knowledge_base_articles.id'), primary_key=True),
    Column('group_id', Integer, ForeignKey('groups.id'), primary_key=True)
)

# Many-to-many: a user may belong to multiple tenants (Feature-Plan §3.1 extension).
# User.tenant_id remains the single "default/primary" tenant (assigned at creation);
# this table records *additional* tenants a user can switch into. Membership for
# scoping = {user.tenant_id} UNION {tenant_ids in this table}, so existing users are
# implicitly members of their default tenant without a backfill.
user_tenants = Table(
    'user_tenants',
    Base.metadata,
    Column('user_id', Integer, ForeignKey('users.id'), primary_key=True),
    Column('tenant_id', Integer, ForeignKey('tenants.id'), primary_key=True),
    Column('is_admin', Boolean, default=False, nullable=False),  # tenant-level admin flag (future)
    ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(255))
    role = Column(String(20), nullable=False, default="user")  # Primary role (admin, developer, cmdb_manager, staff, user) — kept for backward compat
    roles = Column(JSON, default=list)  # Multiple roles per user (e.g., ["user", "developer"])
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    mfa_enabled = Column(Boolean, default=False)
    # T3.3: TOTP secret (base32) and the last accepted time-step counter
    # (prevents replay of the same 6-digit code within its validity window).
    mfa_secret = Column(String(64), nullable=True)
    mfa_last_used_counter = Column(Integer, nullable=True)
    # T3.4: OIDC subject ("sub") bound to this account on first SSO login.
    oidc_subject = Column(String(255), nullable=True, index=True)
    # T3.4: SAML NameID bound to this account on first SAML SSO login.
    saml_subject = Column(String(255), nullable=True, index=True)
    ldap_dn = Column(String(500))  # For LDAP integration
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_login = Column(DateTime(timezone=True))
    # Timestamp of the most recent password change. Access tokens issued before
    # this instant are treated as revoked on password change (findings #2).
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    custom_data = Column(JSON, default=dict)  # Custom field extensions
    # Multi-tenancy (§3.1): the tenant this user belongs to. All tenant-owned rows
    # are scoped to this id; it is the single resolution point for query isolation.
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)

    # Relationships (defined after all models are loaded)
    groups = relationship("Group", secondary=user_groups, back_populates="users")
    audit_logs = relationship("AuditLog", back_populates="user")
    tenant = relationship("Tenant", back_populates="users")  # default/primary tenant
    tenants = relationship(
        "Tenant",
        secondary=user_tenants,
        back_populates="users",
    )  # all tenants the user is a member of (default + additional)


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(String(500))
    group_type = Column(String(50), default="internal")  # internal, ldap, custom
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    custom_data = Column(JSON, default=dict)  # Custom field extensions
    # Multi-tenancy (§3.1): groups are tenant-local so group->workflow permission
    # grants cannot cross tenants; group-based access is then automatically scoped.
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)

    # Relationships
    users = relationship("User", secondary=user_groups, back_populates="groups")
    workflows = relationship("Workflow", secondary=workflow_permissions, back_populates="allowed_groups")
    tenant = relationship("Tenant", back_populates="groups")





class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String(100), nullable=False)  # login, create_workflow, run_workflow, etc.
    resource_type = Column(String(50))  # workflow, user, schedule, etc.
    resource_id = Column(Integer)
    details = Column(String(1000))
    ip_address = Column(String(45))
    user_agent = Column(String(500))
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    user = relationship("User", back_populates="audit_logs")


class APIToken(Base):
    __tablename__ = "api_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(100), nullable=False)
    token_hash = Column(String(255), nullable=False, unique=True)
    # Deterministic HMAC-SHA256 index of the plaintext token (see
    # auth_service.refresh_token_index). Enables O(log n) indexed lookup for
    # verification instead of scanning every active token with bcrypt (findings #4).
    # Nullable: tokens created before this column existed have no index and must be
    # re-issued (their plaintext is unrecoverable from the bcrypt hash).
    token_index = Column(String(64), index=True, nullable=True)
    permissions = Column(String(500))  # JSON string of allowed actions
    # Optional workflow scope: comma-separated workflow ids this token may
    # trigger (empty/NULL = any workflow the token owner can access).
    workflow_ids = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    expires_at = Column(DateTime(timezone=True))
    last_used_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    user = relationship("User")


class TokenRevocation(Base):
    """Server-side revocation blocklist for JWT access tokens.

    Stateless JWTs can't be un-issued, so a logged-out (or rotated) token's
    ``jti`` is recorded here and rejected by ``auth_service.verify_token`` until
    the token's ``exp`` passes. Mirrors the DB-backed approach used by
    :class:`APIToken`; no external cache/Redis dependency.
    """

    __tablename__ = "token_revocations"

    id = Column(Integer, primary_key=True)
    jti = Column(String(64), nullable=False, unique=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reason = Column(String(255), nullable=True)
    revoked_at = Column(DateTime(timezone=True), server_default=func.now())


class RefreshToken(Base):
    """Server-side refresh token (feature gap #1b).

    Opaque, bcrypt-hashed, DB-backed like :class:`APIToken` — the plaintext is
    handed to the client once and never stored. Each successful rotation issues a
    successor that links back via ``previous_token_index``; because every token is
    single-use by construction, replaying a presented token (detected by an active
    successor) is treated as a leak and revokes the whole chain. ``is_active`` is
    only cleared by explicit logout/revocation, never by rotation itself.
    """

    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Deterministic HMAC-SHA256 of the plaintext token. bcrypt() is salted and
    # non-deterministic, so this column is what lets us look a presented token up
    # by value and link a rotated token to its successor (leak/replay detection).
    token_index = Column(String(64), nullable=False, unique=True, index=True)
    # bcrypt hash of the plaintext, used only to verify a presented token.
    token_hash = Column(String(255), nullable=True)
    # token_index of the token this one was rotated from (null for the first in
    # a chain). An active successor here means the parent was replayed -> leak.
    previous_token_index = Column(String(64), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    last_used_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")
