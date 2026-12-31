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


def test_prod_compose_uses_single_worker_and_passes_env_file():
    """H5: one worker by default (no duplicate scheduler/IMAP/rate limits).
    H6: repo-root .env reaches the backend container."""
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "--workers 4" not in compose
    assert "--workers ${BACKEND_WORKERS:-1}" in compose
    assert "env_file:" in compose
    assert "path: .env" in compose
    assert "required: false" in compose


def test_backend_image_creates_runtime_dirs_as_workflow():
    """H7: uploaded/backend data volumes must not start root-owned."""
    dockerfile = _find_repo_file("Dockerfile.backend").read_text()
    mkdir_at = dockerfile.index("mkdir -p /app/uploads /app/backend_data")
    chown_at = dockerfile.index("chown -R workflow:workflow /app")
    user_at = dockerfile.index("USER workflow")
    assert mkdir_at < chown_at < user_at
    backup = _find_repo_file("scripts/backup.sh").read_text()
    assert "mkdir -p /app/uploads" not in backup


def test_frontend_healthcheck_does_not_use_curl():
    """nginx:alpine has no curl; the healthcheck must use busybox wget."""
    dockerfile = _find_repo_file("Dockerfile.frontend").read_text()
    assert "curl -f" not in dockerfile
    assert "wget -q -O /dev/null http://localhost/" in dockerfile

def test_backend_healthcheck_uses_readiness_not_health():
    """/health always returns 200; /readiness returns 503 when the DB is down."""
    dockerfile = _find_repo_file("Dockerfile.backend").read_text()
    health_at = dockerfile.index("HEALTHCHECK")
    health_block = dockerfile[health_at:]
    assert "http://localhost:8000/readiness" in health_block
    assert "/health'" not in health_block
    assert "/health\"" not in health_block
    assert "/health)" not in health_block


def test_frontend_waits_for_healthy_backend():
    """Frontend depends_on must wait for the backend healthcheck."""
    compose = _find_repo_file("docker-compose.yml").read_text()
    frontend = compose.split("  frontend:", 1)[1].split("  llama_cpp:", 1)[0]
    assert "depends_on:" in frontend
    assert "backend:" in frontend
    assert "condition: service_healthy" in frontend


def test_dev_compose_defaults_are_local_only_and_pinned():
    """Ops #10: dev compose binds Postgres to loopback, defaults DEBUG off,
    requires SECRET_KEY and pins floating image tags."""
    compose = _find_repo_file("docker-compose.yml").read_text()
    assert "image: postgres:15.10-alpine" in compose
    assert "image: ghcr.io/ggml-org/llama.cpp:server-b7205" in compose
    assert "ghcr.io/ggerganov/llama.cpp:server" not in compose
    assert "127.0.0.1:${POSTGRES_PORT:-5432}:5432" in compose
    assert '"5432:5432"' not in compose
    assert "DEBUG=True" not in compose
    assert "DEBUG=${DEBUG:-False}" in compose
    assert "${SECRET_KEY:?" in compose

    prod = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "image: redis:7.4-alpine" in prod
    assert "redis:7-alpine" not in prod


def test_dev_compose_docs_explain_local_defaults():
    doc = _find_repo_file("docs/docker-deployment.md").read_text()
    readme = _find_repo_file("README.md").read_text()
    assert "127.0.0.1:5432" in doc
    assert "DEBUG` defaults to `False`" in doc
    assert "SECRET_KEY" in readme
    assert "DEBUG=False" in doc
