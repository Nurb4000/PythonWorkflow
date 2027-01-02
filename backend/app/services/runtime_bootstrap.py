"""Startup helpers shared by the API process and the dedicated process roles.

``app.main`` (PROCESS_ROLE=all or api) and ``app.process_roles`` (worker or
scheduler) must load the same DB-persisted overrides and start the same
background owner jobs. Keeping that code here avoids drift between processes.
"""
import asyncio
import logging

logger = logging.getLogger(__name__)


async def load_runtime_overrides() -> None:
    """Re-apply DB-persisted settings that every process needs at startup."""
    from app.services.email_service import load_smtp_overrides

    await load_smtp_overrides()
    # N2: AI/LLM provider settings edited by an admin.
    from app.api.system_settings import load_ai_overrides

    await load_ai_overrides()
    # G4: notification channel config and routing.
    from app.services.notification_service import apply_routing, load_channel_overrides

    await load_channel_overrides()
    try:
        from app.core.database import async_session_factory

        async with async_session_factory() as db:
            await apply_routing(db)
    except Exception:
        logger.exception("Could not load notification routing at startup; using defaults")
    # N14: webhook retry policies and payload redaction.
    from app.services.webhook_ops_service import load_webhook_ops_config

    await load_webhook_ops_config()
    # M9: LDAP config including bind password.
    from app.services.ldap_service import load_ldap_overrides

    await load_ldap_overrides()
    # T3.4: OIDC and SAML SSO settings.
    from app.services.oidc_service import load_oidc_overrides

    await load_oidc_overrides()
    from app.services.saml_service import load_saml_overrides

    await load_saml_overrides()
    # T5.1: persisted maintenance/read-only flag.
    from app.services.maintenance_mode import load_maintenance_mode

    try:
        from app.core.database import async_session_factory

        async with async_session_factory() as db:
            await load_maintenance_mode(db)
    except Exception:
        logger.exception("Could not load maintenance mode at startup")


async def start_background_owner() -> None:
    """Start scheduler jobs, email monitor and demo seed as the elected owner."""
    from app.api.scheduled_reports import register_all_schedules
    from app.core.config import scheduler_shard
    from app.core.database import async_session_factory
    from app.services.scheduler import scheduler_service

    shard_index, _shard_count = scheduler_shard()
    await scheduler_service.initialize(async_session_factory)
    # T2.1: register cron jobs for every enabled scheduled report in this shard.
    async with async_session_factory() as db:
        await register_all_schedules(db)
    if shard_index == 0:
        # Global jobs (IMAP monitor, demo seed) belong to one shard only.
        await scheduler_service.start_email_monitor()
        asyncio.create_task(_seed_demos())


async def _seed_demos() -> None:
    from app.main import seed_marketplace_demos

    await seed_marketplace_demos()


def stop_background_owner() -> None:
    """Stop scheduler jobs after losing ownership (standby takes over)."""
    from app.services.scheduler import scheduler_service

    try:
        scheduler_service.stop()
    except Exception:
        logger.exception("Failed to stop scheduler after losing ownership")
