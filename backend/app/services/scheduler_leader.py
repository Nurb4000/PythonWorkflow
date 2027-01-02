"""Single-owner election for background jobs (H5).

Production can run several uvicorn workers. Before this module, every worker
started its own APScheduler, IMAP monitor and marketplace demo seed, so one
scheduled time or one email could trigger up to N runs and demo inserts raced.

A process becomes the owner by taking one Postgres session-level advisory lock
on a dedicated connection. The lock lives until the connection closes (graceful
shutdown or crash), so exactly one live worker owns background jobs at a time.
Standby workers poll; when the owner dies, Postgres frees the lock and a standby
takes over. The owner also checks its connection periodically and stops its
background jobs if the lock is lost (for example a network partition).

Non-Postgres databases (SQLite in tests) keep the old single-process behaviour:
every process is treated as owner.
"""
import asyncio
import logging
from typing import Awaitable, Callable, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

# Same "PW" high bits as workflow_engine's run lock (0x5057), different
# namespace so the scheduler lock can never collide with a run id.
_SCHEDULER_LOCK_NAMESPACE = 0x5058
_LEADER_LOCK_KEY = (_SCHEDULER_LOCK_NAMESPACE << 48) | 1

DEFAULT_RETRY_INTERVAL_SECONDS = 15.0


class SchedulerLeader:
    """Elect one worker to own scheduler / IMAP monitor / demo seeding."""

    def __init__(
        self,
        *,
        engine=None,
        lock_key: int | None = None,
        retry_interval: float = DEFAULT_RETRY_INTERVAL_SECONDS,
    ):
        self._engine = engine  # injectable for tests; default is app.core.database.engine
        if lock_key is None:
            from app.core.config import scheduler_shard

            shard_index, _shard_count = scheduler_shard()
            # One owner lock per scheduler shard. Shard 0 keeps the historical key.
            lock_key = _LEADER_LOCK_KEY + shard_index
        self._lock_key = lock_key
        self._retry_interval = max(0.01, float(retry_interval))
        self._on_become_owner: Optional[Callable[[], Awaitable[None]]] = None
        self._on_lose_owner: Optional[Callable[[], None]] = None
        self._conn = None
        self._is_owner = False
        self._non_postgres_owner = False
        self._stopping = False
        self._maintain_task: Optional[asyncio.Task] = None

    @property
    def is_owner(self) -> bool:
        return self._is_owner

    def configure(
        self,
        *,
        on_become_owner: Optional[Callable[[], Awaitable[None]]] = None,
        on_lose_owner: Optional[Callable[[], None]] = None,
    ) -> None:
        """Set callbacks run when ownership is gained or lost."""
        if on_become_owner is not None:
            self._on_become_owner = on_become_owner
        if on_lose_owner is not None:
            self._on_lose_owner = on_lose_owner

    def _db_engine(self):
        if self._engine is not None:
            return self._engine
        from app.core.database import engine as app_engine
        return app_engine

    def _dialect_name(self) -> str:
        try:
            dialect = getattr(self._db_engine(), "dialect", None)
            return getattr(dialect, "name", "") or ""
        except Exception:  # noqa: BLE001 - engine may not be initialised yet
            return ""

    async def _try_acquire(self) -> bool:
        """Try to take the leader lock. Returns True when this process owns it."""
        if self._dialect_name() != "postgresql":
            self._non_postgres_owner = True
            return True

        conn = await self._db_engine().connect()
        try:
            # AUTOCOMMIT keeps the lock connection out of a transaction; a
            # session-level advisory lock survives commits and dies with conn.
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            got = (
                await conn.execute(
                    text("SELECT pg_try_advisory_lock(:k)"), {"k": self._lock_key}
                )
            ).scalar()
            if got:
                self._conn = conn
                return True
        except Exception:
            try:
                await conn.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        await conn.close()
        return False

    async def _release_conn(self, *, unlock: bool = True) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            if unlock:
                await conn.execute(
                    text("SELECT pg_advisory_unlock(:k)"), {"k": self._lock_key}
                )
            await conn.close()
        except Exception:
            # Closing is not enough if the pooled connection survives with the
            # session lock still set; invalidate it to destroy the connection.
            try:
                await conn.invalidate()
            except Exception:  # noqa: BLE001
                pass

    async def _lock_alive(self) -> bool:
        if self._conn is None:
            return bool(self._is_owner and self._non_postgres_owner)
        try:
            await self._conn.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001 - connection died or DB unreachable
            return False

    async def _become_owner(self) -> None:
        self._is_owner = True
        if self._on_become_owner is not None:
            await self._on_become_owner()

    async def _lose_owner(self) -> None:
        self._is_owner = False
        await self._release_conn(unlock=False)
        if self._on_lose_owner is not None:
            try:
                self._on_lose_owner()
            except Exception:  # noqa: BLE001
                logger.exception("Error in scheduler on_lose_owner callback")

    async def _try_elect(self) -> None:
        try:
            acquired = await self._try_acquire()
        except Exception:  # noqa: BLE001 - keep polling if DB is briefly down
            logger.exception("Scheduler leader election lock attempt failed")
            acquired = False
        if not acquired:
            return
        logger.info("Acquired scheduler owner lock")
        try:
            await self._become_owner()
        except Exception:  # noqa: BLE001 - leave the lock free and retry later
            logger.exception("Failed to start background owner jobs; releasing lock")
            self._is_owner = False
            await self._release_conn(unlock=True)

    async def start(self) -> bool:
        """Try to become owner now and keep monitoring in the background."""
        self._stopping = False
        await self._try_elect()
        if self._maintain_task is None or self._maintain_task.done():
            self._maintain_task = asyncio.create_task(self._maintain())
        return self._is_owner

    async def _maintain(self) -> None:
        while not self._stopping:
            await asyncio.sleep(self._retry_interval)
            if self._stopping:
                break
            if self._is_owner:
                if not await self._lock_alive():
                    logger.warning(
                        "Lost scheduler owner lock; stopping background jobs and standing by"
                    )
                    await self._lose_owner()
            else:
                await self._try_elect()

    async def stop(self) -> None:
        """Stop monitoring and release ownership (if held)."""
        self._stopping = True
        task, self._maintain_task = self._maintain_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                logger.exception("Scheduler leader monitor task failed on stop")
        self._is_owner = False
        self._non_postgres_owner = False
        await self._release_conn(unlock=True)


def leader_lock_key_for_shard(shard_index: int) -> int:
    """Return the advisory lock key for one scheduler shard."""
    return _LEADER_LOCK_KEY + max(0, int(shard_index))


# Process-wide leader for the uvicorn worker.
scheduler_leader = SchedulerLeader()
