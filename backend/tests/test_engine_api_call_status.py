"""Engine item 11: API call status handling and header mutation.

Before:
  * APICallExecutor returned the response record for any HTTP status, so a
    downstream 500 marked the step completed (no retry, no failure route).
  * ``headers.update(input_data)`` mutated the step definition's headers dict
    in place, so input values (for example tokens) were written back into the
    stored workflow definition.
Now: 4xx/5xx raises ValueError by default (``fail_on_error: false`` restores
the old behaviour), and headers are merged on a copy.
"""
import pytest

from app.services.step_executors import APICallExecutor, _PinnedTarget


class _FakeResponse:
    def __init__(self, status_code, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {"content-type": "text/plain"}

    def json(self):
        return {"ok": True}


class _FakeClient:
    def __init__(self, response, seen):
        self._response = response
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, **kwargs):
        self._seen.append(kwargs)
        return self._response


def _patch_http(monkeypatch, response, seen):
    # SSRF DNS-rebinding fix: executors resolve+pin through _resolve_safe_target.
    # Patch that DNS/validation boundary; the fake client captures the request.
    monkeypatch.setattr(
        "app.services.step_executors._resolve_safe_target",
        lambda url, allow_loopback=False: _PinnedTarget(
            url=url, host_header="api.example.com", extensions={}),
    )
    monkeypatch.setattr(
        "app.services.step_executors.httpx.AsyncClient",
        lambda *a, **k: _FakeClient(response, seen),
    )


async def _run(definition, input_data=None):
    return await APICallExecutor().execute(input_data or {}, definition)


@pytest.mark.asyncio
async def test_http_500_is_a_step_failure_by_default(monkeypatch):
    seen = []
    _patch_http(monkeypatch, _FakeResponse(500, "upstream exploded"), seen)
    with pytest.raises(ValueError, match="HTTP 500"):
        await _run({"method": "POST", "url": "https://api.example.com/x", "body": {}})


@pytest.mark.asyncio
async def test_http_404_is_a_step_failure_by_default(monkeypatch):
    seen = []
    _patch_http(monkeypatch, _FakeResponse(404, "missing"), seen)
    with pytest.raises(ValueError, match="HTTP 404"):
        await _run({"method": "GET", "url": "https://api.example.com/x"})


@pytest.mark.asyncio
async def test_fail_on_error_false_keeps_old_behaviour(monkeypatch):
    seen = []
    _patch_http(monkeypatch, _FakeResponse(503, "try later"), seen)
    result = await _run({
        "method": "GET",
        "url": "https://api.example.com/x",
        "fail_on_error": False,
    })
    assert result["status_code"] == 503
    assert result["body"] == "try later"


@pytest.mark.asyncio
async def test_http_200_returns_response(monkeypatch):
    seen = []
    _patch_http(monkeypatch, _FakeResponse(200, "fine", {"content-type": "application/json"}), seen)
    result = await _run({"method": "GET", "url": "https://api.example.com/x"})
    assert result["status_code"] == 200
    assert result["body"] == {"ok": True}


@pytest.mark.asyncio
async def test_headers_input_merge_does_not_mutate_step_definition(monkeypatch):
    seen = []
    _patch_http(monkeypatch, _FakeResponse(200, "ok"), seen)
    definition = {
        "method": "POST",
        "url": "https://api.example.com/x",
        "headers": {"$input": "1", "Content-Type": "application/json"},
        "body": {"$input": "1"},
    }
    result = await _run(definition, {"token": "secret-token", "name": "Ada"})
    assert result["status_code"] == 200
    # The stored definition was not changed.
    assert definition["headers"] == {"$input": "1", "Content-Type": "application/json"}
    # The actual request did receive the merged input headers.
    assert seen[0]["headers"]["token"] == "secret-token"
