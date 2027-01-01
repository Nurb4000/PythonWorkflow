"""Engine item 7: the form executor must not reuse another run's submission.

Before, FormExecutor called ``form_service.get_submissions(db, form_id, limit=1)``
and took the newest submission for the form with no run, user or tenant filter.
On a shared form this handed one run's (or tenant's) data to another. Now the
executor only reuses a submission whose ``workflow_run_id`` equals the calling
run (from ``_workflow_run_id``), records that id on new submissions, and fails
closed (creates a new submission) when no run id is present.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.models.forms import Form, FormSubmission
from app.models.schemas import Workflow, WorkflowRun
from app.services import form_service as form_service_module
from app.services.step_executors import FormExecutor


class _FakeSession:
    def __init__(self):
        self.committed = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def commit(self):
        self.committed += 1


def _fake_form():
    return SimpleNamespace(
        id=7,
        tenant_id=None,
        schema_json={"properties": {"name": {"type": "string"}}},
    )


@pytest.mark.asyncio
async def test_form_executor_reuses_only_the_current_runs_submission():
    foreign = SimpleNamespace(id=99, data={"name": "Other"}, workflow_run_id=1)
    session = _FakeSession()
    calls = {}

    async def fake_get_submissions(db, form_id, user_id=None, limit=100, run_id=None):
        calls["run_id"] = run_id
        return [foreign] if run_id == 42 else []

    with patch("app.services.form_service.form_service") as mock_fs, \
         patch("app.core.database.async_session_factory", lambda: session):
        mock_fs.get_form = AsyncMock(return_value=_fake_form())
        mock_fs.get_submissions = AsyncMock(side_effect=fake_get_submissions)
        result = await FormExecutor().execute(
            {"name": "Mine", "_workflow_run_id": 42}, {"form_id": 7}
        )
    # Lookup was scoped to run 42 and returned the run's own submission.
    assert calls["run_id"] == 42
    assert result["submission_id"] == 99
    assert result["data"] == {"name": "Other"}


@pytest.mark.asyncio
async def test_form_executor_without_run_context_does_not_reuse_a_submission():
    """Fail closed: no run id -> no lookup, a new submission is created."""
    session = _FakeSession()
    new_submission = SimpleNamespace(id=5, data={"name": "Fresh"})

    with patch("app.services.form_service.form_service") as mock_fs, \
         patch("app.core.database.async_session_factory", lambda: session):
        mock_fs.get_form = AsyncMock(return_value=_fake_form())
        mock_fs.get_submissions = AsyncMock(
            return_value=[SimpleNamespace(id=99, data={"name": "Other"})]
        )
        mock_fs.submit_form = AsyncMock(return_value=new_submission)
        result = await FormExecutor().execute({"name": "Fresh"}, {"form_id": 7})

    mock_fs.get_submissions.assert_not_awaited()
    mock_fs.submit_form.assert_awaited_once()
    assert result["submission_id"] == 5
    assert result["data"] == {"name": "Fresh"}


@pytest.mark.asyncio
async def test_form_executor_records_run_id_on_new_submission():
    session = _FakeSession()
    new_submission = SimpleNamespace(id=6, data={"name": "New"}, workflow_run_id=None)

    with patch("app.services.form_service.form_service") as mock_fs, \
         patch("app.core.database.async_session_factory", lambda: session):
        mock_fs.get_form = AsyncMock(return_value=_fake_form())
        mock_fs.get_submissions = AsyncMock(return_value=[])
        mock_fs.submit_form = AsyncMock(return_value=new_submission)
        result = await FormExecutor().execute(
            {"name": "New", "_workflow_run_id": 77}, {"form_id": 7}
        )

    assert new_submission.workflow_run_id == 77
    assert session.committed == 1
    assert result["submission_id"] == 6


@pytest.mark.asyncio
async def test_get_submissions_run_filter_isolates_runs(db_session):
    wf = Workflow(name="form-scope-wf")
    db_session.add(wf)
    await db_session.flush()
    run1 = WorkflowRun(workflow_id=wf.id, status="completed")
    run2 = WorkflowRun(workflow_id=wf.id, status="completed")
    db_session.add_all([run1, run2])
    await db_session.flush()
    form = Form(name="form-scope-form", schema_json={"properties": {}})
    db_session.add(form)
    await db_session.flush()
    db_session.add_all([
        FormSubmission(form_id=form.id, data={"name": "one"}, workflow_run_id=run1.id),
        FormSubmission(form_id=form.id, data={"name": "two"}, workflow_run_id=run2.id),
        FormSubmission(form_id=form.id, data={"name": "nobody"}, workflow_run_id=None),
    ])
    await db_session.flush()

    rows = await form_service_module.form_service.get_submissions(
        db_session, form.id, limit=10, run_id=run2.id
    )
    assert [r.data["name"] for r in rows] == ["two"]
    all_rows = await form_service_module.form_service.get_submissions(
        db_session, form.id, limit=10
    )
    assert len(all_rows) == 3
