"""H5: one worker owns scheduler, IMAP monitor and demo seeding.

Before, every uvicorn worker started its own APScheduler, IMAP monitor and
marketplace demo seed. `SchedulerLeader` takes a Postgres session-level advisory
lock on a dedicated connection; only the owner runs background jobs. Standby
workers poll and take over when the owner stops or loses its connection.
"""
import asyncio

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.scheduler_leader import SchedulerLeader

# Test-only advisory lock key in an unused namespace (different from the
# production 0x5058 namespace and the engine run-lock 0x5057 namespace).
_TEST_LOCK_KEY = (0x7A7A << 48) | 4242


async def _wait_until(predicate, timeout=3.0):
    loops = int(timeout / 0.05)
    for _ in range(loops):
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


@pytest.mark.asyncio
async def test_only_one_owner_and_standby_takes_over_after_stop(db_engine):
    events = []

    async def become1():
        events.append("owner1")

    def lose1():
        events.append("lose1")

    async def become2():
        events.append("owner2")

    l1 = SchedulerLeader(engine=db_engine, lock_key=_TEST_LOCK_KEY, retry_interval=0.05)
    l2 = SchedulerLeader(engine=db_engine, lock_key=_TEST_LOCK_KEY, retry_interval=0.05)
    l1.configure(on_become_owner=become1, on_lose_owner=lose1)
    l2.configure(on_become_owner=become2)

    try:
        assert await l1.start() is True
        assert l1.is_owner is True
        assert events == ["owner1"]

        assert await l2.start() is False
        assert l2.is_owner is False
        await asyncio.sleep(0.2)  # several standby polls
        assert l2.is_owner is False
        assert events == ["owner1"]

        await l1.stop()
        assert l1.is_owner is False
        assert await _wait_until(lambda: l2.is_owner), "standby did not take over"
        assert events == ["owner1", "owner2"]
    finally:
        await l2.stop()
        await l1.stop()


@pytest.mark.asyncio
async def test_owner_stops_jobs_when_lock_connection_is_lost(db_engine):
    events = []

    async def become1():
        events.append("owner1")

    def lose1():
        events.append("lose1")

    async def become2():
        events.append("owner2")

    l1 = SchedulerLeader(engine=db_engine, lock_key=_TEST_LOCK_KEY, retry_interval=0.05)
    l2 = SchedulerLeader(engine=db_engine, lock_key=_TEST_LOCK_KEY, retry_interval=0.05)
    l1.configure(on_become_owner=become1, on_lose_owner=lose1)
    l2.configure(on_become_owner=become2)

    try:
        assert await l1.start() is True
        # Simulate the owner losing its lock connection (network partition/crash).
        await l1._conn.close()
        assert await _wait_until(lambda: not l1.is_owner), "owner did not notice lock loss"
        assert "lose1" in events

        assert await l2.start() is True
        assert events == ["owner1", "lose1", "owner2"]
    finally:
        await l2.stop()
        await l1.stop()


@pytest.mark.asyncio
async def test_non_postgres_database_falls_back_to_single_process_owner():
    sqlite_engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    events = []

    async def become():
        events.append("owner")

    leader = SchedulerLeader(engine=sqlite_engine, retry_interval=0.05)
    leader.configure(on_become_owner=become)
    try:
        assert await leader.start() is True
        assert leader.is_owner is True
        assert events == ["owner"]
    finally:
        await leader.stop()
        await sqlite_engine.dispose()
