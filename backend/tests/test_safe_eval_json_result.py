"""Regression: safe_eval returns plain JSON-serializable values, not sandbox proxies.

Found during a live load test: the calculation expression
``data.get('x', 0) + 1`` returned a ``_RestrictedProxy`` wrapping an int, and the
engine's JSON column write failed with "Object of type int is not JSON
serializable", leaving the run stuck in ``running``.
"""
import json

import pytest

from app.services.safe_eval import safe_eval
from app.services.step_executors import CalculationExecutor


def test_safe_eval_unwraps_arithmetic_and_attribute_results():
    result = safe_eval("data.get('x', 0) + 1", {})
    assert result == 1
    assert type(result) is int
    assert json.dumps({"result": result}) == '{"result": 1}'


def test_safe_eval_unwraps_method_call_results():
    result = safe_eval("data.get('name', 'x').upper()", {"name": "abc"})
    assert result == "ABC"
    assert type(result) is str
    assert json.dumps(result) == '"ABC"'


@pytest.mark.asyncio
async def test_calculation_output_is_json_serializable():
    result = await CalculationExecutor().execute(
        {}, {"expression": "data.get('x', 0) + 1"}
    )
    assert result["result"] == 1
    assert type(result["result"]) is int
    json.dumps(result)
