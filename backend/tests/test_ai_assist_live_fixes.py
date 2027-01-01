"""Regression tests for AI assist fixes found during live llama.cpp testing.

These pin the fixes without touching a live model server:
  * every knowledge-base directory is loaded with normalized domain keys;
  * llama.cpp uses the OpenAI chat endpoint with thinking disabled + JSON mode;
  * the parser extracts the first JSON object from reasoning/fenced output;
  * generated database_query steps normalize the query_type alias to type;
  * /ai/health reports an unhealthy llama.cpp when /health returns HTTP >= 400.
"""

import json
from types import SimpleNamespace

import pytest

from app.api.ai import ai_health
from app.core.config import settings
from app.services import ai_service as ai_service_mod
from app.services.ai_service import AIService


def test_kb_loader_loads_all_domains_with_normalized_keys():
    service = AIService()
    expected = {
        "steering.master",
        "nodes.api_call",
        "nodes.condition",
        "nodes.custom_code",
        "nodes.delay",
        "nodes.email",
        "nodes.report",
        "nodes.sql",
        "nodes.webhook",
        "queries.query_builder",
        "forms.form_schema",
        "debugging.error_analysis",
        "admin.admin_tools",
        "cmdb.ci_type_schema",
        "tasks.assignment",
        "scheduler.cron",
        "ldap.filter",
        "reporting.report_def",
        "marketplace.description",
        "email.template",
        "webhooks.config",
    }
    assert expected.issubset(service.kb.keys())
    assert not any(key.endswith("_kb") for key in service.kb)
    assert "Cron Expression Knowledge Base" in service._get_relevant_kb(
        ["scheduler.cron"]
    )
    assert service.kb["nodes.sql"].strip()


def test_parse_response_extracts_json_from_reasoning_and_extra_data():
    service = AIService()
    assert service._parse_response('{"ok": true}') == {"ok": True}
    assert service._parse_response('```json\n{"name": "test"}\n```') == {"name": "test"}
    assert service._parse_response('Thinking {not json} then {"ok": true}') == {
        "ok": True
    }
    assert service._parse_response('{"a": 1}\n{"a": 2}') == {"a": 1}
    assert service._parse_response("[1, 2]") == {"items": [1, 2]}


class _FakeResponse:
    def __init__(self, data=None, status_code=200):
        self._data = data or {}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


@pytest.mark.asyncio
async def test_llama_cpp_uses_chat_completions_with_thinking_disabled(monkeypatch):
    service = AIService()
    requests = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, timeout=None):
            requests.append({"url": url, "json": json, "timeout": timeout})
            return _FakeResponse(
                {"choices": [{"message": {"content": '{"ok": true}'}}]}
            )

    monkeypatch.setattr(ai_service_mod.httpx, "AsyncClient", _FakeClient)
    assert await service._call_llama_cpp("generate JSON") == '{"ok": true}'
    assert len(requests) == 1
    req = requests[0]
    assert req["url"].endswith("/v1/chat/completions")
    assert req["json"]["messages"][0]["role"] == "system"
    assert req["json"]["messages"][1]["content"] == "generate JSON"
    assert req["json"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert req["json"]["response_format"] == {"type": "json_object"}
    assert "stop" not in req["json"]


@pytest.mark.asyncio
async def test_llama_cpp_retries_without_optional_fields_on_400(monkeypatch):
    service = AIService()
    payloads = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, json=None, timeout=None):
            payloads.append(json)
            if len(payloads) == 1:
                return _FakeResponse(status_code=400)
            return _FakeResponse({"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(ai_service_mod.httpx, "AsyncClient", _FakeClient)
    assert await service._call_llama_cpp("prompt") == "{}"
    assert "response_format" in payloads[0]
    assert "chat_template_kwargs" in payloads[0]
    assert "response_format" not in payloads[1]
    assert "chat_template_kwargs" not in payloads[1]
    assert payloads[1]["messages"][1]["content"] == "prompt"


@pytest.mark.asyncio
async def test_generate_workflow_normalizes_database_query_type_alias(monkeypatch):
    service = AIService()
    prompts = []

    async def fake_call(prompt):
        prompts.append(prompt)
        return json.dumps(
            {
                "name": "Test workflow",
                "steps": [
                    {
                        "step_type": "database_query",
                        "definition": {"query_type": "select", "table": "users"},
                    }
                ],
            }
        )

    monkeypatch.setattr(service, "_call_ai", fake_call)
    steps = await service.generate_workflow("list users")
    assert steps[0]["definition"]["type"] == "select"
    assert steps[0]["definition"]["table"] == "users"
    assert "Required definition fields" in prompts[0]
    assert '"type" (select|insert|update|delete|upsert), "table"' in prompts[0]


@pytest.mark.asyncio
async def test_generate_step_normalizes_database_query_type_alias(monkeypatch):
    service = AIService()

    async def fake_call(prompt):
        return json.dumps(
            {
                "step_type": "database_query",
                "definition": {"query_type": "select", "table": "users"},
            }
        )

    monkeypatch.setattr(service, "_call_ai", fake_call)
    step = await service.generate_step("list users")
    assert step["definition"]["type"] == "select"


@pytest.mark.asyncio
async def test_health_marks_llama_cpp_unhealthy_on_error_status(monkeypatch):
    saved = {
        k: getattr(settings, k)
        for k in ("ai_provider", "ai_fallback_providers", "llama_cpp_url")
    }
    try:
        object.__setattr__(settings, "ai_provider", "llama_cpp")
        object.__setattr__(settings, "ai_fallback_providers", "")
        object.__setattr__(settings, "llama_cpp_url", "http://llama.test")

        class _FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, **kwargs):
                return SimpleNamespace(status_code=500)

        monkeypatch.setattr(ai_service_mod.httpx, "AsyncClient", _FakeClient)
        payload = await ai_health()
        assert payload["providers"]["llama_cpp"]["status"] == "unhealthy"
        assert payload["status"] == "unhealthy"
    finally:
        for key, value in saved.items():
            object.__setattr__(settings, key, value)
