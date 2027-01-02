"""Startup configuration validation tests (production fail-fast checks)."""
from pathlib import Path

import pytest

from app.core.config import Settings, validate_startup_config

VALID_SECRET = "s" * 48


def _production(**overrides):
    values = dict(
        environment="production",
        debug=False,
        secret_key=VALID_SECRET,
        rate_limiter_backend="redis",
        redis_url="redis://redis:6379/0",
        cors_origins=["https://workflow.example.com"],
        frontend_url="https://workflow.example.com",
        scheduler_job_store_url="postgresql://workflow_user:workflow_password@postgres:5432/workflow_db",
    )
    values.update(overrides)
    return Settings(**values)


def _find_repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def test_valid_production_config_passes():
    validate_startup_config(_production())


def test_development_environment_skips_production_checks():
    cfg = Settings(environment="development", secret_key="short", rate_limiter_backend="memory")
    validate_startup_config(cfg)


def test_environment_value_is_validated():
    with pytest.raises(ValueError, match="ENVIRONMENT"):
        Settings(environment="staging", secret_key=VALID_SECRET, debug=False)


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"debug": True}, "DEBUG must be False"),
        ({"secret_key": "x" * 31}, "at least 32 characters"),
        ({"rate_limiter_backend": "memory"}, "RATE_LIMITER_BACKEND must be 'redis'"),
        ({"redis_url": None}, "REDIS_URL must be set"),
        ({"cors_origins": ["*"]}, "CORS_ORIGINS must not contain the wildcard"),
        ({"frontend_url": ""}, "FRONTEND_URL must be set"),
        ({"scheduler_job_store_url": "sqlite:///:memory:"}, "SCHEDULER_JOB_STORE_URL"),
        ({"scheduler_job_store_url": "sqlite:////app/backend_data/jobstore.db"}, "SCHEDULER_JOB_STORE_URL"),
        ({"scheduler_job_store_url": ""}, "SCHEDULER_JOB_STORE_URL"),
    ],
)
def test_production_rejects_unsafe_or_missing_settings(overrides, expected):
    with pytest.raises(RuntimeError, match=expected):
        validate_startup_config(_production(**overrides))


def test_all_production_problems_are_reported_together():
    cfg = _production(
        debug=True,
        secret_key="short",
        rate_limiter_backend="memory",
        frontend_url="",
        scheduler_job_store_url="sqlite://",
    )
    with pytest.raises(RuntimeError) as excinfo:
        validate_startup_config(cfg)
    message = str(excinfo.value)
    for text in ("DEBUG", "SECRET_KEY", "RATE_LIMITER_BACKEND", "FRONTEND_URL", "SCHEDULER_JOB_STORE_URL"):
        assert text in message


def test_prod_compose_marks_production_environment():
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "ENVIRONMENT=production" in compose


def test_env_example_documents_environment_switch():
    env_example = _find_repo_file(".env.example").read_text()
    assert "ENVIRONMENT=development" in env_example
