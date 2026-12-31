"""T3.4: SAML 2.0 single sign-on admin configuration API."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin
from app.api.system_settings import set_setting
from app.core.config import settings
from app.core.database import get_db
from app.models.auth import User
from app.services import saml_service
from app.services.auth_service import KNOWN_ROLES

router = APIRouter(prefix="/admin/saml", tags=["saml"])


class SamlConfigUpdate(BaseModel):
    saml_enabled: Optional[bool] = None
    saml_idp_entity_id: Optional[str] = None
    saml_idp_sso_url: Optional[str] = None
    saml_idp_x509_cert: Optional[str] = None
    saml_sp_entity_id: Optional[str] = None
    saml_acs_url: Optional[str] = None
    saml_frontend_url: Optional[str] = None
    saml_provider_name: Optional[str] = None
    saml_allowed_domains: Optional[str] = None
    saml_auto_provision: Optional[bool] = None
    saml_default_role: Optional[str] = None


def _config_response() -> dict:
    return {
        "saml_enabled": bool(settings.saml_enabled),
        "saml_idp_entity_id": settings.saml_idp_entity_id,
        "saml_idp_sso_url": settings.saml_idp_sso_url,
        "has_x509_cert": bool(settings.saml_idp_x509_cert),
        "saml_sp_entity_id": settings.saml_sp_entity_id,
        "saml_acs_url": settings.saml_acs_url,
        "saml_frontend_url": settings.saml_frontend_url,
        "saml_provider_name": settings.saml_provider_name,
        "saml_allowed_domains": settings.saml_allowed_domains,
        "saml_auto_provision": bool(settings.saml_auto_provision),
        "saml_default_role": settings.saml_default_role,
        "configured": saml_service.is_enabled(),
        "effective_sp_entity_id": saml_service.sp_entity_id(),
        "acs_path": saml_service.ACS_PATH,
    }


@router.get("/config")
async def get_saml_config(
    current_user: User = Depends(get_current_admin),
):
    """Get SAML configuration without the IdP certificate body (admin only)."""
    return _config_response()


@router.put("/config")
async def update_saml_config(
    data: SamlConfigUpdate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update SAML configuration (admin only). Empty certificate keeps the old one."""
    values = data.model_dump(exclude_unset=True)

    idp_entity_id = values.get("saml_idp_entity_id", settings.saml_idp_entity_id)
    sso_url = values.get("saml_idp_sso_url", settings.saml_idp_sso_url)
    cert_value = values.get("saml_idp_x509_cert")
    new_cert = saml_service.normalize_x509_cert(settings.saml_idp_x509_cert)
    enabled = values.get("saml_enabled", settings.saml_enabled)

    for key in ("saml_idp_sso_url", "saml_acs_url", "saml_frontend_url"):
        url_value = values.get(key)
        if url_value and not (
            url_value.strip().startswith("http://") or url_value.strip().startswith("https://")
        ):
            raise HTTPException(
                status_code=400, detail=f"{key} must start with http:// or https://"
            )

    if cert_value:
        try:
            new_cert = saml_service.validate_x509_cert(cert_value)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail=f"Invalid IdP X.509 certificate: {exc}"
            )

    default_role = values.get("saml_default_role", settings.saml_default_role)
    if default_role not in KNOWN_ROLES or default_role == "admin":
        raise HTTPException(
            status_code=400,
            detail=f"Invalid default role: {default_role!r}. Allowed: {sorted(KNOWN_ROLES - {'admin'})}",
        )
    if enabled and not (idp_entity_id and sso_url and new_cert):
        raise HTTPException(
            status_code=400,
            detail="Enabling SAML requires IdP entity ID, IdP SSO URL and IdP X.509 certificate",
        )

    # Persist to system_settings and apply at runtime.
    for key, value in values.items():
        if key == "saml_idp_x509_cert":
            if not value:
                continue  # leave the existing certificate untouched
            await set_setting(db, key, new_cert)
            settings.saml_idp_x509_cert = new_cert
            continue
        if isinstance(value, bool):
            await set_setting(db, key, "true" if value else "false")
            setattr(settings, key, value)
        else:
            text = "" if value is None else str(value).strip()
            await set_setting(db, key, text)
            setattr(settings, key, text)
    await db.commit()
    return _config_response()


@router.post("/test")
async def test_saml_config(
    current_user: User = Depends(get_current_admin),
):
    """Check that a usable IdP certificate is stored (admin only)."""
    if not settings.saml_idp_x509_cert:
        raise HTTPException(status_code=400, detail="IdP X.509 certificate is not configured")
    try:
        saml_service.validate_x509_cert(settings.saml_idp_x509_cert)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid IdP X.509 certificate: {exc}")
    return {
        "ok": True,
        "sp_entity_id": saml_service.sp_entity_id(),
        "acs_path": saml_service.ACS_PATH,
    }
