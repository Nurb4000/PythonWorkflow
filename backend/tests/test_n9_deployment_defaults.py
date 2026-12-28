"""N9: production deployment docs and defaults are safe and accurate.

Checks that the production compose override does not publish the database/backend
on the host, requires real secrets, runs the app from the built image without
--reload, and that deployment docs point at files and commands that exist.
"""
from pathlib import Path

import pytest

def _find_repo_file(relative: str) -> Path:
    """Locate a repo-root file in local and flat-container layouts.

    Locally the test lives at <repo>/backend/tests/. In docker compose the
    backend is mounted flat at /app and the repo files this test reads are
    mounted read-only at the filesystem root (see docker-compose.yml).
    """
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def test_prod_compose_requires_secrets_and_hides_ports():
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "SECRET_KEY:?" in compose
    assert "POSTGRES_PASSWORD:?" in compose
    # Postgres and backend must not publish host ports in production.
    assert '5432:5432' not in compose
    assert '8000:8000' not in compose
    assert compose.count("ports: !reset []") >= 2
    # Image-based run with migrations, no dev reload and no source bind mounts.
    assert "--reload" not in compose
    assert "alembic upgrade head" in compose
    assert "volumes: !override" in compose


def test_frontend_dockerfile_uses_locked_install():
    dockerfile = _find_repo_file("Dockerfile.frontend").read_text()
    assert "npm ci" in dockerfile
    assert "npm install" not in dockerfile
    assert "package-lock.json" in dockerfile


def test_production_doc_references_existing_paths_and_commands():
    doc = _find_repo_file("docs/deployment/production.md").read_text()
    assert "docker-compose.prod.yml.example" not in doc
    assert "create_admin" not in doc
    assert "(./backups.md)" not in doc
    assert "(../administration/backups.md)" in doc
    assert "setup_admin.py --show" in doc
    assert "gunicorn" not in doc
    assert "uvicorn app.main:app" in doc
    assert _find_repo_file("docs/administration/backups.md").exists()
    assert _find_repo_file("scripts/setup_admin.py").exists()
    assert _find_repo_file("docker-compose.prod.yml").exists()


@pytest.mark.parametrize(
    "secret",
    ["", "   ", "change-me-in-production", "CHANGE_ME_generate_a_long_random_value"],
)
def test_config_rejects_placeholder_secret_in_production(secret):
    from app.core.config import Settings

    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(secret_key=secret, debug=False)


def test_config_allows_placeholder_secret_in_debug():
    from app.core.config import Settings

    settings = Settings(secret_key="change-me-in-production", debug=True)
    assert settings.debug is True
