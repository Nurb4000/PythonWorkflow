"""Engine finding 9: sub-workflow tenant/cycle/depth checks and loop recursion.

Before: ``SubWorkflowExecutor`` passed the raw ``workflow_id`` straight to
``trigger_workflow``, so a cycle A -> B -> A created runs without bound, a
sub-workflow could target another tenant's workflow, and there was no depth
limit. ``LoopExecutor`` with a loop as its inner step recursed until Python's
``RecursionError``. Now target workflow/tenant/depth/cycle are checked before a
child run is created, and loop nesting is limited by ``MAX_LOOP_DEPTH``.
"""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.auth import User
from app.models.schemas import Workflow, WorkflowRun
from app.models.tenancy import Tenant
from app.services import workflow_engine as we_module
from app.services.step_executors import (
    MAX_LOOP_DEPTH,
    MAX_SUBWORKFLOW_DEPTH,
    LoopExecutor,
    SubWorkflowExecutor,
)


@pytest.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def no_trigger(monkeypatch):
    async def must_not_trigger(*args, **kwargs):
        raise AssertionError("trigger_workflow must not be called")

    monkeypatch.setattr(we_module.workflow_engine, "trigger_workflow", must_not_trigger)


async def _tenant(session, name):
    t = Tenant(name=name, slug=name)
    session.add(t)
    await session.flush()
    return t


async def _workflow(session, name, tenant_id=None, is_active=True):
    wf = Workflow(name=name, tenant_id=tenant_id, is_active=is_active)
    session.add(wf)
    await session.flush()
    return wf


async def _admin(session, name):
    user = User(
        username=name, email=f"{name}@test.local", password_hash="x",
        role="admin", roles=[], is_active=True,
    )
    session.add(user)
    await session.flush()
    return user


async def _run(
    session, workflow_id, tenant_id=None, parent_run_id=None, depth=None,
    status="failed", triggered_by_user_id=None,
):
    custom = {}
    if parent_run_id is not None:
        custom["parent_run_id"] = parent_run_id
    if depth is not None:
        custom["sub_workflow_depth"] = depth
    if triggered_by_user_id is not None:
        custom["triggered_by_user_id"] = triggered_by_user_id
    run = WorkflowRun(
        workflow_id=workflow_id, tenant_id=tenant_id, status=status,
        custom_data=custom, input_data={},
    )
    session.add(run)
    await session.flush()
    return run


@pytest.mark.asyncio
async def test_subworkflow_cycle_is_rejected_before_trigger(session, no_trigger):
    t = await _tenant(session, "cycle-tenant")
    admin = await _admin(session, "guard-admin-cycle")
    admin.tenant_id = t.id
    wf_a = await _workflow(session, "cycle-a", tenant_id=t.id)
    wf_b = await _workflow(session, "cycle-b", tenant_id=t.id)
    wf_a.owner_user_id = admin.id
    run_a = await _run(
        session, wf_a.id, tenant_id=t.id, status="failed", triggered_by_user_id=admin.id
    )
    run_b = await _run(
        session, wf_b.id, tenant_id=t.id, parent_run_id=run_a.id, depth=1,
        triggered_by_user_id=admin.id,
    )
    await session.commit()

    with pytest.raises(ValueError, match="cycle"):
        await SubWorkflowExecutor().execute(
            input_data={"_workflow_run_id": run_b.id},
            step_definition={"workflow_id": wf_a.id, "execution_mode": "async"},
            db=session,
        )


@pytest.mark.asyncio
async def test_subworkflow_depth_limit_is_enforced(session, no_trigger):
    t = await _tenant(session, "depth-tenant")
    admin = await _admin(session, "guard-admin-depth")
    admin.tenant_id = t.id
    wf_parent = await _workflow(session, "deep-parent", tenant_id=t.id)
    wf_target = await _workflow(session, "deep-target", tenant_id=t.id)
    wf_parent.owner_user_id = admin.id
    parent_run = await _run(
        session, wf_parent.id, tenant_id=t.id, depth=MAX_SUBWORKFLOW_DEPTH,
        status="running", triggered_by_user_id=admin.id,
    )
    await session.commit()

    with pytest.raises(ValueError, match="too deep"):
        await SubWorkflowExecutor().execute(
            input_data={"_workflow_run_id": parent_run.id},
            step_definition={"workflow_id": wf_target.id, "execution_mode": "async"},
            db=session,
        )


@pytest.mark.asyncio
async def test_subworkflow_cross_tenant_is_rejected(session, no_trigger):
    t1 = await _tenant(session, "tenant-one")
    t2 = await _tenant(session, "tenant-two")
    wf_parent = await _workflow(session, "tenant-a-parent", tenant_id=t1.id)
    wf_target = await _workflow(session, "tenant-b-target", tenant_id=t2.id)
    parent_run = await _run(session, wf_parent.id, tenant_id=t1.id, status="running")
    await session.commit()

    with pytest.raises(ValueError, match="different tenant"):
        await SubWorkflowExecutor().execute(
            input_data={"_workflow_run_id": parent_run.id},
            step_definition={"workflow_id": wf_target.id, "execution_mode": "async"},
            db=session,
        )


@pytest.mark.asyncio
async def test_subworkflow_inactive_or_missing_target_is_rejected(session, no_trigger):
    wf_inactive = await _workflow(session, "inactive-target", is_active=False)
    await session.commit()
    with pytest.raises(ValueError, match="not active"):
        await SubWorkflowExecutor().execute(
            input_data={}, step_definition={"workflow_id": wf_inactive.id}, db=session
        )
    with pytest.raises(ValueError, match="not found"):
        await SubWorkflowExecutor().execute(
            input_data={}, step_definition={"workflow_id": 999999}, db=session
        )


@pytest.mark.asyncio
async def test_subworkflow_same_tenant_records_depth(session, monkeypatch):
    t = await _tenant(session, "same-tenant")
    admin = await _admin(session, "guard-admin-same")
    admin.tenant_id = t.id
    wf_parent = await _workflow(session, "same-parent", tenant_id=t.id)
    wf_child = await _workflow(session, "same-child", tenant_id=t.id)
    wf_parent.owner_user_id = admin.id
    parent_run = await _run(
        session, wf_parent.id, tenant_id=t.id, depth=1, status="running",
        triggered_by_user_id=admin.id,
    )
    await session.commit()

    child = WorkflowRun(workflow_id=wf_child.id, tenant_id=t.id, status="pending")

    async def fake_trigger(db, workflow_id, run_data):
        db.add(child)
        await db.flush()
        return child

    monkeypatch.setattr(we_module.workflow_engine, "trigger_workflow", fake_trigger)
    result = await SubWorkflowExecutor().execute(
        input_data={"_workflow_run_id": parent_run.id, "_workflow_step_id": 2},
        step_definition={"workflow_id": wf_child.id, "execution_mode": "async"},
        db=session,
    )
    assert result["success"] is True
    await session.refresh(child)
    assert child.custom_data["sub_workflow_depth"] == 2
    assert child.custom_data["parent_run_id"] == parent_run.id


@pytest.mark.asyncio
async def test_self_referential_loop_raises_instead_of_recursion_error():
    # inner_step is the loop itself: without the depth guard this recursed
    # until RecursionError.
    definition = {
        "collection": [1],
        "collection_source": "explicit",
        "inner_step": {"step_type": "loop", "definition": {}},
    }
    definition["inner_step"]["definition"] = definition
    with pytest.raises(ValueError, match="Loop nesting too deep"):
        await LoopExecutor().execute({}, definition)


@pytest.mark.asyncio
async def test_nested_loop_within_limit_still_works():
    # Outer loop over [[1, 2], [3]]; inner loop over each given list.
    definition = {
        "collection": [[1, 2], [3]],
        "collection_source": "explicit",
        "inner_step": {
            "step_type": "loop",
            "definition": {
                "collection": "item",
                "collection_source": "input",
                "item_key": "n",
                "inner_step": {"step_type": "delay", "definition": {"seconds": 0}},
            },
        },
    }
    result = await LoopExecutor().execute({}, definition)
    assert result["loop_count"] == 2
    inner_counts = [r["output"]["loop_count"] for r in result["loop_results"]]
    assert inner_counts == [2, 1]


def test_loop_depth_limit_constant():
    assert MAX_LOOP_DEPTH == 5
    assert MAX_SUBWORKFLOW_DEPTH == 5
