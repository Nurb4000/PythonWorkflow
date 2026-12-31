"""
Service Management models — Phase 1 of SERVICE_MANAGEMENT_PLAN
"""
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    name = Column(String(255), unique=True, nullable=False)
    key = Column(String(255), unique=True, nullable=False, index=True)
    icon = Column(String(10), default="", server_default="")
    description = Column(Text, default="")
    sort_order = Column(Integer, default=0, server_default="0")
    is_active = Column(Boolean, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    services = relationship("Service", back_populates="category")


class Service(Base):
    __tablename__ = "services"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    name = Column(String(255), unique=True, nullable=False, index=True)
    key = Column(String(255), unique=True, nullable=False, index=True)
    description = Column(Text, default="")
    icon = Column(String(10), default="", server_default="")
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    support_group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    is_active = Column(Boolean, default=True, server_default=text("true"))
    sort_order = Column(Integer, default=0, server_default="0")
    custom_data = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    category = relationship("Category", back_populates="services")
    owner = relationship("User")
    support_group = relationship("Group", foreign_keys=[support_group_id])
    workflows = relationship("Workflow", back_populates="service")
    kb_articles = relationship("KnowledgeBaseArticle", back_populates="service")


class KnowledgeBaseArticle(Base):
    """User-facing help articles linked to services (Phase 6)."""
    __tablename__ = "knowledge_base_articles"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    title = Column(String(255), nullable=False, index=True)
    slug = Column(String(255), unique=True, nullable=False, index=True)
    content = Column(Text, default="")
    service_id = Column(Integer, ForeignKey("services.id"), nullable=True)
    is_published = Column(Boolean, default=True, server_default=text("true"))
    is_featured = Column(Boolean, default=False, server_default=text("false"))
    display_order = Column(Integer, default=0, server_default="0")
    sort_order = Column(Integer, default=0, server_default="0")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    service = relationship("Service", back_populates="kb_articles")
    author = relationship("User", foreign_keys=[created_by])
    revisions = relationship(
        "KnowledgeBaseArticleRevision",
        back_populates="article",
        cascade="all, delete-orphan",
    )
    comments = relationship(
        "KnowledgeBaseArticleComment",
        back_populates="article",
        cascade="all, delete-orphan",
    )
    ratings = relationship(
        "KnowledgeBaseArticleRating",
        back_populates="article",
        cascade="all, delete-orphan",
    )


class KnowledgeBaseArticleRevision(Base):
    """Immutable snapshot of a KB article captured on every content change (version history)."""

    __tablename__ = "knowledge_base_article_revisions"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    article_id = Column(
        Integer, ForeignKey("knowledge_base_articles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number = Column(Integer, nullable=False)
    title = Column(String(255), nullable=False)
    slug = Column(String(255), nullable=False)
    content = Column(Text, default="")
    service_id = Column(Integer, ForeignKey("services.id"), nullable=True)
    is_published = Column(Boolean, default=True)
    is_featured = Column(Boolean, default=False)
    display_order = Column(Integer, default=0)
    sort_order = Column(Integer, default=0)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    change_note = Column(String(1000), default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    article = relationship("KnowledgeBaseArticle", back_populates="revisions")
    author = relationship("User", foreign_keys=[created_by])


class KnowledgeBaseArticleComment(Base):
    """Reader/editor comments attached to a KB article."""

    __tablename__ = "knowledge_base_article_comments"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    article_id = Column(
        Integer, ForeignKey("knowledge_base_articles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    body = Column(Text, nullable=False)
    is_approved = Column(Boolean, default=True, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    article = relationship("KnowledgeBaseArticle", back_populates="comments")
    author = relationship("User")


class KnowledgeBaseArticleRating(Base):
    """Reader helpful/unhelpful rating for a KB article (one per user per article)."""

    __tablename__ = "knowledge_base_article_ratings"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), index=True)
    article_id = Column(
        Integer, ForeignKey("knowledge_base_articles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    helpful = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("article_id", "user_id", name="uk_kb_rating_article_user"),
    )

    article = relationship("KnowledgeBaseArticle", back_populates="ratings")
