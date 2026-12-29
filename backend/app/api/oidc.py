"""T3.4: OIDC single sign-on admin configuration API."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import settings
from app.models.auth import User
from app.api.auth import get_current_admin
from app.api.system_settings import set_setting
from app.services import oidc_service
from app.services.auth_service import KNOWN_ROLES

router = APIRouter(prefix="/admin/oidc", tags=["oidc"])


class OidcConfigUpdate(BaseModel):
    oidc_enabled: Optional[bool] = None
    oidc_issuer_url: Optional[str] = None
    oidc_client_id: Optional[str] = None
    oidc_client_secret: Optional[str] = None
    oidc_scopes: Optional[str] = None
    oidc_allowed_domains: Optional[str] = None
    oidc_auto_provision: Optional[bool] = None
    oidc_default_role: Optional[str] = None
    oidc_redirect_uri: Optional[str] = None
    oidc_frontend_url: Optional[str] = None
    oidc_provider_name: Optional[str] = None


class OidcTestRequest(BaseModel):
    issuer_url: Optional[str] = None


def _config_response() -> dict:
    return {
        "oidc_enabled": bool(settings.oidc_enabled),
        "oidc_issuer_url": settings.oidc_issuer_url,
        "oidc_client_id": settings.oidc_client_id,
        "has_client_secret": bool(settings.oidc_client_secret),
        "oidc_scopes": settings.oidc_scopes,
        "oidc_allowed_domains": settings.oidc_allowed_domains,
        "oidc_auto_provision": bool(settings.oidc_auto_provision),
        "oidc_default_role": settings.oidc_default_role,
        "oidc_redirect_uri": settings.oidc_redirect_uri,
        "oidc_frontend_url": settings.oidc_frontend_url,
        "oidc_provider_name": settings.oidc_provider_name,
        "configured": oidc_service.is_enabled(),
    }


@router.get("/config")
async def get_oidc_config(
    current_user: User = Depends(get_current_admin),
):
    """Get OIDC configuration without the client secret (admin only)."""
    return _config_response()


@router.put("/config")
async def update_oidc_config(
    data: OidcConfigUpdate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update OIDC configuration (admin only). Empty client secret keeps the old one."""
    values = data.model_dump(exclude_unset=True)

    issuer = values.get("oidc_issuer_url", settings.oidc_issuer_url)
    client_id = values.get("oidc_client_id", settings.oidc_client_id)
    secret = values.get("oidc_client_secret")
    new_secret = secret if secret else settings.oidc_client_secret
    enabled = values.get("oidc_enabled", settings.oidc_enabled)

    if issuer and not (issuer.startswith("http://") or issuer.startswith("https://")):
        raise HTTPException(
            status_code=400, detail="Issuer URL must start with http:// or https://"
        )
    default_role = values.get("oidc_default_role", settings.oidc_default_role)
    if default_role not in KNOWN_ROLES or default_role == "admin":
        raise HTTPException(
            status_code=400,
            detail=f"Invalid default role: {default_role!r}. Allowed: {sorted(KNOWN_ROLES)}",
        )
    if enabled and not (issuer and client_id and new_secret):
        raise HTTPException(
            status_code=400,
            detail="Enabling OIDC requires issuer URL, client ID and client secret",
        )

    # Persist to system_settings (secret encrypted at rest) and apply at runtime.
    for key, value in values.items():
        if key == "oidc_client_secret":
            if not value:
                continue  # leave the existing secret untouched
            await set_setting(db, key, value)
            settings.oidc_client_secret = value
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
async def test_oidc_discovery(
    data: OidcTestRequest = OidcTestRequest(),
    current_user: User = Depends(get_current_admin),
):
    """Check that the issuer URL serves a valid OpenID configuration (admin only)."""
    issuer = data.issuer_url or settings.oidc_issuer_url
    if not issuer:
        raise HTTPException(status_code=400, detail="Issuer URL is required")
    try:
        metadata = await oidc_service.discover(issuer)
    except Exception as exc:  # noqa: BLE001 - surfaced to the admin
        raise HTTPException(status_code=400, detail=f"OIDC discovery failed: {exc}")
    return {
        "ok": True,
        "issuer": metadata.get("issuer"),
        "authorization_endpoint": metadata.get("authorization_endpoint"),
        "token_endpoint": metadata.get("token_endpoint"),
        "jwks_uri": metadata.get("jwks_uri"),
    }
