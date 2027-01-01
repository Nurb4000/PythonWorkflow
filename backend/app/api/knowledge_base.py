"""
API endpoints for knowledge base and templates
"""
import re
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_admin, get_current_user, has_role
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import Group, User, kb_article_permissions
from app.models.services import (
    KnowledgeBaseArticle,
    KnowledgeBaseArticleComment,
    KnowledgeBaseArticleRating,
    KnowledgeBaseArticleRevision,
    Service,
)
from app.services.template_service import template_service
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

router = APIRouter()


@router.get("/knowledge-base")
async def get_knowledge_base():
    """Get available knowledge base content"""
    return {
        "templates": template_service.get_templates(),
        "template_count": len(template_service.get_templates())
    }


@router.get("/templates")
async def list_templates(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
):
    """List all available templates"""
    templates = template_service.get_templates()
    return paginate_sequence([
        {
            "name": t.get("name"),
            "description": t.get("description", ""),
            "steps_count": len(t.get("steps", []))
        }
        for t in templates
    ], page, page_size)


@router.get("/templates/{template_name}")
async def get_template(template_name: str):
    """Get a specific template"""
    template = template_service.get_template(template_name)
    if not template:
        raise HTTPException(status_code=404, detail=f"Template '{template_name}' not found")
    return template


@router.post("/templates/{template_name}/create")
async def create_from_template(
    template_name: str,
    customizations: Optional[dict] = None,
    db: AsyncSession = Depends(get_db)
):
    """Create a workflow from a template"""
    try:
        workflow = await template_service.create_from_template(db, template_name, customizations)
        return {
            "id": workflow.id,
            "name": workflow.name,
            "message": f"Workflow created from template '{template_name}'"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create workflow: {str(e)}")


@router.post("/workflows/{workflow_id}/save-template")
async def save_as_template(
    workflow_id: int,
    template_name: str,
    db: AsyncSession = Depends(get_db)
):
    """Save a workflow as a template"""
    try:
        success = await template_service.save_template(db, workflow_id, template_name)
        if not success:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return {"message": f"Template '{template_name}' saved successfully"}
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/step-templates")
async def list_step_templates(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
):
    """P5.4: List all available step templates."""
    step_templates = template_service.get_step_templates()
    return paginate_sequence([
        {
            "step_type": t["step_type"],
            "title": t["title"],
            "definition": t["definition"],
            "template_name": t["template_name"],
        }
        for t in step_templates
    ], page, page_size)


@router.get("/step-templates/{step_type}")
async def get_step_template(step_type: str):
    """P5.4: Get a specific step template by type."""
    template = template_service.get_step_template(step_type)
    if not template:
        raise HTTPException(status_code=404, detail=f"Step template '{step_type}' not found")
    return template


# ------------------------------------------------------------------
# Knowledge Base Articles (SERVICE_MANAGEMENT_PLAN Phase 6)
# ------------------------------------------------------------------

def _slugify(text: str) -> str:
    slug = re.sub(r'[^\w\s-]', '', text.lower()).strip().replace(' ', '-').replace('_', '-')
    return slug or 'article'


def _kb_article_to_dict(article: KnowledgeBaseArticle, helpful_count: int = 0) -> dict:
    result = {
        "id": article.id,
        "title": article.title,
        "slug": article.slug,
        "content": article.content or "",
        "service_id": article.service_id,
        "is_published": article.is_published,
        "is_featured": getattr(article, 'is_featured', False),
        "display_order": getattr(article, 'display_order', 0),
        "sort_order": article.sort_order or 0,
        "author_id": getattr(article, 'created_by', None),
        "helpful_count": helpful_count,
        "created_at": article.created_at,
        "updated_at": article.updated_at,
    }
    if article.service:
        result["service"] = {
            "id": article.service.id,
            "name": article.service.name,
            "key": article.service.key,
            "icon": article.service.icon or "",
        }
    if hasattr(article, 'allowed_groups') and article.allowed_groups:
        result["allowed_groups"] = [{"id": g.id, "name": g.name} for g in article.allowed_groups]
    else:
        result["allowed_groups"] = []
    return result


async def _load_article_with_groups(db: AsyncSession, article_id: int):
    """Load article with service and allowed groups."""
    stmt = select(KnowledgeBaseArticle).where(
        KnowledgeBaseArticle.id == article_id
    ).options(selectinload(KnowledgeBaseArticle.service))
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()
    if not article:
        return None

    # Load allowed groups
    grp_stmt = select(Group).join(
        kb_article_permissions, kb_article_permissions.c.group_id == Group.id
    ).where(kb_article_permissions.c.article_id == article_id)
    grp_result = await db.execute(grp_stmt)
    article.allowed_groups = grp_result.scalars().all()
    return article


async def _load_helpful_counts(db: AsyncSession, article_ids):
    """Return {article_id: helpful_count} for the given article ids in one query."""
    if not article_ids:
        return {}
    stmt = (
        select(KnowledgeBaseArticleRating.article_id, func.count())
        .where(KnowledgeBaseArticleRating.helpful.is_(True))
        .where(KnowledgeBaseArticleRating.article_id.in_(article_ids))
        .group_by(KnowledgeBaseArticleRating.article_id)
    )
    result = await db.execute(stmt)
    return {article_id: count for article_id, count in result.all()}


async def _load_allowed_groups_map(db: AsyncSession, article_ids):
    """Return {article_id: [Group, ...]} for all articles in one query (N12).

    Replaces per-article group queries (N+1) in the KB admin list and export.
    """
    if not article_ids:
        return {}
    stmt = (
        select(kb_article_permissions.c.article_id, Group)
        .join(Group, Group.id == kb_article_permissions.c.group_id)
        .where(kb_article_permissions.c.article_id.in_(article_ids))
        .order_by(Group.id.asc())
    )
    result = await db.execute(stmt)
    groups_by_article = {}
    for article_id, group in result.all():
        groups_by_article.setdefault(article_id, []).append(group)
    return groups_by_article


def _revision_to_dict(rev: KnowledgeBaseArticleRevision) -> dict:
    return {
        "id": rev.id,
        "article_id": rev.article_id,
        "version_number": rev.version_number,
        "title": rev.title,
        "slug": rev.slug,
        "content": rev.content or "",
        "service_id": rev.service_id,
        "is_published": rev.is_published,
        "is_featured": rev.is_featured,
        "display_order": rev.display_order,
        "sort_order": rev.sort_order,
        "author_id": rev.created_by,
        "change_note": rev.change_note or "",
        "created_at": rev.created_at,
    }


async def _capture_revision(db: AsyncSession, article: KnowledgeBaseArticle, user_id: Optional[int], change_note: str = ""):
    """Snapshot the article's current state as a new version (version history)."""
    version_stmt = select(func.max(KnowledgeBaseArticleRevision.version_number)).where(
        KnowledgeBaseArticleRevision.article_id == article.id
    )
    result = await db.execute(version_stmt)
    next_version = (result.scalar_one() or 0) + 1

    revision = KnowledgeBaseArticleRevision(
        tenant_id=article.tenant_id,
        article_id=article.id,
        version_number=next_version,
        title=article.title,
        slug=article.slug,
        content=article.content or "",
        service_id=article.service_id,
        is_published=article.is_published,
        is_featured=article.is_featured,
        display_order=article.display_order,
        sort_order=article.sort_order,
        created_by=user_id,
        change_note=(change_note or "")[:1000],
    )
    db.add(revision)
    return revision


@router.get("/kb-articles")
async def list_kb_articles(
    service_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List published KB articles. Filter by service or search."""
    stmt = select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.is_published.is_(True))
    stmt = scope_current_tenant(db, stmt, current_user)

    if service_id is not None:
        stmt = stmt.where(KnowledgeBaseArticle.service_id == service_id)

    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            or_(
                KnowledgeBaseArticle.title.ilike(pattern),
                KnowledgeBaseArticle.content.ilike(pattern),
                KnowledgeBaseArticle.slug.ilike(pattern),
            )
        )

    # Non-admin users only see articles visible to their groups
    if not has_role(current_user, "admin"):
        user_group_ids = {g.id for g in current_user.groups}
        # Articles with no group restrictions are visible to all
        # Articles with group restrictions are only visible if user's group matches
        if user_group_ids:
            restricted_stmt = select(kb_article_permissions.c.article_id).where(
                kb_article_permissions.c.group_id.in_(user_group_ids)
            )
            stmt = stmt.where(
                or_(
                    # No group restrictions (not in permissions table)
                    ~KnowledgeBaseArticle.id.in_(select(kb_article_permissions.c.article_id).distinct()),
                    # User's groups have access
                    KnowledgeBaseArticle.id.in_(restricted_stmt)
                )
            )
        else:
            # User with no groups only sees articles with no restrictions
            stmt = stmt.where(
                ~KnowledgeBaseArticle.id.in_(select(kb_article_permissions.c.article_id).distinct())
            )

    stmt = stmt.options(selectinload(KnowledgeBaseArticle.service))
    stmt = stmt.order_by(KnowledgeBaseArticle.sort_order.asc(), KnowledgeBaseArticle.title.asc())
    result = await db.execute(stmt)
    articles = result.scalars().all()

    counts = await _load_helpful_counts(db, [a.id for a in articles])
    return paginate_sequence([_kb_article_to_dict(a, counts.get(a.id, 0)) for a in articles], page, page_size)


@router.get("/kb-articles/featured")
async def list_featured_kb_articles(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List featured (top) KB articles for the browse page."""
    stmt = select(KnowledgeBaseArticle).where(
        KnowledgeBaseArticle.is_published.is_(True),
        KnowledgeBaseArticle.is_featured.is_(True)
    )
    stmt = scope_current_tenant(db, stmt, current_user)

    # Non-admin users only see articles visible to their groups
    if not has_role(current_user, "admin"):
        user_group_ids = {g.id for g in current_user.groups}
        if user_group_ids:
            restricted_stmt = select(kb_article_permissions.c.article_id).where(
                kb_article_permissions.c.group_id.in_(user_group_ids)
            )
            stmt = stmt.where(
                or_(
                    ~KnowledgeBaseArticle.id.in_(select(kb_article_permissions.c.article_id).distinct()),
                    KnowledgeBaseArticle.id.in_(restricted_stmt)
                )
            )
        else:
            stmt = stmt.where(
                ~KnowledgeBaseArticle.id.in_(select(kb_article_permissions.c.article_id).distinct())
            )

    stmt = stmt.options(selectinload(KnowledgeBaseArticle.service))
    stmt = stmt.order_by(KnowledgeBaseArticle.display_order.asc(), KnowledgeBaseArticle.title.asc())
    result = await db.execute(stmt)
    articles = result.scalars().all()

    counts = await _load_helpful_counts(db, [a.id for a in articles])
    return paginate_sequence([_kb_article_to_dict(a, counts.get(a.id, 0)) for a in articles], page, page_size)


@router.get("/kb-articles/admin")
async def list_kb_articles_admin(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """List all KB articles including drafts (admin only)."""
    stmt = select(KnowledgeBaseArticle).options(selectinload(KnowledgeBaseArticle.service))
    stmt = scope_current_tenant(db, stmt, current_user)
    stmt = stmt.order_by(KnowledgeBaseArticle.sort_order.asc(), KnowledgeBaseArticle.title.asc())
    result = await db.execute(stmt)
    articles = result.scalars().all()

    # Load allowed groups for all articles in one query (N12: was N+1)
    groups_by_article = await _load_allowed_groups_map(db, [a.id for a in articles])
    for article in articles:
        article.allowed_groups = groups_by_article.get(article.id, [])

    counts = await _load_helpful_counts(db, [a.id for a in articles])
    return paginate_sequence([_kb_article_to_dict(a, counts.get(a.id, 0)) for a in articles], page, page_size)


@router.get("/kb-articles/export")
async def export_kb_articles(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Export all KB articles as JSON (admin only)."""
    from fastapi.responses import JSONResponse

    stmt = select(KnowledgeBaseArticle).options(selectinload(KnowledgeBaseArticle.service))
    stmt = scope_current_tenant(db, stmt, current_user)
    result = await db.execute(stmt)
    articles = result.scalars().all()

    # Load allowed groups for all articles in one query (N12: was N+1)
    groups_by_article = await _load_allowed_groups_map(db, [a.id for a in articles])
    exported = []
    for article in articles:
        allowed_groups = groups_by_article.get(article.id, [])

        exported.append({
            "title": article.title,
            "slug": article.slug,
            "content": article.content or "",
            "service_id": article.service_id,
            "is_published": article.is_published,
            "is_featured": getattr(article, 'is_featured', False),
            "display_order": getattr(article, 'display_order', 0),
            "sort_order": article.sort_order or 0,
            "allowed_group_ids": [g.id for g in allowed_groups],
        })

    return JSONResponse(
        content=exported,
        headers={"Content-Disposition": "attachment; filename=kb_articles.json"}
    )


@router.post("/kb-articles/import")
async def import_kb_articles(
    articles: List[dict],
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Import KB articles from JSON (admin only)."""
    imported_count = 0

    for article_data in articles:
        title = article_data.get("title", "")
        slug = article_data.get("slug", _slugify(title))
        content = article_data.get("content", "")
        service_id = article_data.get("service_id")
        is_published = article_data.get("is_published", True)
        is_featured = article_data.get("is_featured", False)
        display_order = article_data.get("display_order", 0)
        sort_order = article_data.get("sort_order", 0)
        allowed_group_ids = article_data.get("allowed_group_ids", [])

        if not title:
            continue

        # Check for duplicate slug
        existing = await db.execute(scope_current_tenant(
            db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.slug == slug), current_user
        ))
        if existing.scalar_one_or_none():
            continue

        # Validate service if provided
        if service_id is not None:
            svc = await db.execute(scope_current_tenant(db, select(Service).where(Service.id == service_id), current_user))
            if not svc.scalar_one_or_none():
                service_id = None

        article = KnowledgeBaseArticle(
            tenant_id=current_tenant_id(current_user),
            title=title,
            slug=slug,
            content=content,
            service_id=service_id,
            is_published=is_published,
            is_featured=is_featured,
            display_order=display_order,
            sort_order=sort_order,
        )
        db.add(article)
        await db.flush()

        # Set group permissions
        if allowed_group_ids:
            grp_stmt = select(Group).where(Group.id.in_(allowed_group_ids))
            grp_result = await db.execute(grp_stmt)
            groups = grp_result.scalars().all()
            await db.execute(
                insert(kb_article_permissions),
                [{"article_id": article.id, "group_id": g.id} for g in groups]
            )

        imported_count += 1

    await db.commit()
    return {"message": f"Imported {imported_count} of {len(articles)} articles"}


@router.get("/kb-articles/{article_id}")
async def get_kb_article(
    article_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get a single KB article by ID."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(
        KnowledgeBaseArticle.id == article_id
    ), current_user).options(selectinload(KnowledgeBaseArticle.service))
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()

    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # Non-admins only see published articles
    if not article.is_published and not has_role(current_user, "admin"):
        raise HTTPException(status_code=404, detail="Article not found")

    return _kb_article_to_dict(article)


@router.get("/kb-articles/slug/{slug}")
async def get_kb_article_by_slug(
    slug: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get a single KB article by slug."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(
        KnowledgeBaseArticle.slug == slug
    ), current_user).options(selectinload(KnowledgeBaseArticle.service))
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()

    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    if not article.is_published and not has_role(current_user, "admin"):
        raise HTTPException(status_code=404, detail="Article not found")

    return _kb_article_to_dict(article)


@router.post("/kb-articles")
async def create_kb_article(
    title: str,
    content: str = "",
    service_id: Optional[int] = None,
    slug: Optional[str] = None,
    sort_order: int = 0,
    is_featured: bool = False,
    display_order: int = 0,
    allowed_group_ids: Optional[List[int]] = Query(None),
    current_user: User = Depends(get_current_user),
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Create a new KB article (admin only)."""
    article_slug = slug or _slugify(title)

    # Check for duplicate slug
    existing = await db.execute(scope_current_tenant(
        db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.slug == article_slug), current_user
    ))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Article with this slug already exists")

    # Validate service if provided
    if service_id is not None:
        svc = await db.execute(scope_current_tenant(db, select(Service).where(Service.id == service_id), current_user))
        if not svc.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Service not found")

    article = KnowledgeBaseArticle(
        tenant_id=current_tenant_id(current_user),
        title=title,
        slug=article_slug,
        content=content or "",
        service_id=service_id,
        sort_order=sort_order,
        is_featured=is_featured,
        display_order=display_order,
        created_by=current_user.id,
    )
    db.add(article)
    await db.flush()

    # Set group permissions (empty list = visible to all)
    if allowed_group_ids is not None:
        await db.execute(delete(kb_article_permissions).where(kb_article_permissions.c.article_id == article.id))
        if allowed_group_ids:
            grp_stmt = select(Group).where(Group.id.in_(allowed_group_ids))
            grp_result = await db.execute(grp_stmt)
            groups = grp_result.scalars().all()
            if len(groups) != len(set(allowed_group_ids)):
                raise HTTPException(status_code=400, detail="One or more groups not found")
            await db.execute(
                insert(kb_article_permissions),
                [{"article_id": article.id, "group_id": g.id} for g in groups]
            )

    # Capture the initial version as revision #1 (git-style version history).
    await _capture_revision(db, article, current_user.id, "Initial version")

    await db.commit()
    await db.refresh(article)

    result_article = await _load_article_with_groups(db, article.id)
    return _kb_article_to_dict(result_article)


@router.put("/kb-articles/{article_id}")
async def update_kb_article(
    article_id: int,
    data: dict,
    current_user: User = Depends(get_current_user),
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Update a KB article (admin only). Captures a version-history snapshot on any content change."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(
        KnowledgeBaseArticle.id == article_id
    ), current_user).options(selectinload(KnowledgeBaseArticle.service))
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()

    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # Capture pre-update values so a version snapshot is taken only on real changes.
    orig = {
        "title": article.title,
        "content": article.content,
        "slug": article.slug,
        "service_id": article.service_id,
        "is_published": article.is_published,
        "is_featured": article.is_featured,
        "display_order": article.display_order,
        "sort_order": article.sort_order,
    }

    if "title" in data:
        article.title = data["title"]
    if "content" in data:
        article.content = data["content"]
    if "slug" in data and data["slug"] != article.slug:
        existing = await db.execute(scope_current_tenant(
            db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.slug == data["slug"], KnowledgeBaseArticle.id != article_id), admin
        ))
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Article with this slug already exists")
        article.slug = data["slug"]
    if "service_id" in data:
        if data["service_id"] is not None:
            svc = await db.execute(scope_current_tenant(db, select(Service).where(Service.id == data["service_id"]), admin))
            if not svc.scalar_one_or_none():
                raise HTTPException(status_code=400, detail="Service not found")
        article.service_id = data["service_id"]
    if "is_published" in data:
        article.is_published = data["is_published"]
    if "is_featured" in data:
        article.is_featured = data["is_featured"]
    if "display_order" in data:
        article.display_order = data["display_order"]
    if "sort_order" in data:
        article.sort_order = data["sort_order"]

    # Handle group permissions update
    if "allowed_group_ids" in data:
        group_ids = data["allowed_group_ids"]
        await db.execute(delete(kb_article_permissions).where(kb_article_permissions.c.article_id == article.id))
        if group_ids:
            grp_stmt = select(Group).where(Group.id.in_(group_ids))
            grp_result = await db.execute(grp_stmt)
            groups = grp_result.scalars().all()
            if len(groups) != len(set(group_ids)):
                raise HTTPException(status_code=400, detail="One or more groups not found")
            await db.execute(
                insert(kb_article_permissions),
                [{"article_id": article.id, "group_id": g.id} for g in groups]
            )

    # Snapshot a version-history revision if any content-bearing field changed.
    if any(k in data and data[k] != orig[k] for k in orig):
        await _capture_revision(db, article, current_user.id, data.get("change_note", ""))

    await db.commit()
    await db.refresh(article)

    result_article = await _load_article_with_groups(db, article.id)
    return _kb_article_to_dict(result_article)


@router.delete("/kb-articles/{article_id}")
async def delete_kb_article(
    article_id: int,
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Unpublish a KB article (soft-delete)."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id), admin)
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()

    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    article.is_published = False
    await db.commit()
    return {"message": "Article unpublished"}


async def _ensure_visible_article(db: AsyncSession, article_id: int, current_user: User) -> KnowledgeBaseArticle:
    """Load an article, raising 404 for non-admins viewing unpublished articles."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == article_id), current_user)
    result = await db.execute(stmt)
    article = result.scalar_one_or_none()
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    if not article.is_published and not has_role(current_user, "admin"):
        raise HTTPException(status_code=404, detail="Article not found")
    return article


# ------------------------------------------------------------------
# Version history
# ------------------------------------------------------------------

@router.get("/kb-articles/{article_id}/revisions")
async def list_kb_article_revisions(
    article_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List version-history snapshots for an article (newest last)."""
    await _ensure_visible_article(db, article_id, current_user)
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.article_id == article_id
    ), current_user).order_by(KnowledgeBaseArticleRevision.version_number.asc())
    result = await db.execute(stmt)
    return paginate_sequence([_revision_to_dict(r) for r in result.scalars().all()], page, page_size)


@router.get("/kb-articles/revisions/{revision_id}")
async def get_kb_article_revision(
    revision_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Fetch a single version-history snapshot."""
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticleRevision).where(KnowledgeBaseArticleRevision.id == revision_id), current_user)
    result = await db.execute(stmt)
    rev = result.scalar_one_or_none()
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")

    # Non-admins may only read revisions of currently-published articles.
    article_stmt = scope_current_tenant(db, select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.id == rev.article_id), current_user)
    article = (await db.execute(article_stmt)).scalar_one_or_none()
    if article and not article.is_published and not has_role(current_user, "admin"):
        raise HTTPException(status_code=404, detail="Revision not found")
    return _revision_to_dict(rev)


@router.post("/kb-articles/{article_id}/restore-revision/{revision_id}")
async def restore_kb_article_revision(
    article_id: int,
    revision_id: int,
    current_user: User = Depends(get_current_user),
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db)
):
    """Revert an article to a prior version snapshot (admin only)."""
    article = await _ensure_visible_article(db, article_id, current_user)
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticleRevision).where(
        KnowledgeBaseArticleRevision.id == revision_id,
        KnowledgeBaseArticleRevision.article_id == article_id,
    ), current_user)
    rev = (await db.execute(stmt)).scalar_one_or_none()
    if not rev:
        raise HTTPException(status_code=404, detail="Revision not found")

    # Guard against slug collisions when the restored version used a different slug.
    if rev.slug != article.slug:
        existing = await db.execute(scope_current_tenant(
            db, select(KnowledgeBaseArticle).where(
                KnowledgeBaseArticle.slug == rev.slug, KnowledgeBaseArticle.id != article_id
            ), current_user
        ))
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Article with this slug already exists")

    article.title = rev.title
    article.slug = rev.slug
    article.content = rev.content or ""
    article.service_id = rev.service_id
    article.is_published = rev.is_published
    article.is_featured = rev.is_featured
    article.display_order = rev.display_order
    article.sort_order = rev.sort_order

    await db.commit()
    await db.refresh(article)
    result_article = await _load_article_with_groups(db, article.id)
    return _kb_article_to_dict(result_article)


# ------------------------------------------------------------------
# Comments
# ------------------------------------------------------------------

@router.get("/kb-articles/{article_id}/comments")
async def list_kb_article_comments(
    article_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List comments on an article. Admins see all; others see approved comments only."""
    await _ensure_visible_article(db, article_id, current_user)
    stmt = scope_current_tenant(db, select(KnowledgeBaseArticleComment).where(
        KnowledgeBaseArticleComment.article_id == article_id
    ), current_user)
    if not has_role(current_user, "admin"):
        stmt = stmt.where(KnowledgeBaseArticleComment.is_approved.is_(True))
    stmt = stmt.order_by(KnowledgeBaseArticleComment.created_at.asc())
    result = await db.execute(stmt)
    comments = result.scalars().all()
    return paginate_sequence([
        {
            "id": c.id,
            "article_id": c.article_id,
            "author_id": c.author_id,
            "body": c.body,
            "is_approved": c.is_approved,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
        }
        for c in comments
    ], page, page_size)


@router.post("/kb-articles/{article_id}/comments")
async def add_kb_article_comment(
    article_id: int,
    body: str = ...,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Add a comment to an article (authenticated users)."""
    article = await _ensure_visible_article(db, article_id, current_user)
    if not body or not body.strip():
        raise HTTPException(status_code=400, detail="Comment body is required")

    comment = KnowledgeBaseArticleComment(
        tenant_id=article.tenant_id,
        article_id=article_id,
        author_id=current_user.id,
        body=body,
        is_approved=True,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return {
        "id": comment.id,
        "article_id": comment.article_id,
        "author_id": comment.author_id,
        "body": comment.body,
        "is_approved": comment.is_approved,
        "created_at": comment.created_at,
    }


# ------------------------------------------------------------------
# Helpful ratings
# ------------------------------------------------------------------

@router.post("/kb-articles/{article_id}/rating")
async def set_kb_article_rating(
    article_id: int,
    helpful: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Set or toggle a reader's helpful/unhelpful rating (one per user per article)."""
    article = await _ensure_visible_article(db, article_id, current_user)

    stmt = scope_current_tenant(db, select(KnowledgeBaseArticleRating).where(
        KnowledgeBaseArticleRating.article_id == article_id,
        KnowledgeBaseArticleRating.user_id == current_user.id,
    ), current_user)
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing:
        existing.helpful = helpful
        existing.updated_at = func.now()
    else:
        db.add(KnowledgeBaseArticleRating(
            tenant_id=article.tenant_id,
            article_id=article_id,
            user_id=current_user.id,
            helpful=helpful,
        ))
    await db.commit()

    count = (await db.execute(_load_helpful_counts_stmt(article_id))).scalar_one() or 0
    return {"article_id": article_id, "user_id": current_user.id, "helpful": helpful, "helpful_count": count}


def _load_helpful_counts_stmt(article_id: int):
    """Scalar subquery: count of helpful ratings for one article."""
    return select(func.count(KnowledgeBaseArticleRating.id)).where(
        KnowledgeBaseArticleRating.article_id == article_id,
        KnowledgeBaseArticleRating.helpful.is_(True),
    )
