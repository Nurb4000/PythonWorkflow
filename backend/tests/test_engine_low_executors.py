"""Low engine findings: transform collisions/joins, concurrent loop, form session.

- Transform rename silently dropped data when two keys mapped to the same target;
  it now raises ValueError. Join stopped at the first matching right record; it
  now emits one row per match (many-to-many) and keeps unmatched left rows.
- LoopExecutor concurrent=true used an unbounded bare gather(): max_workers was
  ignored, a failure did not cancel the other items, and break_condition only
  applied after all items finished. It now uses a bounded pool, cancels pending
  work on the first failure, and drops items after the break index.
- FormExecutor opened and committed its own session instead of using the step's
  ``db``; now it uses the provided session and leaves the commit to the engine
  (submit_form(..., commit=False)).
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.step_executors import FormExecutor, LoopExecutor, TransformExecutor
from app.services import workflow_engine as we_module


# --------------------------------------------------------------------------- #
# Transform: rename + join
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_transform_rename_collision_raises():
    ex = TransformExecutor()
    with pytest.raises(ValueError, match="overwrite"):
        await ex.execute(
            {"a": 1, "b": 2},
            {"operations": [{"op": "rename", "fields": {"a": "b"}}]},
        )
    with pytest.raises(ValueError, match="overwrite"):
        await ex.execute(
            {"a": 1, "b": 2},
            {"operations": [{"op": "rename", "fields": {"a": "x", "b": "x"}}]},
        )
    # Identity and disjoint renames still work.
    ok = await ex.execute(
        {"a": 1, "b": 2},
        {"operations": [{"op": "rename", "fields": {"a": "b", "b": "a"}}]},
    )
    assert ok["transformed"] == {"b": 1, "a": 2}


@pytest.mark.asyncio
async def test_transform_join_is_many_to_many():
    ex = TransformExecutor()
    result = await ex.execute(
        {"rows": [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]},
        {
            "operations": [
                {
                    "op": "join",
                    "left_field": "rows",
                    "right": [
                        {"id": 1, "score": 90},
                        {"id": 1, "score": 80},
                        {"id": 3, "score": 70},
                    ],
                    "on": "id",
                }
            ]
        },
    )
    assert result["transformed"]["rows"] == [
        {"id": 1, "name": "A", "score": 90},
        {"id": 1, "name": "A", "score": 80},
        {"id": 2, "name": "B"},
    ]


# --------------------------------------------------------------------------- #
# LoopExecutor concurrent mode
# --------------------------------------------------------------------------- #
@pytest.fixture
def register_inner(monkeypatch):
    """Register a temporary inner executor in the shared engine registry."""
    engine = we_module.workflow_engine

    def _register(name, executor):
        monkeypatch.setitem(engine.step_executors, name, executor)
        return name

    return _register


@pytest.mark.asyncio
async def test_loop_concurrent_respects_max_workers(register_inner):
    active = 0
    max_active = 0

    class _Slow:
        async def execute(self, input_data, definition, db=None):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.03)
                return {"result": input_data["index"]}
            finally:
                active -= 1

    name = register_inner("_test_slow", _Slow())
    result = await LoopExecutor().execute(
        {},
        {
            "collection": list(range(8)),
            "concurrent": True,
            "max_workers": 2,
            "inner_step": {"step_type": name, "definition": {}},
        },
    )
    assert max_active <= 2
    assert [r["index"] for r in result["loop_results"]] == list(range(8))


@pytest.mark.asyncio
async def test_loop_concurrent_failure_cancels_pending_items(register_inner):
    cancelled = []

    class _Failing:
        async def execute(self, input_data, definition, db=None):
            idx = input_data["index"]
            if idx == 0:
                raise RuntimeError("boom")
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.append(idx)
                raise
            return {"result": idx}

    name = register_inner("_test_failing", _Failing())
    loop = asyncio.create_task(
        LoopExecutor().execute(
            {},
            {
                "collection": [0, 1, 2, 3],
                "concurrent": True,
                "max_workers": 2,
                "inner_step": {"step_type": name, "definition": {}},
            },
        )
    )
    with pytest.raises(RuntimeError, match="boom"):
        await asyncio.wait_for(loop, timeout=2)
    # Item 1 (running) and the queued items must have been cancelled.
    assert 1 in cancelled


@pytest.mark.asyncio
async def test_loop_concurrent_break_condition_drops_later_items(register_inner):
    started = []
    cancelled = []

    class _Ordered:
        async def execute(self, input_data, definition, db=None):
            idx = input_data["index"]
            started.append(idx)
            try:
                # Item 1 finishes later than item 2 to prove results stay ordered.
                await asyncio.sleep(0.05 if idx == 1 else 0.01)
                return {"result": idx}
            except asyncio.CancelledError:
                cancelled.append(idx)
                raise

    name = register_inner("_test_ordered", _Ordered())
    result = await LoopExecutor().execute(
        {},
        {
            "collection": [0, 1, 2, 3, 4],
            "concurrent": True,
            "max_workers": 2,
            "break_condition": "data['index'] == 2",
            "inner_step": {"step_type": name, "definition": {}},
        },
    )
    # index 2 breaks; indices 0..2 are returned in order, later ones are not.
    assert [r["index"] for r in result["loop_results"]] == [0, 1, 2]
    assert result["loop_items"] == [0, 1, 2]
    assert 4 not in started or 4 in cancelled


# --------------------------------------------------------------------------- #
# FormExecutor uses the step session
# --------------------------------------------------------------------------- #
class _Session:
    def __init__(self):
        self.committed = 0
        self.flushed = 0

    async def commit(self):
        self.committed += 1

    async def flush(self):
        self.flushed += 1


@pytest.mark.asyncio
async def test_form_executor_uses_provided_session_and_does_not_commit():
    session = _Session()
    form = SimpleNamespace(id=7, tenant_id=None, schema_json={"properties": {"name": {"type": "string"}}})
    submission = SimpleNamespace(id=11, data={"name": "New"}, workflow_run_id=None)
    mock_fs = AsyncMock()
    mock_fs.get_form.return_value = form
    mock_fs.get_submissions.return_value = []
    mock_fs.submit_form.return_value = submission

    with patch("app.services.form_service.form_service", mock_fs), \
         patch("app.core.database.async_session_factory",
               side_effect=AssertionError("must not open its own session")):
        result = await FormExecutor().execute(
            {"name": "New", "_workflow_run_id": 5},
            {"form_id": 7},
            db=session,
        )
    assert result["submission_id"] == 11
    assert mock_fs.submit_form.await_args.kwargs["commit"] is False
    assert mock_fs.get_form.await_args.args[0] is session
    assert session.committed == 0
    assert session.flushed == 1
    assert submission.workflow_run_id == 5
