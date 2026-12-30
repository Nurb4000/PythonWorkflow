"""H9: custom-code sandbox escape vectors and child-process hardening.

Before: builtins were restricted and ``input_data`` values were proxied, but
the code ran as real Python. ``().__class__.__bases__[0].__subclasses__()``
on literals bypassed the proxy and reached ``os`` / env vars / DB credentials.
Now:
  * an AST gate rejects dunder names/attributes, frame/code attributes,
    imports and ``str.format`` (which can read attributes from a string);
  * the forked child clears its environment and installs an audit hook that
    denies process, network, native-code and file operations (except the
    result temp file).
"""
import os
import tempfile
from unittest.mock import patch

import pytest

from app.services.step_executors import CustomCodeExecutor


def _run(coro):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_dunder_literal_escape_is_blocked():
    marker = os.path.join(tempfile.mkdtemp(), "h9_marker.txt")
    code = (
        "for c in ().__class__.__bases__[0].__subclasses__():\n"
        "    try:\n"
        "        g = c.__init__.__globals__\n"
        "    except Exception:\n"
        "        continue\n"
        "    if 'os' in g:\n"
        "        g['os'].system('echo ESCAPED > " + marker + "')\n"
        "output['found'] = True\n"
    )
    with pytest.raises(ValueError):
        _run(CustomCodeExecutor().execute({}, {"code": code, "timeout": 10}))
    assert not os.path.exists(marker)
    # Direct _run_code call is blocked too (no process needed).
    with pytest.raises(ValueError, match="not allowed|cannot access"):
        CustomCodeExecutor()._run_code(code, {}, 10)


def test_getattr_dunder_is_blocked():
    with pytest.raises((ValueError, AttributeError)):
        CustomCodeExecutor()._run_code(
            "output['x'] = getattr((), '__class__')", {}, 10
        )
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code(
            "output['x'] = (()).__class__", {}, 10
        )


def test_generator_frame_attribute_is_blocked():
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code(
            "g = (x for x in ())\noutput['b'] = g.gi_frame.f_builtins", {}, 10
        )


def test_format_string_attribute_traversal_is_blocked():
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code(
            "output['s'] = '{0.__class__}'.format(())", {}, 10
        )


def test_import_is_blocked():
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code("import os\noutput['x'] = 1", {}, 10)
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code("__import__('os')", {}, 10)


def test_reserved_dunder_name_is_blocked():
    with pytest.raises(ValueError):
        CustomCodeExecutor()._run_code("output['x'] = __builtins__", {}, 10)


def test_normal_custom_code_still_works():
    code = (
        "def double(n):\n"
        "    return n * 2\n"
        "nums = [1, 2, 3]\n"
        "output['values'] = [double(i) for i in nums]\n"
        "output['joined'] = ', '.join(str(v) for v in output['values'])\n"
        "output['label'] = f\"total={sum(output['values'])}\"\n"
        "output['name'] = str(input_data['name']).upper()\n"
        "output['meta'] = input_data.get('meta', {})\n"
    )
    result = CustomCodeExecutor()._run_code(
        code, {"name": "ada", "meta": {"a": 1}}, 10
    )
    assert result == {
        "values": [2, 4, 6],
        "joined": "2, 4, 6",
        "label": "total=12",
        "name": "ADA",
        "meta": {"a": 1},
    }


def test_child_worker_clears_env_and_blocks_dangerous_operations(tmp_path):
    """Run _custom_code_worker in a fresh interpreter. The worker clears the
    inherited environment, disables core dumps and installs the audit hook
    before it calls ``_run_code``; a fake ``_run_code`` probes the result."""
    import pickle
    import subprocess
    import sys

    result_path = tmp_path / "worker_result"
    script = (
        "import sys, os\n"
        "from app.services.step_executors import _custom_code_worker, CustomCodeExecutor\n"
        "def fake(self, code, input_data, timeout):\n"
        "    obs = {'env_keys': sorted(os.environ.keys())}\n"
        "    try:\n"
        "        open('/etc/hostname').read(); obs['open'] = 'allowed'\n"
        "    except Exception as exc:\n"
        "        obs['open'] = type(exc).__name__\n"
        "    try:\n"
        "        os.system('true'); obs['system'] = 'allowed'\n"
        "    except Exception as exc:\n"
        "        obs['system'] = type(exc).__name__\n"
        "    try:\n"
        "        import socket; socket.socket().connect(('192.0.2.1', 80)); obs['socket'] = 'allowed'\n"
        "    except Exception as exc:\n"
        "        obs['socket'] = type(exc).__name__\n"
        "    try:\n"
        "        import ctypes; obs['ctypes'] = 'allowed'\n"
        "    except Exception as exc:\n"
        "        obs['ctypes'] = type(exc).__name__\n"
        "    return obs\n"
        "CustomCodeExecutor._run_code = fake\n"
        "_custom_code_worker('x = 1', {}, sys.argv[1], 10)\n"
    )
    env = dict(os.environ)
    env["SECRET_KEY"] = "should-not-leak"
    env["DATABASE_URL"] = "postgresql://user:pw@db/x"
    proc = subprocess.run(
        [sys.executable, "-c", script, str(result_path)],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    with open(result_path, "rb") as fh:
        status, obs = pickle.load(fh)
    assert status == "ok"
    assert obs["env_keys"] == []
    assert obs["open"] == "PermissionError"
    assert obs["system"] == "PermissionError"
    assert obs["socket"] == "PermissionError"
    assert obs["ctypes"] in ("PermissionError", "ImportError")
