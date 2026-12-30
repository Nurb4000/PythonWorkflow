"""Engine finding 10: custom_code must not fork the multi-threaded backend.

Before: ``CustomCodeExecutor`` used ``mp.get_context("fork")`` from a
thread-pool worker while uvicorn/asyncio/DB threads ran (deadlock hazard, POSIX
only), and the child printed ``[CC_CHILD]``/``[CC_DEBUG]`` lines to stderr on
every run. Now the child is started with ``forkserver`` (or ``spawn``), so the
parent process is never forked, and diagnostics are logged at debug level.
"""
import asyncio
import threading

import pytest

from app.services import step_executors as se
from app.services.step_executors import CustomCodeExecutor, _custom_code_context


def test_custom_code_context_never_uses_fork():
    ctx = _custom_code_context()
    assert ctx.get_start_method() in ("forkserver", "spawn")


@pytest.mark.asyncio
async def test_custom_code_works_while_parent_threads_run():
    """Run a custom-code step while extra threads are active in the parent."""
    stop = threading.Event()

    def busy():
        while not stop.is_set():
            sum(range(1000))

    threads = [threading.Thread(target=busy, daemon=True) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        result = await CustomCodeExecutor().execute(
            {"x": 21},
            {"code": "output['answer'] = input_data['x'] * 2", "timeout": 10},
        )
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)
    assert result["answer"] == 42


def test_no_cc_debug_stderr_prints_in_executor_source():
    import inspect
    source = inspect.getsource(se)
    assert "[CC_DEBUG]" not in source
    assert "[CC_CHILD]" not in source
