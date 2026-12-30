"""Low engine finding: condition and/or short-circuit; one shared evaluator.

Before: ``safe_eval`` and the engine's duplicate ``_safe_eval`` evaluated every
operand of ``and``/``or``, so guards like
``data['x'] is not None and data['x']['k'] == 1`` raised on ``data['x'] = None``.
Chained comparisons also evaluated all comparators eagerly, the walrus branch
in ``safe_eval`` was dead/broken code, and the two evaluators had drifted.
Now both use ``app.services.safe_eval.safe_eval``, which short-circuits.
"""
import pytest

from app.services.safe_eval import SafeEvalError, safe_eval
from app.services.workflow_engine import WorkflowEngine


def test_and_short_circuits_on_none_guard():
    assert safe_eval("data['x'] is not None and data['x']['k'] == 1", {"x": None}) is False
    assert safe_eval("data['x'] is not None and data['x']['k'] == 1", {"x": {"k": 1}}) is True


def test_or_short_circuits():
    assert safe_eval("data['a'] or data['missing']['k']", {"a": 1}) == 1
    assert safe_eval("data['flag'] and data['missing']['k']", {"flag": 0}) == 0


def test_or_stops_before_missing_operand():
    assert safe_eval("data['a'] == 1 or data['missing']['k'] == 2", {"a": 1}) is True
    # Both operands decide the result, so the missing key is still reached.
    with pytest.raises(KeyError):
        safe_eval("data['a'] == 2 or data['missing']['k'] == 2", {"a": 1})


def test_chained_comparison_short_circuits():
    assert safe_eval("1 > 2 < data['missing']", {}) is False
    assert safe_eval("1 < 2 < data['n']", {"n": 5}) is True


def test_walrus_is_rejected_not_broken():
    with pytest.raises(SafeEvalError):
        safe_eval("(x := 1)", {})


@pytest.mark.asyncio
async def test_engine_condition_matches_shared_evaluator():
    engine = WorkflowEngine()
    assert engine._evaluate_condition("data['x'] is not None and data['x']['k'] == 1", {"x": None}) is False
    assert engine._evaluate_condition("data['x'] is not None and data['x']['k'] == 1", {"x": {"k": 1}}) is True
    assert engine._evaluate_condition("data['a'] == 1 or data['missing']['k'] == 2", {"a": 1}) is True
    with pytest.raises(ValueError, match="Condition evaluation failed"):
        engine._evaluate_condition("data['missing']['k'] == 2", {})
