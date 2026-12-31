"""Security finding: SSRF DNS-rebinding TOCTOU.

Before, the executors called ``_is_safe_url`` (DNS lookup #1, validate) and then
handed the original hostname URL to ``httpx`` (DNS lookup #2, connect). A
short-TTL DNS answer could pass the check as a public IP and then resolve to
127.0.0.1 / 169.254.169.254 for the actual connection.

Fix: ``_resolve_safe_target`` performs ONE lookup, rejects private/loopback/
reserved/multicast answers, and rewrites the URL to the approved IP literal.
The original host goes in the Host header, and for HTTPS the original hostname
is passed as ``sni_hostname`` so TLS certificate verification still works.
"""
import asyncio
import http.server
import socket
import socketserver
import threading

import httpx
import pytest

import app.services.step_executors as se
from app.services.step_executors import (
    APICallExecutor,
    WebhookExecutor,
    _PinnedTarget,
    _prepare_pinned_request,
    _resolve_safe_target,
)


def _addr(ip: str, port: int = 80):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
    return (family, socket.SOCK_STREAM, 6, "", sockaddr)


def _fake_getaddrinfo(ips, calls=None):
    def fake(host, port, *args, **kwargs):
        if calls is not None:
            calls.append((host, port))
        return [_addr(ip, port) for ip in ips]
    return fake


def test_http_hostname_is_pinned_to_public_ip_with_host_header(monkeypatch):
    calls = []
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["93.184.216.34"], calls))
    target = _resolve_safe_target("http://api.evil.test:8080/v1/items?x=1")
    assert target.url == "http://93.184.216.34:8080/v1/items?x=1"
    assert target.host_header == "api.evil.test:8080"
    assert target.extensions == {}
    assert calls == [("api.evil.test", 8080)]


def test_https_hostname_sets_sni_and_default_port(monkeypatch):
    calls = []
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["93.184.216.34"], calls))
    target = _resolve_safe_target("https://api.evil.test/hook")
    assert target.url == "https://93.184.216.34/hook"
    assert target.host_header == "api.evil.test"
    assert target.extensions == {"sni_hostname": "api.evil.test"}
    assert calls == [("api.evil.test", 443)]


@pytest.mark.parametrize("ips", [["127.0.0.1"], ["93.184.216.34", "10.0.0.5"], ["169.254.169.254"]])
def test_any_private_answer_blocks_the_host(monkeypatch, ips):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(ips))
    with pytest.raises(ValueError, match="blocked address|resolves to blocked"):
        _resolve_safe_target("http://rebind.test/")


def test_loopback_and_bad_schemes_are_rejected():
    for url in (
        "http://localhost:8080/x",
        "http://127.0.0.1/x",
        "http://[::1]/x",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
    ):
        with pytest.raises(ValueError):
            _resolve_safe_target(url)


def test_dns_failure_fails_closed(monkeypatch):
    def fail(*a, **k):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ValueError, match="failed DNS resolution"):
        _resolve_safe_target("http://missing.test/")


def test_prepare_replaces_existing_host_header(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["93.184.216.34"]))
    target, headers = _prepare_pinned_request(
        "https://api.evil.test/x", {"host": "attacker.example", "X-Api": "1"}
    )
    assert target.host_header == "api.evil.test"
    assert headers == {"X-Api": "1", "Host": "api.evil.test"}


class _CaptureClient:
    def __init__(self, seen):
        self.seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, **kwargs):
        self.seen.append(kwargs)
        return httpx.Response(200, json={"ok": True})


@pytest.mark.asyncio
async def test_api_call_resolves_once_and_connects_to_pinned_ip(monkeypatch):
    calls = []
    # A rebinding DNS server would answer differently on a second lookup.
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])

    def rebinding(host, port, *a, **k):
        calls.append((host, port))
        return [_addr(next(answers)[0], port)]

    monkeypatch.setattr(socket, "getaddrinfo", rebinding)
    seen = []
    monkeypatch.setattr(se.httpx, "AsyncClient", lambda *a, **k: _CaptureClient(seen))

    result = await APICallExecutor().execute(
        {}, {"method": "GET", "url": "https://rebind.test/secret?q=1"}
    )
    assert result["status_code"] == 200
    assert len(calls) == 1  # one lookup only; the request itself used the pinned IP
    sent = seen[0]
    assert sent["url"] == "https://93.184.216.34/secret?q=1"
    assert sent["headers"]["Host"] == "rebind.test"
    assert sent["extensions"] == {"sni_hostname": "rebind.test"}


@pytest.mark.asyncio
async def test_webhook_executor_also_uses_pinned_ip(monkeypatch):
    calls = []
    monkeypatch.setattr(
        socket, "getaddrinfo", _fake_getaddrinfo(["93.184.216.34"], calls)
    )
    seen = []
    monkeypatch.setattr(se.httpx, "AsyncClient", lambda *a, **k: _CaptureClient(seen))

    result = await WebhookExecutor().execute(
        {"a": 1}, {"url": "http://hook.test:8080/notify"}
    )
    assert result["status_code"] == 200
    assert len(calls) == 1
    sent = seen[0]
    assert sent["url"] == "http://93.184.216.34:8080/notify"
    assert sent["headers"]["Host"] == "hook.test:8080"


@pytest.mark.asyncio
async def test_api_call_blocks_rebinding_answer_before_request(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo(["127.0.0.1"]))
    seen = []
    monkeypatch.setattr(se.httpx, "AsyncClient", lambda *a, **k: _CaptureClient(seen))
    with pytest.raises(ValueError, match="blocked for security"):
        await APICallExecutor().execute({}, {"method": "GET", "url": "http://rebind.test/x"})
    assert seen == []


@pytest.mark.asyncio
async def test_pinned_request_preserves_host_header_on_real_http_server():
    """End-to-end: pinning localhost to 127.0.0.1 still sends Host: localhost."""
    seen_host = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen_host["host"] = self.headers.get("Host")
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            target, headers = _prepare_pinned_request(
                f"http://localhost:{port}/x", {"X-Test": "1"}, allow_loopback=True
            )
            assert target.url == f"http://127.0.0.1:{port}/x"
            async with httpx.AsyncClient() as client:
                resp = await client.request(
                    "GET", target.url, headers=headers,
                    extensions=target.extensions, timeout=5,
                )
        finally:
            srv.shutdown()
    assert resp.status_code == 200
    assert seen_host["host"] == f"localhost:{port}"
