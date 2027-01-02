# ruff: noqa: B008 -- FastAPI dependency defaults
"""Credentials vault API — named, encrypted, tenant-scoped outbound credentials."""
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.services import credential_service as csvc
from app.services.tenant_scoping import current_tenant_id

router = APIRouter(prefix="/credentials", tags=["credentials"])


def _tenant_id(current_user: User) -> int:
    tenant_id = current_tenant_id(current_user)
    if tenant_id is None:
        raise HTTPException(status_code=400, detail="A tenant is required for credentials")
    return tenant_id


@router.get("")
async def list_credentials(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """List credentials in the caller tenant (metadata only, never secrets)."""
    tenant_id = _tenant_id(current_user)
    rows = await csvc.list_credentials(db, tenant_id)
    return paginate_sequence([csvc.serialize_credential(c) for c in rows], page, page_size)


@router.get("/{credential_id}")
async def get_credential(
    credential_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Get one credential in the caller tenant (metadata only)."""
    credential = await csvc.get_credential(db, _tenant_id(current_user), credential_id)
    if credential is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    return csvc.serialize_credential(credential)


@router.post("")
async def create_credential(
    data: dict = Body(...),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Create a named credential. The secret is encrypted and never returned."""
    tenant_id = _tenant_id(current_user)
    try:
        credential = await csvc.create_credential(
            db, tenant_id, data, created_by=getattr(current_user, "id", None)
        )
    except csvc.CredentialNameConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except csvc.CredentialValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"message": "Credential created", "credential": csvc.serialize_credential(credential)}


@router.put("/{credential_id}")
async def update_credential(
    credential_id: int,
    data: dict = Body(...),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Update credential metadata or replace its secret."""
    tenant_id = _tenant_id(current_user)
    try:
        credential = await csvc.update_credential(db, tenant_id, credential_id, data)
    except csvc.CredentialNameConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except csvc.CredentialValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if credential is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    return {"message": "Credential updated", "credential": csvc.serialize_credential(credential)}


@router.post("/{credential_id}/rotate")
async def rotate_credential(
    credential_id: int,
    data: dict = Body(...),
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Rotate a credential secret. The old secret is replaced; the new secret is never returned."""
    tenant_id = _tenant_id(current_user)
    try:
        credential = await csvc.rotate_credential(
            db, tenant_id, credential_id, data.get("secret")
        )
    except csvc.CredentialValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if credential is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    return {"message": "Credential rotated", "credential": csvc.serialize_credential(credential)}


@router.delete("/{credential_id}")
async def delete_credential(
    credential_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Delete a credential in the caller tenant."""
    deleted = await csvc.delete_credential(db, _tenant_id(current_user), credential_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Credential not found")
    return {"message": "Credential deleted"}
