"""T3.8 — GDPR / privacy tooling.

Admin endpoints to export all personal data held for a user (Art. 20 portability)
and to erase/anonymize that user's account (Art. 17 right to erasure).

Design notes:
- Export never includes secrets (password_hash, token hashes, API token plaintexts).
- Erasure keeps the user row as an anonymized tombstone so foreign keys and the
  audit trail stay intact, while removing identifying fields, memberships and
  access credentials and unassigning open work.
"""
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user, has_role
from app.core.database import get_db
from app.models.auth import (
    APIToken,
    AuditLog,
    RefreshToken,
    User,
    user_groups,
    user_tenants,
)
from app.models.forms import FormSubmission, FormUpload
from app.models.marketplace import MarketplaceItem, SavedNodeTemplate
from app.models.schemas import Notification, Task, TaskAttachment, TaskComment
from app.models.services import (
    KnowledgeBaseArticleComment,
    KnowledgeBaseArticleRating,
)
from app.services.auth_service import pwd_context
from app.services.tenant_scoping import member_tenant_ids

logger = logging.getLogger(__name__)
router = APIRouter()


async def _shares_tenant(db: AsyncSession, actor: User, target: User) -> bool:
    """True when ``actor`` and ``target`` share at least one tenant.

    Second review H12: admin privacy actions were only role-checked, so an admin
    of tenant A could export or erase a user of tenant B. Rows without a tenant
    (pre-migration legacy data and minimal test fixtures) are treated as one
    shared unscoped scope so single-tenant installs keep working.
    """
    actor_tenants = await member_tenant_ids(db, actor)
    target_tenants = await member_tenant_ids(db, target)
    if not actor_tenants and not target_tenants:
        return True
    return bool(actor_tenants & target_tenants)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _audit_log_fields(a: AuditLog) -> dict:
    return {
        "id": a.id,
        "action": a.action,
        "resource_type": a.resource_type,
        "resource_id": a.resource_id,
        "details": a.details,
        "ip_address": a.ip_address,
        "user_agent": a.user_agent,
        "timestamp": _iso(a.timestamp),
    }


def _task_fields(t: Task) -> dict:
    return {
        "id": t.id,
        "title": t.title,
        "status": t.status,
        "assigned_to_user_id": t.assigned_to_user_id,
        "delegated_to_user_id": t.delegated_to_user_id,
        "created_at": _iso(t.created_at),
        "completed_at": _iso(t.completed_at),
        "closed_at": _iso(t.closed_at),
    }


@router.get("/users/{user_id}/export")
async def export_user_data(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export all personal data held for a user as a JSON download.

    Admins may export users in their own tenants; a user may export only their
    own data.
    """
    if not (has_role(current_user, "admin") or current_user.id == user_id):
        raise HTTPException(status_code=403, detail="Admin access required")

    stmt = (
        select(User)
        .options(selectinload(User.groups), selectinload(User.tenants))
        .where(User.id == user_id)
    )
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Second review H12: an admin may only export users who share a tenant.
    if current_user.id != user_id and not await _shares_tenant(db, current_user, user):
        raise HTTPException(status_code=403, detail="User is outside your tenants")

    api_tokens = (await db.execute(
        select(APIToken).where(APIToken.user_id == user_id).order_by(APIToken.created_at.asc())
    )).scalars().all()
    sessions = (await db.execute(
        select(RefreshToken).where(RefreshToken.user_id == user_id).order_by(RefreshToken.created_at.asc())
    )).scalars().all()
    notifications = (await db.execute(
        select(Notification).where(Notification.user_id == user_id).order_by(Notification.created_at.asc())
    )).scalars().all()
    audits = (await db.execute(
        select(AuditLog).where(AuditLog.user_id == user_id).order_by(AuditLog.timestamp.asc())
    )).scalars().all()
    tasks = (await db.execute(
        select(Task).where(
            (Task.assigned_to_user_id == user_id) | (Task.delegated_to_user_id == user_id)
        ).order_by(Task.created_at.asc())
    )).scalars().all()
    task_comments = (await db.execute(
        select(TaskComment).where(TaskComment.author_id == user_id).order_by(TaskComment.created_at.asc())
    )).scalars().all()
    task_attachments = (await db.execute(
        select(TaskAttachment).where(TaskAttachment.uploaded_by_id == user_id).order_by(TaskAttachment.created_at.asc())
    )).scalars().all()
    submissions = (await db.execute(
        select(FormSubmission).where(FormSubmission.submitted_by == user_id).order_by(FormSubmission.created_at.asc())
    )).scalars().all()
    form_uploads = (await db.execute(
        select(FormUpload).where(FormUpload.uploaded_by == user_id).order_by(FormUpload.created_at.asc())
    )).scalars().all()
    kb_comments = (await db.execute(
        select(KnowledgeBaseArticleComment).where(KnowledgeBaseArticleComment.author_id == user_id).order_by(KnowledgeBaseArticleComment.created_at.asc())
    )).scalars().all()
    kb_ratings = (await db.execute(
        select(KnowledgeBaseArticleRating).where(KnowledgeBaseArticleRating.user_id == user_id)
    )).scalars().all()
    marketplace_items = (await db.execute(
        select(MarketplaceItem).where(MarketplaceItem.author_id == user_id)
    )).scalars().all()
    node_templates = (await db.execute(
        select(SavedNodeTemplate).where(SavedNodeTemplate.user_id == user_id)
    )).scalars().all()

    bundle: dict[str, Any] = {
        "export_meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "subject_user_id": user.id,
            "exported_by_user_id": current_user.id,
            "format": "json",
        },
        "profile": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "roles": user.roles or [],
            "is_active": user.is_active,
            "is_verified": user.is_verified,
            "mfa_enabled": user.mfa_enabled,
            "ldap_dn": user.ldap_dn,
            "tenant_id": user.tenant_id,
            "custom_data": user.custom_data or {},
            "created_at": _iso(user.created_at),
            "updated_at": _iso(user.updated_at),
            "last_login": _iso(user.last_login),
            "password_changed_at": _iso(user.password_changed_at),
        },
        "groups": [{"id": g.id, "name": g.name} for g in (user.groups or [])],
        "tenants": [{"id": t.id, "name": t.name, "slug": getattr(t, "slug", None)} for t in (user.tenants or [])],
        "api_tokens": [
            {
                "id": t.id,
                "name": t.name,
                "permissions": t.permissions,
                "is_active": t.is_active,
                "expires_at": _iso(t.expires_at),
                "last_used_at": _iso(t.last_used_at),
                "created_at": _iso(t.created_at),
            }
            for t in api_tokens
        ],
        "sessions": [
            {
                "id": s.id,
                "is_active": s.is_active,
                "expires_at": _iso(s.expires_at),
                "last_used_at": _iso(s.last_used_at),
                "created_at": _iso(s.created_at),
            }
            for s in sessions
        ],
        "notifications": [
            {
                "id": n.id,
                "type": n.type,
                "title": n.title,
                "message": n.message,
                "is_read": n.is_read,
                "created_at": _iso(n.created_at),
            }
            for n in notifications
        ],
        "audit_logs": [_audit_log_fields(a) for a in audits],
        "tasks": [_task_fields(t) for t in tasks],
        "task_comments": [
            {"id": c.id, "task_id": c.task_id, "body": c.body, "created_at": _iso(c.created_at)}
            for c in task_comments
        ],
        "task_attachments": [
            {
                "id": a.id,
                "task_id": a.task_id,
                "filename": a.filename,
                "content_type": a.content_type,
                "size_bytes": a.size_bytes,
                "created_at": _iso(a.created_at),
            }
            for a in task_attachments
        ],
        "form_submissions": [
            {
                "id": s.id,
                "form_id": s.form_id,
                "status": s.status,
                "data": s.data,
                "workflow_run_id": s.workflow_run_id,
                "created_at": _iso(s.created_at),
            }
            for s in submissions
        ],
        "form_uploads": [
            {
                "id": u.id,
                "original_name": u.original_name,
                "content_type": u.content_type,
                "size_bytes": u.size_bytes,
                "created_at": _iso(u.created_at),
            }
            for u in form_uploads
        ],
        "kb_comments": [
            {"id": c.id, "article_id": c.article_id, "body": c.body, "created_at": _iso(c.created_at)}
            for c in kb_comments
        ],
        "kb_ratings": [
            {"id": r.id, "article_id": r.article_id, "helpful": r.helpful, "updated_at": _iso(r.updated_at)}
            for r in kb_ratings
        ],
        "marketplace_items": [
            {"id": i.id, "title": getattr(i, "title", None), "created_at": _iso(getattr(i, "created_at", None))}
            for i in marketplace_items
        ],
        "saved_node_templates": [
            {"id": n.id, "step_type": n.step_type, "title": n.title, "created_at": _iso(n.created_at)}
            for n in node_templates
        ],
    }

    payload = json.dumps(bundle, default=str, indent=2)
    return Response(
        content=payload,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="user_{user_id}_gdpr_export.json"'
        },
    )


@router.post("/users/{user_id}/erase")
async def erase_user_data(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Anonymize/erase a user's personal data (admin only).

    Keeps a tombstone user row (for FK/audit integrity) but removes identifying
    fields, clears memberships, revokes all credentials, unassigns tasks and
    records an audit entry. Refuses to erase the caller's own account or the
    last active admin.
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    if current_user.id == user_id:
        raise HTTPException(status_code=400, detail="Cannot erase your own account")

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Second review H12: an admin may only erase users who share a tenant.
    if not await _shares_tenant(db, current_user, user):
        raise HTTPException(status_code=403, detail="User is outside your tenants")

    if user.role == "admin" and user.is_active:
        # Count active admins in the target user's tenant scope, not globally:
        # another tenant having admins must not allow removing the last admin of
        # this tenant.
        admins = (await db.execute(
            select(User).where(User.role == "admin", User.is_active == True)  # noqa: E712
        )).scalars().all()
        target_tenants = await member_tenant_ids(db, user)
        if target_tenants:
            scoped_admins = [
                a for a in admins
                if (await member_tenant_ids(db, a)) & target_tenants
            ]
        else:
            scoped_admins = admins
        if len(scoped_admins) <= 1:
            raise HTTPException(status_code=400, detail="Cannot erase the last active admin")

    # 1) Anonymize the profile row (tombstone).
    erased_at = datetime.now(timezone.utc)
    user.username = f"deleted-{user_id}-{uuid.uuid4().hex[:6]}"
    user.email = f"deleted-{user_id}-{uuid.uuid4().hex[:6]}@erased.invalid"
    user.full_name = "Deleted User"
    user.password_hash = pwd_context.hash(secrets.token_urlsafe(32))
    user.role = "user"
    user.roles = []
    user.is_active = False
    user.is_verified = False
    user.mfa_enabled = False
    user.mfa_secret = None
    user.mfa_last_used_counter = None
    user.ldap_dn = None
    user.custom_data = {"erased": True, "erased_at": erased_at.isoformat()}
    user.tenant_id = None
    user.updated_at = erased_at

    # 2) Remove memberships.
    await db.execute(delete(user_groups).where(user_groups.c.user_id == user_id))
    await db.execute(delete(user_tenants).where(user_tenants.c.user_id == user_id))

    # 3) Revoke all credentials and sessions.
    await db.execute(
        update(RefreshToken).where(RefreshToken.user_id == user_id).values(is_active=False)
    )
    await db.execute(
        update(APIToken).where(APIToken.user_id == user_id).values(is_active=False)
    )

    # 4) Unassign work so no active task points at the erased identity.
    task_res = await db.execute(
        update(Task)
        .where((Task.assigned_to_user_id == user_id) | (Task.delegated_to_user_id == user_id))
        .values(assigned_to_user_id=None, delegated_to_user_id=None)
    )
    # 5) Detach personal uploads/submissions from the tombstone.
    await db.execute(
        update(FormSubmission).where(FormSubmission.submitted_by == user_id).values(submitted_by=None)
    )
    await db.execute(
        update(FormUpload).where(FormUpload.uploaded_by == user_id).values(uploaded_by=None)
    )

    # 6) Record an audit entry.
    db.add(AuditLog(
        user_id=current_user.id,
        action="erase_user_data",
        resource_type="user",
        resource_id=user_id,
        details=json.dumps({"erased_user_id": user_id, "erased_at": erased_at.isoformat()}),
    ))
    await db.commit()

    return {
        "message": "User data erased",
        "user_id": user_id,
        "tasks_unassigned": task_res.rowcount or 0,
        "erased_at": erased_at.isoformat(),
    }
