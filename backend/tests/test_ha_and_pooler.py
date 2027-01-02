"""High availability and connection pooler tests.

Covers Redis Sentinel settings/plumbing, PgBouncer compose service, production
validation and the matching documentation.
"""
from pathlib import Path

import pytest

from app.core.config import Settings, settings, validate_startup_config
from app.services.rate_limiter import RedisRateLimitStore, _parse_sentinel_hosts


def _find_repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def _production(**overrides):
    values = dict(
        environment="production",
        debug=False,
        secret_key="s" * 48,
        rate_limiter_backend="redis",
        redis_url="redis://redis:6379/0",
        cors_origins=["https://workflow.example.com"],
        frontend_url="https://workflow.example.com",
        scheduler_job_store_url="postgresql://u:p@postgres:5432/db",
    )
    values.update(overrides)
    return Settings(**values)


def test_sentinel_hosts_parsing():
    assert _parse_sentinel_hosts("s1:26379, s2:26380") == [("s1", 26379), ("s2", 26380)]
    assert _parse_sentinel_hosts("sentinel.local") == [("sentinel.local", 26379)]
    assert _parse_sentinel_hosts("") == []


def test_sentinel_settings_validation():
    cfg = Settings(
        redis_sentinel_hosts="s1:26379,s2:26380",
        redis_sentinel_master="master1",
        redis_sentinel_password="x",
    )
    assert cfg.redis_sentinel_hosts == "s1:26379,s2:26380"
    assert cfg.redis_sentinel_master == "master1"
    assert Settings().redis_sentinel_hosts == ""
    assert Settings().redis_sentinel_master == "mymaster"
    with pytest.raises(ValueError, match="REDIS_SENTINEL_HOSTS"):
        Settings(redis_sentinel_hosts="sentinel-without-port")
    with pytest.raises(ValueError, match="REDIS_SENTINEL_HOSTS"):
        Settings(redis_sentinel_hosts="s1:notaport")
    with pytest.raises(ValueError, match="REDIS_SENTINEL_HOSTS"):
        Settings(redis_sentinel_hosts=":26379")


def test_production_redis_accepts_sentinel_or_url():
    validate_startup_config(_production())
    sentinel_only = _production(
        redis_url=None,
        redis_sentinel_hosts="sentinel1:26379,sentinel2:26379",
    )
    validate_startup_config(sentinel_only)
    with pytest.raises(RuntimeError, match="REDIS_URL must be set"):
        validate_startup_config(_production(redis_url=None, redis_sentinel_hosts=""))


def test_rate_limiter_connects_through_sentinel(monkeypatch):
    import redis.sentinel as redis_sentinel

    calls = {}

    class _FakeSentinel:
        def __init__(self, hosts, sentinel_kwargs=None, **kwargs):
            calls["hosts"] = hosts
            calls["sentinel_kwargs"] = sentinel_kwargs

        def master_for(self, master_name, redis_class=None, **kwargs):
            calls["master_name"] = master_name
            calls["master_kwargs"] = kwargs
            return object()

    monkeypatch.setattr(redis_sentinel, "Sentinel", _FakeSentinel)
    monkeypatch.setattr(settings, "redis_sentinel_hosts", "s1:26379,s2:26380")
    monkeypatch.setattr(settings, "redis_sentinel_master", "master1")
    monkeypatch.setattr(settings, "redis_sentinel_password", "sentpass")
    monkeypatch.setattr(settings, "redis_url", "redis://:masterpass@ignored:6379/2")

    store = RedisRateLimitStore()
    store._ensure()

    assert store._connected is True
    assert calls["hosts"] == [("s1", 26379), ("s2", 26380)]
    assert calls["sentinel_kwargs"] == {"password": "sentpass"}
    assert calls["master_name"] == "master1"
    assert calls["master_kwargs"] == {"password": "masterpass", "db": 2}


def test_prod_compose_has_pooler_service_and_db_host_vars():
    compose = _find_repo_file("docker-compose.prod.yml").read_text()
    assert "@${DB_HOST:-postgres}:${DB_PORT:-5432}" in compose
    service = compose.split("  pgbouncer:", 1)[1].split("  # Backend with PostgreSQL", 1)[0]
    assert 'profiles: ["pooler"]' in service
    assert "image: edoburu/pgbouncer@sha256:" in service
    assert "POOL_MODE: session" in service
    assert "DEFAULT_POOL_SIZE: ${PGBOUNCER_DEFAULT_POOL_SIZE:-50}" in service
    assert "condition: service_healthy" in service


def test_docs_cover_ha_and_pooler():
    production = _find_repo_file("docs/deployment/production.md").read_text()
    for marker in (
        "## High Availability",
        "REDIS_SENTINEL_HOSTS",
        "pgbouncer",
        "Patroni",
    ):
        assert marker in production, marker
    configuration = _find_repo_file("docs/deployment/configuration.md").read_text()
    assert "REDIS_SENTINEL_HOSTS" in configuration
    assert "PGBOUNCER_DEFAULT_POOL_SIZE" in configuration
    readme = _find_repo_file("README.md").read_text()
    assert "High availability" in readme
    assert "REDIS_SENTINEL_HOSTS" in readme
