"""Email template and recipient group CRUD API.

Workflow email steps can reference a reusable template (`template_id` or
`template_name`) and merge named recipient groups (`recipient_group_ids` /
`recipient_group_names`, plus CC/BCC variants) into their recipients.
"""
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer, get_current_user
from app.core.database import get_db
from app.models.auth import User
from app.models.email_templates import EmailTemplate, RecipientGroup
from app.services.tenant_scoping import resolve_creation_tenant_id, scope_current_tenant

router = APIRouter()

_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def normalize_emails(value: Any) -> list[str]:
    """Return cleaned addresses from a comma/newline string or a list."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    addresses: list[str] = []
    for item in items:
        if item is None:
            continue
        for part in re.split(r"[,;\n\r]+", str(item)):
            addr = part.strip()
            if addr:
                addresses.append(addr)
    return addresses


def _validated_emails(value: Any) -> list[str]:
    addresses = normalize_emails(value)
    invalid = [addr for addr in addresses if not _EMAIL_RE.match(addr)]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid email address: {invalid[0]}")
    return addresses


def _serialize_template(t: EmailTemplate) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description or "",
        "subject": t.subject,
        "body": t.body,
        "is_active": t.is_active,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def _serialize_group(g: RecipientGroup) -> dict:
    return {
        "id": g.id,
        "name": g.name,
        "description": g.description or "",
        "emails": normalize_emails(g.emails),
        "is_active": g.is_active,
        "created_at": g.created_at.isoformat() if g.created_at else None,
        "updated_at": g.updated_at.isoformat() if g.updated_at else None,
    }


def _require_text(data: dict, field: str, label: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=400, detail=f"{label} is required")
    return value.strip()


async def _ensure_unique_name(
    db: AsyncSession, model, tenant_id: int, name: str, exclude_id: Optional[int] = None
) -> None:
    stmt = select(model.id).where(model.tenant_id == tenant_id, model.name == name)
    if exclude_id is not None:
        stmt = stmt.where(model.id != exclude_id)
    if (await db.execute(stmt)).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"Name already exists: {name}")


# ---------------------------------------------------------------------------
# Email templates
# ---------------------------------------------------------------------------

@router.get("/email-templates")
async def list_email_templates(
    is_active: Optional[bool] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(EmailTemplate)
    stmt = scope_current_tenant(db, stmt, current_user)
    if is_active is not None:
        stmt = stmt.where(EmailTemplate.is_active == is_active)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0
    stmt = stmt.order_by(EmailTemplate.name).offset((page - 1) * page_size).limit(page_size)
    items = (await db.execute(stmt)).scalars().all()
    return {
        "items": [_serialize_template(t) for t in items],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


@router.get("/email-templates/{template_id}")
async def get_email_template(
    template_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(EmailTemplate).where(EmailTemplate.id == template_id), current_user
    )
    template = (await db.execute(stmt)).scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Email template not found")
    return _serialize_template(template)


@router.post("/email-templates", status_code=201)
async def create_email_template(
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    name = _require_text(data, "name", "Template name")
    subject = _require_text(data, "subject", "Subject")
    body = _require_text(data, "body", "Body")
    tenant_id = await resolve_creation_tenant_id(db, current_user)
    await _ensure_unique_name(db, EmailTemplate, tenant_id, name)
    template = EmailTemplate(
        tenant_id=tenant_id,
        name=name,
        description=str(data.get("description") or ""),
        subject=subject,
        body=body,
        is_active=bool(data.get("is_active", True)),
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return _serialize_template(template)


@router.put("/email-templates/{template_id}")
async def update_email_template(
    template_id: int,
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(EmailTemplate).where(EmailTemplate.id == template_id), current_user
    )
    template = (await db.execute(stmt)).scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Email template not found")
    if "name" in data:
        name = _require_text(data, "name", "Template name")
        await _ensure_unique_name(db, EmailTemplate, template.tenant_id, name, template.id)
        template.name = name
    if "subject" in data:
        template.subject = _require_text(data, "subject", "Subject")
    if "body" in data:
        template.body = _require_text(data, "body", "Body")
    if "description" in data:
        template.description = str(data.get("description") or "")
    if "is_active" in data:
        template.is_active = bool(data["is_active"])
    await db.commit()
    await db.refresh(template)
    return _serialize_template(template)


@router.delete("/email-templates/{template_id}")
async def delete_email_template(
    template_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(EmailTemplate).where(EmailTemplate.id == template_id), current_user
    )
    template = (await db.execute(stmt)).scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Email template not found")
    template.is_active = False
    await db.commit()
    return {"message": "Email template deactivated", "id": template.id}


# ---------------------------------------------------------------------------
# Recipient groups
# ---------------------------------------------------------------------------

@router.get("/recipient-groups")
async def list_recipient_groups(
    is_active: Optional[bool] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(RecipientGroup)
    stmt = scope_current_tenant(db, stmt, current_user)
    if is_active is not None:
        stmt = stmt.where(RecipientGroup.is_active == is_active)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0
    stmt = stmt.order_by(RecipientGroup.name).offset((page - 1) * page_size).limit(page_size)
    items = (await db.execute(stmt)).scalars().all()
    return {
        "items": [_serialize_group(g) for g in items],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


@router.get("/recipient-groups/{group_id}")
async def get_recipient_group(
    group_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(RecipientGroup).where(RecipientGroup.id == group_id), current_user
    )
    group = (await db.execute(stmt)).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Recipient group not found")
    return _serialize_group(group)


@router.post("/recipient-groups", status_code=201)
async def create_recipient_group(
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    name = _require_text(data, "name", "Group name")
    emails = _validated_emails(data.get("emails"))
    if not emails:
        raise HTTPException(status_code=400, detail="At least one email address is required")
    tenant_id = await resolve_creation_tenant_id(db, current_user)
    await _ensure_unique_name(db, RecipientGroup, tenant_id, name)
    group = RecipientGroup(
        tenant_id=tenant_id,
        name=name,
        description=str(data.get("description") or ""),
        emails=", ".join(emails),
        is_active=bool(data.get("is_active", True)),
    )
    db.add(group)
    await db.commit()
    await db.refresh(group)
    return _serialize_group(group)


@router.put("/recipient-groups/{group_id}")
async def update_recipient_group(
    group_id: int,
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(RecipientGroup).where(RecipientGroup.id == group_id), current_user
    )
    group = (await db.execute(stmt)).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Recipient group not found")
    if "name" in data:
        name = _require_text(data, "name", "Group name")
        await _ensure_unique_name(db, RecipientGroup, group.tenant_id, name, group.id)
        group.name = name
    if "emails" in data:
        emails = _validated_emails(data.get("emails"))
        if not emails:
            raise HTTPException(status_code=400, detail="At least one email address is required")
        group.emails = ", ".join(emails)
    if "description" in data:
        group.description = str(data.get("description") or "")
    if "is_active" in data:
        group.is_active = bool(data["is_active"])
    await db.commit()
    await db.refresh(group)
    return _serialize_group(group)


@router.delete("/recipient-groups/{group_id}")
async def delete_recipient_group(
    group_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    stmt = scope_current_tenant(
        db, select(RecipientGroup).where(RecipientGroup.id == group_id), current_user
    )
    group = (await db.execute(stmt)).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Recipient group not found")
    group.is_active = False
    await db.commit()
    return {"message": "Recipient group deactivated", "id": group.id}
