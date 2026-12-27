"""Regression tests for finding N2: AI/LLM settings were not persisted across restart.

Before the fix, ``PUT /settings/ai`` mutated only the in-memory ``settings`` object
and never called ``set_setting``; an admin's provider/model/API-key edits reverted to
env defaults on every restart. This suite verifies the four halves of the fix:

* persistence  -- ``update_ai_settings`` writes every field into ``system_settings``;
* encryption   -- the two API keys are stored encrypted at rest (in SECRET_SETTING_KEYS);
* masking      -- the masked "***" placeholder returned by GET is never written back;
* reload       -- ``load_ai_overrides`` (called at startup in main.py) restores the
                  persisted values, decrypting the keys, so config survives a restart.

Direct function calls exercise persistence/reload against ``db_session``; a TestClient
block exercises the HTTP surface (admin gate, masked GET, round-trip through the app).
"""
import copy

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings as app_settings
from app.api import system_settings as ss
from app.models.system_settings import SystemSetting
from app.utils.secret_encryption import encrypt_secret, decrypt_secret, SECRET_SETTING_KEYS


# --- isolation: save/restore the global settings object around each test ----------

_AI_FIELDS = (
    "ai_provider", "openai_model", "openai_base_url",
    "anthropic_model", "anthropic_base_url", "ai_fallback_providers",
    "openai_api_key", "anthropic_api_key",
)


@pytest.fixture(autouse=True)
def _reset_ai_settings():
    saved = {f: getattr(app_settings, f) for f in _AI_FIELDS}
    yield
    for f, v in saved.items():
        setattr(app_settings, f, v)


@pytest.fixture
def admin_client():
    """TestClient with get_current_user pinned to an admin.

    ``get_db`` is intentionally NOT overridden: TestClient runs the ASGI app on its
    own event loop, so binding it to the pytest-bound ``db_session`` raises a
    cross-loop error (500). The app's real session factory points at the same test
    DB (conftest sets DATABASE_URL), so HTTP writes are visible to load_ai_overrides.
    """
    from app.main import app
    from app.api.auth import get_current_user

    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_user] = lambda: _admin()

    c = TestClient(app, raise_server_exceptions=False)
    try:
        yield c
    finally:
        app.dependency_overrides.clear()


def _admin():
    from types import SimpleNamespace
    return SimpleNamespace(id=1, role="admin", username="admin")


async def _read(db, key):
    from sqlalchemy import select
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == key))).scalar_one_or_none()
    return row.value if row else None


# --- persistence ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_ai_keys_are_encrypted_at_rest(db_session):
    assert "openai_api_key" in SECRET_SETTING_KEYS
    assert "anthropic_api_key" in SECRET_SETTING_KEYS


@pytest.mark.asyncio
async def test_update_persists_all_fields(db_session):
    await ss.update_ai_settings(
        ai_provider="openai",
        openai_api_key="sk-openai-123",
        openai_model="gpt-4o",
        openai_base_url="https://api.openai.com/v1",
        anthropic_api_key="sk-anthropic-456",
        anthropic_model="claude-sonnet-5-5",
        anthropic_base_url="https://api.anthropic.com/v1",
        ai_fallback_providers="openai,anthropic",
        current_user=_admin(),
        db=db_session,
    )

    assert await _read(db_session, "ai_provider") == "openai"
    assert await _read(db_session, "openai_model") == "gpt-4o"
    assert await _read(db_session, "openai_base_url") == "https://api.openai.com/v1"
    assert await _read(db_session, "anthropic_model") == "claude-sonnet-5-5"
    assert await _read(db_session, "anthropic_base_url") == "https://api.anthropic.com/v1"
    assert await _read(db_session, "ai_fallback_providers") == "openai,anthropic"


@pytest.mark.asyncio
async def test_api_keys_stored_encrypted_not_plaintext(db_session):
    await ss.update_ai_settings(
        ai_provider="openai", openai_api_key="sk-openai-secret",
        anthropic_api_key="sk-anthropic-secret", current_user=_admin(), db=db_session,
    )

    stored_open = await _read(db_session, "openai_api_key")
    stored_anth = await _read(db_session, "anthropic_api_key")
    # Not stored in cleartext...
    assert stored_open != "sk-openai-secret"
    assert stored_anth != "sk-anthropic-secret"
    # ...but decrypts back to the original value.
    assert decrypt_secret(stored_open) == "sk-openai-secret"
    assert decrypt_secret(stored_anth) == "sk-anthropic-secret"


@pytest.mark.asyncio
async def test_masked_placeholder_not_persisted(db_session):
    # Simulates the GET->edit->PUT round-trip where the client echoes back "***".
    await ss.update_ai_settings(
        ai_provider="llama_cpp",
        openai_api_key="***",   # masked placeholder from GET /settings
        anthropic_api_key="***",
        current_user=_admin(),
        db=db_session,
    )

    # A blank/placeholder key must not be written as an encrypted empty string.
    assert await _read(db_session, "openai_api_key") in (None, "")
    assert await _read(db_session, "anthropic_api_key") in (None, "")
    # Non-secret fields still persisted.
    assert await _read(db_session, "ai_provider") == "llama_cpp"


# --- reload / restart -------------------------------------------------------------

@pytest.mark.asyncio
async def test_load_restores_persisted_values_across_restart(db_session):
    await ss.update_ai_settings(
        ai_provider="anthropic",
        openai_api_key="sk-openai-xyz",
        openai_model="gpt-4o-mini",
        openai_base_url="https://example.com/v1",
        anthropic_api_key="sk-anthropic-xyz",
        anthropic_model="claude-3-5-sonnet",
        anthropic_base_url="https://example.com/anthropic",
        ai_fallback_providers="anthropic,openai",
        current_user=_admin(),
        db=db_session,
    )

    # Simulate a restart: clear the in-memory overrides, then run the startup loader.
    for f in _AI_FIELDS:
        setattr(app_settings, f, "" if "key" in f else "llama_cpp")

    await ss.load_ai_overrides()

    assert app_settings.ai_provider == "anthropic"
    assert app_settings.openai_model == "gpt-4o-mini"
    assert app_settings.openai_base_url == "https://example.com/v1"
    assert app_settings.anthropic_model == "claude-3-5-sonnet"
    assert app_settings.anthropic_base_url == "https://example.com/anthropic"
    assert app_settings.ai_fallback_providers == "anthropic,openai"
    # Keys decrypted for runtime use.
    assert app_settings.openai_api_key == "sk-openai-xyz"
    assert app_settings.anthropic_api_key == "sk-anthropic-xyz"


@pytest.mark.asyncio
async def test_load_defaults_when_no_rows(db_session):
    # No persisted rows: loader must not touch env/config defaults.
    original = app_settings.ai_provider
    await ss.load_ai_overrides()
    assert app_settings.ai_provider == original


# --- HTTP surface -----------------------------------------------------------------

@pytest.mark.asyncio
async def test_http_put_then_get_masks_key_and_reloads(admin_client):
    # PUT persists (200).
    r = admin_client.put(
        "/settings/ai",
        params={
            "ai_provider": "openai",
            "openai_api_key": "sk-http-key",
            "openai_model": "gpt-4o",
            "anthropic_api_key": "sk-http-anth",
        },
    )
    assert r.status_code == 200, r.text

    # GET masks the API keys.
    got = admin_client.get("/settings").json()
    assert got["openai_api_key"] == "***"
    assert got["anthropic_api_key"] == "***"
    assert got["ai_provider"] == "openai"

    # A simulated restart restores the effective config from the DB.
    # TestClient ran the ASGI app on its own event loop, binding pooled
    # asyncpg connections to that loop; dispose so load_ai_overrides opens a
    # fresh connection on this (pytest) loop instead of "attached to a different loop".
    from app.core.database import engine as app_engine
    await app_engine.dispose()

    for f in _AI_FIELDS:
        setattr(app_settings, f, "" if "key" in f else "llama_cpp")
    await ss.load_ai_overrides()
    assert app_settings.openai_api_key == "sk-http-key"
    assert app_settings.ai_provider == "openai"
