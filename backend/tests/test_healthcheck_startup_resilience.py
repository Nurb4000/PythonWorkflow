"""Deployment healthcheck: startup must survive a temporarily unavailable DB.

The container healthcheck probes /readiness. If the app crashes during lifespan
startup when Postgres is down, Docker cannot report unhealthy and then recover
to healthy once the database returns. These tests cover the startup wrappers.
"""
import pytest

from app import main
from app.services import notification_service
from app.services import sql_view_service as sql_view_module
from app.services.scheduler_leader import scheduler_leader


class _FakeSession:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_lifespan_starts_when_database_is_unavailable(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    async def _db_down(*args, **kwargs):
        raise ConnectionError("database unavailable")

    async def _not_owner():
        return False

    monkeypatch.setattr(main, "init_db", _db_down)
    monkeypatch.setattr(main, "create_default_admin", _noop)
    monkeypatch.setattr(main, "async_session_factory", lambda: _FakeSession())

    monkeypatch.setattr(notification_service, "load_channel_overrides", _noop)
    monkeypatch.setattr(notification_service, "apply_routing", _db_down)

    for module_name, func_name in [
        ("app.services.email_service", "load_smtp_overrides"),
        ("app.api.system_settings", "load_ai_overrides"),
        ("app.services.webhook_ops_service", "load_webhook_ops_config"),
        ("app.services.ldap_service", "load_ldap_overrides"),
        ("app.services.oidc_service", "load_oidc_overrides"),
        ("app.services.saml_service", "load_saml_overrides"),
        ("app.services.maintenance_mode", "load_maintenance_mode"),
    ]:
        module = __import__(module_name, fromlist=[func_name])
        monkeypatch.setattr(module, func_name, _noop)

    monkeypatch.setattr(sql_view_module.sql_view_service, "sync_views", _db_down)
    monkeypatch.setattr(scheduler_leader, "start", _not_owner)
    monkeypatch.setattr(scheduler_leader, "stop", _noop)
    monkeypatch.setattr(main, "_check_migrations", _noop)

    from app.services.workflow_engine import workflow_engine
    monkeypatch.setattr(workflow_engine, "recover_orphaned_runs", _noop)

    entered = False
    async with main.lifespan(main.app):
        entered = True
    assert entered is True
