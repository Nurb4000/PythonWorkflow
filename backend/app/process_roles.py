"""Dedicated process roles for scaled deployments.

Usage (same image as the backend):

    python -m app.process_roles worker
    python -m app.process_roles scheduler

``worker`` runs only the run queue worker. ``scheduler`` runs only the
scheduler owner (cron jobs, scheduled reports, IMAP monitor, demo seed) and
stands by if another process holds the ownership lock.

Small and medium installs do not need this module. The default
``PROCESS_ROLE=all`` keeps the HTTP API, run queue worker and scheduler owner
in one process, exactly as before.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from app.core.config import settings, validate_startup_config
from app.core.logging_config import configure_logging

logger = logging.getLogger("app.process_roles")


async def _wait_for_shutdown() -> None:
    """Block until SIGTERM or SIGINT arrives."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    await stop.wait()


async def run_worker_role() -> None:
    """Run only the durable run queue worker until shutdown."""
    from app.core.database import close_db, init_db
    from app.services.run_worker import run_worker
    from app.services.runtime_bootstrap import load_runtime_overrides
    from app.services.tracing import configure_tracing, shutdown_tracing
    from app.services.workflow_engine import workflow_engine

    validate_startup_config()
    configure_tracing()
    try:
        await init_db()
    except Exception:
        logger.exception("Database initialization failed at startup; check settings")
    await load_runtime_overrides()
    try:
        recovered = await workflow_engine.recover_orphaned_runs()
        if recovered:
            logger.warning(
                "Marked %d interrupted workflow run(s) as failed after restart",
                recovered,
            )
    except Exception:
        logger.exception("Failed to recover orphaned workflow runs at startup")
    if settings.run_queue_enabled:
        try:
            await run_worker.start()
            logger.info("Run queue worker role started (id=%s)", run_worker.worker_id)
        except Exception:
            logger.exception("Failed to start the run queue worker")
    else:
        logger.info("RUN_QUEUE_ENABLED is false; worker role is idle")
    await _wait_for_shutdown()
    try:
        await run_worker.stop()
    except Exception:
        logger.exception("Failed to stop the run queue worker")
    try:
        drained = await workflow_engine.drain_running_runs(
            timeout=float(settings.shutdown_drain_timeout_seconds)
        )
        if drained["cancelled"]:
            logger.warning(
                "Shutdown drain timeout: cancelled %d run(s) and marked them failed",
                drained["cancelled"],
            )
        elif drained["waited"]:
            logger.info("Shutdown drain finished %d run(s)", drained["waited"])
    except Exception:
        logger.exception("Failed to drain running workflow runs at shutdown")
    shutdown_tracing()
    await close_db()
    logger.info("Worker role stopped")


async def run_scheduler_role() -> None:
    """Run only the scheduler owner (background jobs) until shutdown."""
    from app.core.database import close_db, init_db
    from app.services.runtime_bootstrap import (
        load_runtime_overrides,
        start_background_owner,
        stop_background_owner,
    )
    from app.services.scheduler import scheduler_service
    from app.services.scheduler_leader import scheduler_leader
    from app.services.tracing import configure_tracing, shutdown_tracing

    validate_startup_config()
    configure_tracing()
    try:
        await init_db()
    except Exception:
        logger.exception("Database initialization failed at startup; check settings")
    await load_runtime_overrides()
    scheduler_leader.configure(
        on_become_owner=start_background_owner,
        on_lose_owner=stop_background_owner,
    )
    if await scheduler_leader.start():
        logger.info("Scheduler role owns the scheduler, email monitor and demo seed")
    else:
        logger.info("Another worker owns background jobs; scheduler role is standing by")
    await _wait_for_shutdown()
    await scheduler_leader.stop()
    scheduler_service.stop()
    shutdown_tracing()
    await close_db()
    logger.info("Scheduler role stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.process_roles",
        description="Run a dedicated PythonWorkflow process role.",
    )
    parser.add_argument("role", choices=("worker", "scheduler"))
    args = parser.parse_args(argv)
    configure_logging()
    if args.role == "worker":
        asyncio.run(run_worker_role())
    else:
        asyncio.run(run_scheduler_role())
    return 0


if __name__ == "__main__":
    sys.exit(main())
