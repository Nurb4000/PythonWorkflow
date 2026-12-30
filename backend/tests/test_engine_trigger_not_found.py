"""Low finding: trigger_workflow used scalar_one() before its not-found check.

A missing workflow raised NoResultFound (HTTP 500 from the API) instead of the
ValueError that callers map to 404.
"""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.schemas.workflow import WorkflowRunCreate
from app.services.workflow_engine import WorkflowEngine


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.mark.asyncio
async def test_trigger_missing_workflow_raises_value_error(session):
    with pytest.raises(ValueError, match="not found"):
        await WorkflowEngine().trigger_workflow(session, 987654, WorkflowRunCreate())
