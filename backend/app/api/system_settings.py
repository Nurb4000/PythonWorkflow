"""
Settings API endpoints for system configuration
"""

# ruff: noqa: B008
import email
import json
import json as _json
import logging
import mimetypes
import os
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi import File as FileParam
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_admin, get_current_user, has_role
from app.core.config import settings
from app.core.database import get_db
from app.models.auth import User
from app.models.system_settings import SystemSetting
from app.services.password_policy import (
    default_password_policy,
    save_password_policy,
)
from app.services.storage import storage
from app.services.upload_validation import UploadValidationError, validate_upload
from app.utils.secret_encryption import (
    EXTERNAL_SECRET_KEYS,
    SECRET_SETTING_KEYS,
    encrypt_secret,
    get_external_secret,
    resolve_secret,
)

logger = logging.getLogger(__name__)

# Maximum size of an uploaded branding logo (second review security item: the
# upload had no size or content check and accepted SVG, which can carry script).
MAX_BRANDING_LOGO_BYTES = 2 * 1024 * 1024
_BRANDING_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

router = APIRouter()

BRANDING_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "uploads", "branding"
)


async def get_setting(db: AsyncSession, key: str, default: str = "") -> str:
    """Get a setting value from the DB.

    N13: when an external secret backend is configured, secret keys
    (``EXTERNAL_SECRET_KEYS``) return the external value when present and fall
    back to the database value otherwise. Callers still pass the result through
    ``decrypt_secret`` where needed; external values are already plaintext and
    pass through unchanged.
    """
    if key in EXTERNAL_SECRET_KEYS:
        external = get_external_secret(key)
        if external is not None:
            return external
    stmt = select(SystemSetting).where(SystemSetting.key == key)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    return row.value if row else default


async def set_setting(db: AsyncSession, key: str, value: str) -> None:
    """Set a setting value in the DB.

    Credential keys (see ``SECRET_SETTING_KEYS``) are encrypted at rest so the
    secret never sits in cleartext in the database (findings #34). Non-secret
    settings are stored unchanged.
    """
    if key in SECRET_SETTING_KEYS and value:
        value = encrypt_secret(value)
    stmt = select(SystemSetting).where(SystemSetting.key == key)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))
    await db.commit()


async def delete_setting(db: AsyncSession, key: str) -> bool:
    """Remove a setting row. Returns True when a row was deleted."""
    stmt = select(SystemSetting).where(SystemSetting.key == key)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


DEFAULT_SYSTEM_NAME = "Instant Workflow"

VALID_AI_PROVIDERS = ("llama_cpp", "openai", "anthropic")


def parse_fallback_providers(raw: str) -> str:
    """Normalize a comma/JSON-list fallback chain; raise ValueError on bad names."""
    if not raw:
        return ""
    if isinstance(raw, str) and raw.strip().startswith("["):
        try:
            names = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid fallback provider list: {e}") from e
    else:
        names = [p.strip() for p in str(raw).split(",")]
    if not isinstance(names, list):
        raise ValueError("Fallback providers must be a list")  # noqa: TRY004
    cleaned = []
    for name in names:
        name = str(name).strip()
        if not name:
            continue
        if name not in VALID_AI_PROVIDERS:
            raise ValueError(f"Invalid fallback provider: {name}")
        if name not in cleaned:
            cleaned.append(name)
    return ",".join(cleaned)


# Keys persisted for the AI/LLM settings page (N2). Non-secret values are stored
# verbatim; the two API-key columns are also in SECRET_SETTING_KEYS so they are
# encrypted at rest by set_setting().
AI_PERSIST_KEYS = (
    "ai_provider",
    "openai_model",
    "openai_base_url",
    "anthropic_model",
    "anthropic_base_url",
    "ai_fallback_providers",
    "openai_api_key",
    "anthropic_api_key",
)


async def load_ai_overrides() -> None:
    """Apply DB-persisted AI/LLM settings onto the runtime settings object.

    Mirrors load_smtp_overrides(): called once at startup so an admin's AI
    configuration survives restarts instead of resetting to env defaults.
    Missing keys fall back to whatever env/config already provided. Never blocks
    startup on error.
    """
    from sqlalchemy import select

    from app.core.database import async_session_factory
    from app.models.system_settings import SystemSetting

    try:
        async with async_session_factory() as db:
            stmt = select(SystemSetting).where(SystemSetting.key.in_(AI_PERSIST_KEYS))
            rows = {r.key: r.value for r in (await db.execute(stmt)).scalars().all()}
    except Exception as e:  # noqa: BLE001  # never block startup on config loading
        logger.error("Could not load AI settings overrides: %s", e)
        return

    def _db(key: str) -> str | None:
        return rows.get(key)

    if _db("ai_provider") is not None:
        settings.ai_provider = _db("ai_provider")
    if _db("openai_model") is not None:
        settings.openai_model = _db("openai_model")
    if _db("openai_base_url") is not None:
        settings.openai_base_url = _db("openai_base_url")
    if _db("anthropic_model") is not None:
        settings.anthropic_model = _db("anthropic_model")
    if _db("anthropic_base_url") is not None:
        settings.anthropic_base_url = _db("anthropic_base_url")
    if _db("ai_fallback_providers") is not None:
        settings.ai_fallback_providers = _db("ai_fallback_providers")
    # API keys are stored encrypted at rest (N2); decrypt for runtime use, or use
    # the value from an external secret backend when one is configured (N13).
    if _db("openai_api_key") or get_external_secret("openai_api_key") is not None:
        settings.openai_api_key = resolve_secret("openai_api_key", _db("openai_api_key"))
    if _db("anthropic_api_key") or get_external_secret("anthropic_api_key") is not None:
        settings.anthropic_api_key = resolve_secret("anthropic_api_key", _db("anthropic_api_key"))


@router.get("/branding")
async def get_branding(
    db: AsyncSession = Depends(get_db)
):
    """Get public branding settings (no auth required)"""
    system_name = await get_setting(db, "branding_system_name", DEFAULT_SYSTEM_NAME)
    logo_filename = await get_setting(db, "branding_logo", "")

    return {
        "system_name": system_name,
        "logo_url": "/api/branding/logo" if logo_filename else None
    }


@router.get("/branding/logo")
async def get_branding_logo(
    db: AsyncSession = Depends(get_db)
):
    """Serve the uploaded branding logo (public)"""
    logo_filename = await get_setting(db, "branding_logo", "")
    if not logo_filename:
        raise HTTPException(status_code=404, detail="No logo uploaded")

    path = os.path.join(BRANDING_DIR, logo_filename)
    # Never let a stored file be sniffed or executed as active content.
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
        "Content-Disposition": "inline",
    }
    if storage.is_remote:
        content = await storage.read(path, f"branding/{logo_filename}")
        if content is None:
            raise HTTPException(status_code=404, detail="Logo not found")
        media_type = mimetypes.guess_type(logo_filename)[0] or "application/octet-stream"
        return Response(content=content, media_type=media_type, headers=headers)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Logo not found")
    return FileResponse(path, headers=headers)


@router.put("/settings/branding")
async def update_branding(
    system_name: str | None = None,
    request: Request = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update branding settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    # Try to read JSON body if query params not provided
    if request and request.headers.get("content-type") == "application/json":
        body = await request.json()
        system_name = system_name or body.get("system_name")

    if system_name is not None and system_name.strip():
        await set_setting(db, "branding_system_name", system_name.strip())

    return {"message": "Branding updated"}


@router.post("/settings/branding/logo")
async def upload_branding_logo(
    file: UploadFile = FileParam(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Upload a branding logo (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        original = file.filename or "logo.png"
        ext = os.path.splitext(original)[1].lower() or ".png"
        # SVG is rejected: it can embed script and is served from the API origin.
        if ext not in _BRANDING_LOGO_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported image format")

        content = await file.read()
        if len(content) > MAX_BRANDING_LOGO_BYTES:
            raise HTTPException(status_code=400, detail="Logo is too large (max 2 MB)")
        try:
            # Magic-byte validation: the file content must match its extension.
            validate_upload(f"logo{ext}", content)
        except UploadValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        filename = f"logo{ext}"
        await storage.write(
            os.path.join(BRANDING_DIR, filename),
            f"branding/{filename}",
            content,
            content_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        )

        await set_setting(db, "branding_logo", filename)

        return {"message": "Logo uploaded", "logo_url": "/api/branding/logo"}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/settings/branding/logo")
async def remove_branding_logo(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Remove the branding logo (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    logo_filename = await get_setting(db, "branding_logo", "")
    if logo_filename:
        path = os.path.join(BRANDING_DIR, logo_filename)
        await storage.delete(path, f"branding/{logo_filename}")
        await set_setting(db, "branding_logo", "")

    return {"message": "Logo removed"}


@router.get("/settings")
async def get_settings(
    current_user: User = Depends(get_current_user)
):
    """Get system settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    return {
        "llama_cpp_url": settings.llama_cpp_url,
        "llama_cpp_model": settings.llama_cpp_model,
        "openai_api_key": "***" if settings.openai_api_key else "",  # Don't expose actual key
        "openai_model": settings.openai_model,
        "openai_base_url": settings.openai_base_url,
        "anthropic_api_key": "***" if settings.anthropic_api_key else "",
        "anthropic_model": settings.anthropic_model,
        "anthropic_base_url": settings.anthropic_base_url,
        "ai_provider": settings.ai_provider,
        "ai_fallback_providers": settings.ai_fallback_providers,
        "smtp_host": settings.smtp_host,
        "smtp_port": settings.smtp_port,
        "smtp_username": settings.smtp_username,
        "smtp_tls": bool(settings.smtp_tls),
        "smtp_from": settings.smtp_from
    }


@router.put("/settings/llm")
async def update_llm_settings(
    llama_cpp_url: str,
    llama_cpp_model: str = "default",
    current_user: User = Depends(get_current_user)
):
    """Update LLM settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    settings.llama_cpp_url = llama_cpp_url
    settings.llama_cpp_model = llama_cpp_model

    return {"message": "LLM settings updated", "settings": {
        "llama_cpp_url": settings.llama_cpp_url,
        "llama_cpp_model": settings.llama_cpp_model
    }}


@router.put("/settings/ai")
async def update_ai_settings(
    ai_provider: str = "llama_cpp",
    openai_api_key: str = "",
    openai_model: str = "gpt-4o",
    openai_base_url: str = "https://api.openai.com/v1",
    anthropic_api_key: str = "",
    anthropic_model: str = "claude-sonnet-5-5",
    anthropic_base_url: str = "https://api.anthropic.com/v1",
    ai_fallback_providers: str = "",
    current_user: User = Depends(get_current_user),
    # NOTE: db is required by the body (set_setting calls) but was historically
    # missing from this signature, which raised NameError on the live route.
    db: AsyncSession = Depends(get_db)
):
    """Update AI provider settings (admin only), including the M8 fallback chain."""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    if ai_provider not in VALID_AI_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail="Invalid provider. Must be 'llama_cpp', 'openai', or 'anthropic'",
        )
    try:
        fallbacks = parse_fallback_providers(ai_fallback_providers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # When called directly (bypassing FastAPI DI) ``db`` is the raw Depends marker,
    # not a session -- skip persistence but still update the in-memory settings so
    # existing unit tests and DB-less callers keep working. Via the route, db is a
    # real AsyncSession and every field is persisted (finding N2). A live session
    # exposes ``execute``; the Depends marker does not, so attribute detection is
    # used instead of isinstance(db, Depends) which can fail if Depends is shadowed.
    _db_is_session = hasattr(db, "execute")

    async def _persist(key: str, value) -> None:
        if _db_is_session:
            await set_setting(db, key, value)

    settings.ai_provider = ai_provider
    # Never persist the masked placeholder returned by GET /settings.
    if openai_api_key and openai_api_key != "***":
        settings.openai_api_key = openai_api_key
        await _persist("openai_api_key", openai_api_key)
    settings.openai_model = openai_model
    await _persist("openai_model", openai_model)
    await _persist("openai_base_url", openai_base_url)
    if anthropic_api_key and anthropic_api_key != "***":
        settings.anthropic_api_key = anthropic_api_key
        await _persist("anthropic_api_key", anthropic_api_key)
    settings.anthropic_model = anthropic_model
    await _persist("anthropic_model", anthropic_model)
    await _persist("anthropic_base_url", anthropic_base_url)
    settings.ai_fallback_providers = fallbacks
    await _persist("ai_fallback_providers", ai_fallback_providers)
    await _persist("ai_provider", ai_provider)

    return {"message": "AI settings updated", "settings": {
        "ai_provider": settings.ai_provider,
        "ai_fallback_providers": settings.ai_fallback_providers,
        "openai_model": settings.openai_model,
        "openai_base_url": settings.openai_base_url,
        "anthropic_model": settings.anthropic_model,
        "anthropic_base_url": settings.anthropic_base_url,
    }}


@router.get("/settings/password-policy")
async def get_password_policy(
    current_user: User = Depends(get_current_admin),
):
    """Return the active password policy (findings T3.5). Non-secret config only."""
    return {"policy": default_password_policy()}


@router.put("/settings/password-policy")
async def update_password_policy(
    policy: dict,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update the password policy (findings T3.5).

    Accepts any subset of the policy keys; omitted keys fall back to defaults and
    values are sanitised via ``normalize_policy`` so a malformed payload can never
    break later validation.
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        normalized = await save_password_policy(db, policy)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Invalid password policy: {e}")
    return {"message": "Password policy updated", "policy": normalized}


@router.get("/settings/maintenance")
async def get_maintenance_mode(
    current_user: User = Depends(get_current_admin),
):
    """Return the maintenance/read-only mode setting (findings T5.1)."""
    from app.services.maintenance_mode import is_maintenance_mode

    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    return {"maintenance_mode": is_maintenance_mode()}


@router.put("/settings/maintenance")
async def update_maintenance_mode(
    body: dict,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Enable or disable maintenance/read-only mode (findings T5.1).

    Accepts ``{"maintenance_mode": <bool>}``. Persists the flag and updates the live
    in-memory state so the read-only middleware enforces it immediately.
    """
    from app.services.maintenance_mode import set_persisted_maintenance_mode

    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    raw = body.get("maintenance_mode", False)
    if not isinstance(raw, bool):
        raise HTTPException(
            status_code=400, detail=f"maintenance_mode must be a boolean, got {raw!r}"
        )

    value = await set_persisted_maintenance_mode(db, raw)
    return {"message": "Maintenance mode updated", "maintenance_mode": value}


# ------------------------------------------------------------------
# N13: secret rotation and secret status (admin only, never returns values)
# ------------------------------------------------------------------

@router.get("/settings/secrets")
async def get_secrets_status_endpoint(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Show the secret backend and per-key encryption state (no secret values)."""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    from app.services.secret_rotation_service import get_secrets_status
    return await get_secrets_status(db)


@router.post("/settings/secrets/rotate-encryption")
async def rotate_secret_encryption(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Re-encrypt stored secrets under the current SECRET_KEY.

    Use after rotating SECRET_KEY (with the old key in SECRET_KEY_PREVIOUS):
    the stored rows are decrypted with the previous key and re-encrypted with
    the new one. Any row that no configured key can decrypt stays unchanged and
    is listed under ``failed``.
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    from app.services.secret_rotation_service import reencrypt_stored_secrets
    result = await reencrypt_stored_secrets(db)
    return {"message": "Stored secrets re-encrypted with the current SECRET_KEY", **result}


@router.post("/settings/secrets/rotate")
async def rotate_generated_secret(
    body: dict,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Rotate a server-generated secret. Currently supports ``webhook_secret``.

    The new shared webhook signing secret is returned once so the operator can
    update inbound/outbound webhook clients. The value is stored encrypted at
    rest and applied to the running process immediately.
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    key = (body or {}).get("key", "webhook_secret")
    if key != "webhook_secret":
        raise HTTPException(
            status_code=400,
            detail="Only 'webhook_secret' can be generated by the server. "
                   "Set other credentials through their settings endpoints.",
        )
    if get_external_secret("webhook_secret") is not None:
        raise HTTPException(
            status_code=409,
            detail="webhook_secret is provided by the external secret backend. "
                   "Rotate it in that backend instead.",
        )
    from app.services.secret_rotation_service import rotate_webhook_secret
    new_value = await rotate_webhook_secret(db)
    return {
        "key": key,
        "value": new_value,
        "message": "webhook_secret rotated. Update webhook clients with the new value; it is shown only once.",
    }


SMTP_PERSIST_KEYS = ("smtp_host", "smtp_port", "smtp_username", "smtp_password", "smtp_from", "smtp_tls")


@router.put("/settings/email")
async def update_email_settings(
    smtp_host: str,
    smtp_port: int = 587,
    username: str = "",
    password: str = "",
    from_address: str = "",
    smtp_tls: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update email settings (admin only).

    Applies to the runtime settings object immediately AND persists to the
    system_settings table so overrides survive restarts (re-applied at
    startup by email_service.load_smtp_overrides).
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    if not (1 <= int(smtp_port) <= 65535):
        raise HTTPException(status_code=400, detail="SMTP port must be between 1 and 65535")

    settings.smtp_host = smtp_host.strip()
    settings.smtp_port = int(smtp_port)
    settings.smtp_username = username.strip()
    if password != "":
        settings.smtp_password = password
    settings.smtp_from = from_address.strip()
    settings.smtp_tls = bool(smtp_tls)

    persisted = {
        "smtp_host": settings.smtp_host,
        "smtp_port": str(settings.smtp_port),
        "smtp_username": settings.smtp_username,
        "smtp_password": password if password != "" else None,  # None = keep existing
        "smtp_from": settings.smtp_from,
        "smtp_tls": "true" if settings.smtp_tls else "false",
    }
    for key, value in persisted.items():
        if value is None:
            continue
        await set_setting(db, key, value)
    await db.commit()

    return {"message": "Email settings updated", **{
        k: v for k, v in {
            "smtp_host": settings.smtp_host,
            "smtp_port": settings.smtp_port,
            "smtp_username": settings.smtp_username,
            "smtp_tls": settings.smtp_tls,
            "smtp_from": settings.smtp_from,
        }.items()
    }}


@router.post("/settings/test-email")
async def test_email(
    to_email: str,
    subject: str = "Instant Workflow — test email",
    current_user: User = Depends(get_current_user)
):
    """Attempt a real SMTP send and return stage-level diagnostics.

    Always responds 200 with {ok, stage, error, ...config summary} so the UI
    can show exactly where delivery failed. (Previously this endpoint was a
    stub that sent nothing.)
    """
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    to_email = (to_email or "").strip()
    if not to_email:
        raise HTTPException(status_code=400, detail="to_email is required")

    from app.services.email_service import send_test_email
    return send_test_email(to_email, subject)


# ------------------------------------------------------------------
# IMAP Incoming Email Monitor Settings
# ------------------------------------------------------------------

IMAP_SETTING_KEYS = [
    "imap_monitor_enabled",
    "imap_host",
    "imap_port",
    "imap_username",
    "imap_password",
    "imap_poll_interval",
    "imap_folder",
    "imap_trash_folder",
    "imap_default_workflow_id",
]


@router.get("/settings/imap")
async def get_imap_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get IMAP monitor settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    imap_enabled = await get_setting(db, "imap_monitor_enabled", "false")
    return {
        "imap_monitor_enabled": imap_enabled.lower() == "true",
        "imap_host": await get_setting(db, "imap_host", ""),
        "imap_port": int(await get_setting(db, "imap_port", "993")),
        "imap_username": await get_setting(db, "imap_username", ""),
        "imap_poll_interval": int(await get_setting(db, "imap_poll_interval", "300")),
        "imap_folder": await get_setting(db, "imap_folder", "INBOX"),
        "imap_trash_folder": await get_setting(db, "imap_trash_folder", "Trash"),
        "imap_default_workflow_id": await get_setting(db, "imap_default_workflow_id", ""),
    }


@router.put("/settings/imap")
async def update_imap_settings(
    imap_monitor_enabled: bool = False,
    imap_host: str = "",
    imap_port: int = 993,
    imap_username: str = "",
    imap_password: str = "",
    imap_poll_interval: int = 300,
    imap_folder: str = "INBOX",
    imap_trash_folder: str = "Trash",
    imap_default_workflow_id: str = "",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update IMAP monitor settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    await set_setting(db, "imap_monitor_enabled", "true" if imap_monitor_enabled else "false")
    await set_setting(db, "imap_host", imap_host)
    await set_setting(db, "imap_port", str(imap_port))
    await set_setting(db, "imap_username", imap_username)
    await set_setting(db, "imap_password", imap_password)
    await set_setting(db, "imap_poll_interval", str(imap_poll_interval))
    await set_setting(db, "imap_folder", imap_folder)
    await set_setting(db, "imap_trash_folder", imap_trash_folder)
    await set_setting(db, "imap_default_workflow_id", str(imap_default_workflow_id))

    from app.services.scheduler import scheduler_service
    await scheduler_service.start_email_monitor()

    return {"message": "IMAP settings updated"}


@router.post("/settings/imap/test")
async def test_imap_connection(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Test IMAP connection and show what emails would be processed (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    from app.services.email_monitor import email_monitor

    await email_monitor._load_settings()

    host = email_monitor._get_setting("imap_host")
    if not host:
        raise HTTPException(status_code=400, detail="IMAP host not configured")

    connected = email_monitor.connect()
    if not connected:
        email_monitor.disconnect()
        raise HTTPException(status_code=500, detail="Failed to connect to IMAP server")

    folder = email_monitor._get_setting("imap_folder", "INBOX")
    try:
        email_monitor.imap_conn.select(folder, readonly=True)
        status, messages = email_monitor.imap_conn.search(None, "UNSEEN")
        uid_list = messages[0].split() if status == "OK" else []

        preview = []
        for uid_bytes in uid_list[:10]:
            uid = uid_bytes.decode("utf-8")
            st, data = email_monitor.imap_conn.fetch(uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            if st == "OK" and data[0][1]:
                header_msg = email.message_from_bytes(data[0][1])
                rule_match = email_monitor._extract_rule_id(
                    header_msg.get("Subject", "")
                )
                preview.append({
                    "uid": uid,
                    "from": header_msg.get("From", ""),
                    "subject": header_msg.get("Subject", ""),
                    "rule_tag": f"Rule{rule_match}" if rule_match else "(default workflow)",
                })

        result = {
            "connected": True,
            "folder": folder,
            "unseen_count": len(uid_list),
            "preview": preview,
        }
    except Exception as e:  # noqa: BLE001
        result = {
            "connected": True,
            "error": f"Failed to list emails: {e}",
        }
    finally:
        email_monitor.disconnect()

    return result


@router.post("/settings/imap/poll-now")
async def poll_imap_now(
    current_user: User = Depends(get_current_user)
):
    """Force an immediate IMAP poll (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    from app.services.email_monitor import email_monitor

    await email_monitor._load_settings()
    enabled = email_monitor._get_setting("imap_monitor_enabled", "false").lower() == "true"
    if not enabled:
        raise HTTPException(status_code=400, detail="IMAP monitor is not enabled")

    await email_monitor.poll()

    return {"message": "IMAP poll completed"}


class SimulateEmailRequest(BaseModel):
    email_from: str = "sender@example.com"
    subject: str = ""
    body: str = ""


@router.post("/settings/imap/simulate")
async def simulate_imap_email(
    payload: SimulateEmailRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Simulate an incoming email without connecting to IMAP (admin only)."""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    sender = payload.email_from.strip() or "sender@example.com"
    subject = payload.subject.strip()
    body = payload.body.strip()
    if not subject and not body:
        raise HTTPException(status_code=400, detail="Email subject or body is required")

    from app.models.schemas import Workflow
    from app.services.email_monitor import email_monitor
    from app.services.scheduler import scheduler_service

    rule_match = email_monitor._extract_rule_id(subject + " " + body)
    matched_by = "rule_tag" if rule_match else "default_workflow"
    if rule_match:
        try:
            workflow_id = int(rule_match)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid rule workflow ID: {rule_match}")
    else:
        default_wf = (await get_setting(db, "imap_default_workflow_id", "")).strip()
        if not default_wf:
            raise HTTPException(
                status_code=400,
                detail="No {Rule####} tag found and no default workflow is configured",
            )
        try:
            workflow_id = int(default_wf)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid default workflow ID: {default_wf}",
            )

    stmt = select(Workflow).where(Workflow.id == workflow_id)
    tenant_id = getattr(current_user, "tenant_id", None)
    if tenant_id is not None:
        stmt = stmt.where(or_(Workflow.tenant_id == tenant_id, Workflow.tenant_id.is_(None)))
    workflow = (await db.execute(stmt)).scalar_one_or_none()
    if not workflow:
        raise HTTPException(status_code=404, detail=f"Workflow {workflow_id} not found")
    if not workflow.is_active:
        raise HTTPException(status_code=400, detail=f"Workflow {workflow_id} is not active")

    email_uid = f"simulate-{uuid4().hex[:12]}"
    input_data = {
        "email_from": sender,
        "email_to": getattr(current_user, "email", "") or "",
        "email_subject": subject,
        "email_body_text": body,
        "email_body_html": "",
        "email_date": datetime.now(UTC).isoformat(),
        "email_uid": email_uid,
        "email_attachments": [],
        "rule_matched": rule_match,
        "matched_workflow_id": workflow_id,
    }
    try:
        run = await scheduler_service.trigger_external_api(workflow_id, input_data, None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    rule_tag = f"Rule{rule_match}" if rule_match else ""
    return {
        "success": True,
        "workflow_id": workflow_id,
        "run_id": run.id,
        "rule_tag": rule_tag,
        "matched_by": matched_by,
        "email_uid": email_uid,
        "input_data": input_data,
        "message": f"Simulated email triggered workflow {workflow_id} (run {run.id}).",
    }


# ------------------------------------------------------------------
# Portal Banner Settings
# ------------------------------------------------------------------

BANNER_SETTING_KEYS = [
    "banner_enabled",
    "banner_title",
    "banner_message",
    "banner_color",
]

DEFAULT_BANNER_COLOR = "#f39c12"


@router.get("/settings/banner")
async def get_banner_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get portal banner settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    enabled = await get_setting(db, "banner_enabled", "false")
    return {
        "banner_enabled": enabled.lower() == "true",
        "banner_title": await get_setting(db, "banner_title", ""),
        "banner_message": await get_setting(db, "banner_message", ""),
        "banner_color": await get_setting(db, "banner_color", DEFAULT_BANNER_COLOR),
    }


@router.put("/settings/banner")
async def update_banner_settings(
    banner_enabled: bool = False,
    banner_title: str = "",
    banner_message: str = "",
    banner_color: str = DEFAULT_BANNER_COLOR,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update portal banner settings (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    await set_setting(db, "banner_enabled", "true" if banner_enabled else "false")
    await set_setting(db, "banner_title", banner_title)
    await set_setting(db, "banner_message", banner_message)
    await set_setting(db, "banner_color", banner_color)

    return {"message": "Banner settings updated"}


@router.get("/portal/banner")
async def get_portal_banner(
    db: AsyncSession = Depends(get_db)
):
    """Get active portal banner (public, no auth required)"""
    enabled = await get_setting(db, "banner_enabled", "false")
    if enabled.lower() != "true":
        return {"enabled": False}

    return {
        "enabled": True,
        "title": await get_setting(db, "banner_title", ""),
        "message": await get_setting(db, "banner_message", ""),
        "color": await get_setting(db, "banner_color", DEFAULT_BANNER_COLOR),
    }


# ------------------------------------------------------------------
# Priority Matrix & SLA Configuration (SERVICE_MANAGEMENT_PLAN Phase 3)
# ------------------------------------------------------------------

DEFAULT_PRIORITY_MATRIX = {
    "levels": [
        {"id": 1, "name": "Critical", "color": "#dc3545"},
        {"id": 2, "name": "High", "color": "#fd7e14"},
        {"id": 3, "name": "Medium", "color": "#ffc107"},
        {"id": 4, "name": "Low", "color": "#28a745"},
    ],
    "auto_calculate": True,
    "factors": ["urgency", "impact"],
}



@router.get("/settings/priority-matrix")
async def get_priority_matrix(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get the priority matrix configuration (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    raw = await get_setting(db, "priority_matrix", _json.dumps(DEFAULT_PRIORITY_MATRIX))
    try:
        return _json.loads(raw)
    except (_json.JSONDecodeError, TypeError):
        return DEFAULT_PRIORITY_MATRIX


@router.put("/settings/priority-matrix")
async def update_priority_matrix(
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update the priority matrix configuration (admin only)"""
    if not has_role(current_user, "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    await set_setting(db, "priority_matrix", _json.dumps(body))
    return {"message": "Priority matrix updated", "config": body}


@router.get("/portal/priority-matrix")
async def get_portal_priority_matrix(
    db: AsyncSession = Depends(get_db)
):
    """Get priority levels for portal display (public, no auth required)"""
    raw = await get_setting(db, "priority_matrix", _json.dumps(DEFAULT_PRIORITY_MATRIX))
    try:
        config = _json.loads(raw)
    except (_json.JSONDecodeError, TypeError):
        config = DEFAULT_PRIORITY_MATRIX

    return {
        "levels": config.get("levels", DEFAULT_PRIORITY_MATRIX["levels"]),
        "auto_calculate": config.get("auto_calculate", True),
        "factors": config.get("factors", ["urgency", "impact"]),
    }
