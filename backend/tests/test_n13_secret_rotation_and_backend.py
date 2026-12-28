"""N13: secret rotation and external secret backend.

Covers:
  * SECRET_KEY rotation: previous key decrypts old tokens, re-encryption moves
    stored values to the current key, unreadable tokens are left untouched.
  * Re-encrypting the system_settings secret rows in the database.
  * Optional external secret backend (env and file), including override
    precedence and that the generated bootstrap password stays in the DB.
  * Admin endpoints: secret status (no values), rotate-encryption, rotate
    webhook_secret (conflict when external backend owns the secret).
  * Config validation for SECRET_BACKEND and the rotate_secrets.py script.
"""
import gzip
import hashlib
import json
import os
import py_compile
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import select

from app.api import system_settings as ss
from app.core.config import Settings, settings
from app.models.system_settings import SystemSetting
from app.services.secret_rotation_service import (
    get_secrets_status,
    reencrypt_stored_secrets,
    rotate_webhook_secret,
)
from app.utils import secret_encryption as se


def _admin():
    return SimpleNamespace(role="admin", id=1, username="admin")


def _find_repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


# ------------------------------------------------------------------ #
# Key rotation helpers
# ------------------------------------------------------------------ #

def _use_keys(monkeypatch, current, previous=""):
    monkeypatch.setattr(settings, "secret_key", current)
    monkeypatch.setattr(settings, "secret_key_previous", previous)
    monkeypatch.setattr(settings, "secret_backend", "db")


def test_previous_secret_key_decrypts_and_reencrypt_moves_to_current(monkeypatch):
    _use_keys(monkeypatch, "old-secret-key-value")
    token = se.encrypt_secret("s3cret-value")
    assert token != "s3cret-value"
    assert se.inspect_secret_value(token) == "current_key"

    _use_keys(monkeypatch, "new-secret-key-value", previous="old-secret-key-value")
    assert se.decrypt_secret(token) == "s3cret-value"
    assert se.inspect_secret_value(token) == "previous_key"

    new_token, status = se.reencrypt_secret(token)
    assert status == "rotated"
    assert new_token != token

    # With the old key removed, the rotated token still decrypts.
    monkeypatch.setattr(settings, "secret_key_previous", "")
    assert se.decrypt_secret(new_token) == "s3cret-value"
    assert se.inspect_secret_value(new_token) == "current_key"
    # Re-encrypting an already-current token is a no-op.
    same_token, status = se.reencrypt_secret(new_token)
    assert same_token == new_token
    assert status == "current"


def test_multiple_previous_keys_are_tried(monkeypatch):
    _use_keys(monkeypatch, "key-one")
    token = se.encrypt_secret("value-one")
    _use_keys(monkeypatch, "key-three", previous="key-two, key-one")
    assert se.decrypt_secret(token) == "value-one"
    assert se.inspect_secret_value(token) == "previous_key"


def test_legacy_plaintext_is_encrypted_and_unknown_token_is_left_unchanged(monkeypatch):
    _use_keys(monkeypatch, "current-key")
    encrypted, status = se.reencrypt_secret("legacy-plaintext")
    assert status == "rotated"
    assert encrypted != "legacy-plaintext"
    assert se.decrypt_secret(encrypted) == "legacy-plaintext"

    # A Fernet token made with a key nobody configured must not be overwritten.
    foreign = Fernet(se._derive_key("unknown-key")).encrypt(b"lost").decode()
    assert se.inspect_secret_value(foreign) == "undecryptable"
    unchanged, status = se.reencrypt_secret(foreign)
    assert status == "failed"
    assert unchanged == foreign


@pytest.mark.asyncio
async def test_reencrypt_stored_secrets_rotates_db_rows(db_session, monkeypatch):
    _use_keys(monkeypatch, "old-secret-key")
    await ss.set_setting(db_session, "smtp_password", "smtp-pw")
    await ss.set_setting(db_session, "openai_api_key", "sk-old")

    _use_keys(monkeypatch, "new-secret-key", previous="old-secret-key")
    result = await reencrypt_stored_secrets(db_session)

    assert "smtp_password" in result["rotated"]
    assert "openai_api_key" in result["rotated"]
    assert result["failed"] == []
    assert result["total"] == 2

    # Remove the old key: the stored rows must still decrypt under the new key.
    monkeypatch.setattr(settings, "secret_key_previous", "")
    async with db_session.begin_nested():
        pass
    rows = {
        r.key: r.value
        for r in (
            await db_session.execute(
                select(SystemSetting).where(
                    SystemSetting.key.in_(["smtp_password", "openai_api_key"])
                )
            )
        ).scalars().all()
    }
    assert se.decrypt_secret(rows["smtp_password"]) == "smtp-pw"
    assert se.decrypt_secret(rows["openai_api_key"]) == "sk-old"
    assert se.inspect_secret_value(rows["smtp_password"]) == "current_key"


@pytest.mark.asyncio
async def test_status_reports_encryption_state_without_values(db_session, monkeypatch):
    _use_keys(monkeypatch, "status-key")
    await ss.set_setting(db_session, "smtp_password", "super-secret-value")
    status = await get_secrets_status(db_session)
    assert status["secret_backend"] == "db"
    assert status["secret_key_fingerprint"] == se.secret_key_fingerprint()
    by_key = {item["key"]: item for item in status["secrets"]}
    assert by_key["smtp_password"]["source"] == "database"
    assert by_key["smtp_password"]["encryption"] == "current_key"
    assert by_key["ldap_bind_password"]["source"] == "unset"
    assert "super-secret-value" not in json.dumps(status)


# ------------------------------------------------------------------ #
# External secret backend
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_env_backend_overrides_database_and_supports_prefix(db_session, monkeypatch):
    _use_keys(monkeypatch, "backend-key")
    await ss.set_setting(db_session, "smtp_password", "db-value")
    monkeypatch.setattr(settings, "secret_backend", "env")
    monkeypatch.setattr(settings, "secret_backend_prefix", "PW_")
    monkeypatch.setenv("PW_SMTP_PASSWORD", "env-value")
    monkeypatch.setenv("PW_LDAP_BIND_PASSWORD", "env-ldap")

    assert await ss.get_setting(db_session, "smtp_password", "") == "env-value"
    assert await ss.get_setting(db_session, "ldap_bind_password", "") == "env-ldap"
    # resolve_secret uses the external value even when a stored token exists.
    assert se.resolve_secret("smtp_password", "stored-token") == "env-value"

    # Missing external value falls back to the database value.
    monkeypatch.delenv("PW_LDAP_BIND_PASSWORD")
    assert await ss.get_setting(db_session, "ldap_bind_password", "fallback") == "fallback"


@pytest.mark.asyncio
async def test_db_backend_ignores_external_env_values(db_session, monkeypatch):
    _use_keys(monkeypatch, "backend-key")
    monkeypatch.setenv("SMTP_PASSWORD", "env-value-not-used")
    assert await ss.get_setting(db_session, "smtp_password", "") == ""
    assert se.get_external_secret("smtp_password") is None


@pytest.mark.asyncio
async def test_file_backend_reads_secret_files(db_session, monkeypatch, tmp_path):
    _use_keys(monkeypatch, "backend-key")
    (tmp_path / "smtp_password").write_text("file-value\n")
    monkeypatch.setattr(settings, "secret_backend", "file")
    monkeypatch.setattr(settings, "secret_backend_dir", str(tmp_path))

    assert await ss.get_setting(db_session, "smtp_password", "") == "file-value"
    assert await ss.get_setting(db_session, "anthropic_api_key", "missing-default") == "missing-default"


@pytest.mark.asyncio
async def test_bootstrap_password_is_never_read_from_external_backend(db_session, monkeypatch):
    _use_keys(monkeypatch, "backend-key")
    monkeypatch.setattr(settings, "secret_backend", "env")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "env-attacker")
    assert se.get_external_secret("bootstrap_admin_password") is None
    await ss.set_setting(db_session, "bootstrap_admin_password", "generated-pw")
    raw = await ss.get_setting(db_session, "bootstrap_admin_password", "")
    assert se.decrypt_secret(raw) == "generated-pw"


# ------------------------------------------------------------------ #
# Rotation endpoints/service
# ------------------------------------------------------------------ #

@pytest.mark.asyncio
async def test_rotate_webhook_secret_persists_and_applies(db_session, monkeypatch):
    _use_keys(monkeypatch, "rotate-key")
    monkeypatch.setattr(settings, "webhook_secret", "old-secret")
    new_value = await rotate_webhook_secret(db_session)
    assert new_value != "old-secret"
    assert settings.webhook_secret == new_value

    raw = await ss.get_setting(db_session, "webhook_secret", "")
    assert raw != new_value  # stored encrypted
    assert se.decrypt_secret(raw) == new_value


@pytest.mark.asyncio
async def test_rotate_endpoint_and_permissions(db_session, monkeypatch):
    _use_keys(monkeypatch, "rotate-key")

    with pytest.raises(HTTPException) as exc:
        await ss.get_secrets_status_endpoint(current_user=SimpleNamespace(role="user"), db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await ss.rotate_secret_encryption(current_user=SimpleNamespace(role="user"), db=db_session)
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        await ss.rotate_generated_secret({"key": "openai_api_key"}, current_user=_admin(), db=db_session)
    assert exc.value.status_code == 400

    rotated = await ss.rotate_generated_secret({"key": "webhook_secret"}, current_user=_admin(), db=db_session)
    assert rotated["key"] == "webhook_secret"
    assert rotated["value"]

    status = await ss.get_secrets_status_endpoint(current_user=_admin(), db=db_session)
    assert status["secret_backend"] == "db"
    assert "value" not in json.dumps(status)

    # External backend owns webhook_secret -> rotation is refused (409).
    monkeypatch.setattr(settings, "secret_backend", "env")
    monkeypatch.setenv("WEBHOOK_SECRET", "external-secret")
    with pytest.raises(HTTPException) as exc:
        await ss.rotate_generated_secret({"key": "webhook_secret"}, current_user=_admin(), db=db_session)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_rotate_encryption_endpoint_returns_key_names(db_session, monkeypatch):
    _use_keys(monkeypatch, "old-key")
    await ss.set_setting(db_session, "imap_password", "imap-pw")
    _use_keys(monkeypatch, "new-key", previous="old-key")
    result = await ss.rotate_secret_encryption(current_user=_admin(), db=db_session)
    assert "imap_password" in result["rotated"]
    assert result["failed"] == []
    assert "imap-pw" not in json.dumps(result)


# ------------------------------------------------------------------ #
# Config and script
# ------------------------------------------------------------------ #

def test_secret_backend_config_validation():
    assert Settings(debug=True, secret_key="x", secret_backend="ENV").secret_backend == "env"
    assert Settings(debug=True, secret_key="x", secret_backend="file").secret_backend == "file"
    assert Settings(debug=True, secret_key="x", secret_backend="db").secret_backend == "db"
    with pytest.raises(ValueError, match="SECRET_BACKEND"):
        Settings(debug=True, secret_key="x", secret_backend="vault")


def test_rotate_secrets_script_compiles_and_documents_modes():
    script = _find_repo_file("scripts/rotate_secrets.py")
    text = script.read_text()
    compile(text, str(script), "exec")  # syntax check without writing __pycache__
    assert os.access(script, os.X_OK)
    assert _find_repo_file("scripts/rotate_secrets.py").name == "rotate_secrets.py"
    assert "--status" in text
    assert "--reencrypt" in text
    assert "SECRET_KEY_PREVIOUS" in text


def test_secret_rotation_docs_cover_rotation_and_external_backend():
    doc = _find_repo_file("docs/deployment/production.md").read_text()
    for expected in (
        "SECRET_KEY_PREVIOUS",
        "scripts/rotate_secrets.py --reencrypt",
        "SECRET_BACKEND",
        "SECRET_BACKEND_DIR",
        "SECRET_BACKEND_PREFIX",
        "/settings/secrets/rotate-encryption",
        "bootstrap",
    ):
        assert expected in doc, f"production.md must mention {expected!r}"
    env_example = _find_repo_file(".env.example").read_text()
    for expected in ("SECRET_KEY_PREVIOUS", "SECRET_BACKEND", "SECRET_BACKEND_DIR", "SECRET_BACKEND_PREFIX"):
        assert expected in env_example
