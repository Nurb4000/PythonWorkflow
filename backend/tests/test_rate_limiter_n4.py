"""
N4 fix tests: proxy-header-aware client keying + pluggable rate-limiter backends.

Covers three things the finding called out:
  * ProxyHeadersMiddleware recovers the real client IP from X-Forwarded-For /
    X-Real-IP when the socket peer is a trusted proxy, rewrites request.client, and --
    crucially -- does NOT rewrite when the socket is untrusted (so a direct attacker
    spoofing the header stays keyed on its real socket IP);
  * MemoryRateLimitStore and RedisRateLimitStore share one sliding-window contract
    (over-limit requests are not recorded; remaining reflects a full window), tested for
    both backends with the Redis one driven by an in-memory fake client (no real Redis);
  * get_rate_limit_store selects the configured backend, and end-to-end through the real
    app.main two different clients arriving from the *same* trusted socket (nginx) get
    independent buckets -- proving the "all users share one bucket" bug is fixed.

Limits are tuned via object.__setattr__ on settings (pydantic-settings ignores plain
assignment), exactly like test_rate_limiter.py / test_ai_usage_throttle.py.
"""
import types
import pytest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import app.core.config as config_mod
from app.core.config import settings
from app.services.rate_limiter import (
    MemoryRateLimitStore,
    ProxyHeadersMiddleware,
    RedisRateLimitStore,
    RateLimitError,
    api_rate_limiter,
    get_rate_limit_store,
)


# --------------------------------------------------------------------------- fixtures

@pytest.fixture(autouse=True)
def _isolated_limiter():
    saved_window = settings.api_request_window_seconds
    saved_max = settings.api_requests_per_window
    saved_backend = getattr(settings, "rate_limiter_backend", "memory")
    api_rate_limiter.reset_all()
    yield
    api_rate_limiter.reset_all()
    object.__setattr__(settings, "api_request_window_seconds", saved_window)
    object.__setattr__(settings, "api_requests_per_window", saved_max)
    object.__setattr__(settings, "rate_limiter_backend", saved_backend)


def _limit(n):
    object.__setattr__(settings, "api_requests_per_window", n)


def _window(sec):
    object.__setattr__(settings, "api_request_window_seconds", sec)


# ------------------------------------------------------------------ ProxyHeadersMiddleware

def _scope(client=("127.0.0.1", 50000), headers=None):
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": client,
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    return scope, sent, receive, send


async def _asgi_app(scope, receive, send):
    """Minimal async ASGI app so the middleware's `await self.app(...)` works in tests."""
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _run_asgi(mw, scope, receive, send):
    import asyncio

    return asyncio.run(mw(scope, receive, send))


def test_trusted_proxy_rewrites_client_from_xff():
    mw = ProxyHeadersMiddleware(app=_asgi_app, trusted_proxies="127.0.0.1")
    scope, _, receive, send = _scope(
        client=("127.0.0.1", 50000), headers={"X-Forwarded-For": "203.0.113.9, 127.0.0.1"}
    )
    _run_asgi(mw, scope, receive, send)
    assert scope["client"][0] == "203.0.113.9"


def test_trusted_proxy_uses_x_real_ip_when_no_xff():
    mw = ProxyHeadersMiddleware(app=_asgi_app, trusted_proxies="127.0.0.1")
    scope, _, receive, send = _scope(
        client=("127.0.0.1", 50000), headers={"X-Real-IP": "198.51.100.7"}
    )
    _run_asgi(mw, scope, receive, send)
    assert scope["client"][0] == "198.51.100.7"


def test_untrusted_socket_is_not_rewritten_even_with_spoofed_xff():
    # Socket is a public IP (untrusted); a spoofed X-Forwarded-For must NOT move the key.
    mw = ProxyHeadersMiddleware(app=_asgi_app, trusted_proxies="127.0.0.1")
    scope, _, receive, send = _scope(
        client=("8.8.8.8", 50000), headers={"X-Forwarded-For": "10.0.0.5"}
    )
    _run_asgi(mw, scope, receive, send)
    assert scope["client"] == ("8.8.8.8", 50000)


def test_non_http_scope_passes_through_untouched():
    mw = ProxyHeadersMiddleware(app=_asgi_app, trusted_proxies="127.0.0.1")
    scope = {"type": "lifespan"}
    sent = []

    async def receive():
        return {"type": "lifespan.start"}

    async def send(message):
        sent.append(message)

    _run_asgi(mw, scope, receive, send)
    assert scope == {"type": "lifespan"}


def test_trusted_proxies_supports_networks():
    mw = ProxyHeadersMiddleware(app=lambda *a, **k: None, trusted_proxies="172.17.0.0/16")
    assert mw._is_trusted("172.17.5.5")
    assert not mw._is_trusted("172.18.5.5")
    assert not mw._is_trusted("8.8.8.8")


# ------------------------------------------------------------- get_rate_limit_store factory

def test_factory_defaults_to_memory():
    object.__setattr__(settings, "rate_limiter_backend", "memory")
    assert isinstance(get_rate_limit_store(), MemoryRateLimitStore)


def test_factory_selects_redis():
    object.__setattr__(settings, "rate_limiter_backend", "redis")
    assert isinstance(get_rate_limit_store(), RedisRateLimitStore)


def test_factory_unknown_falls_back_to_memory():
    object.__setattr__(settings, "rate_limiter_backend", "wat")
    assert isinstance(get_rate_limit_store(), MemoryRateLimitStore)


# ------------------------------------------------------------- MemoryRateLimitStore

def test_memory_store_cap_and_remaining():
    _limit(3)
    s = MemoryRateLimitStore()
    assert [s.allow("k") for _ in range(4)] == [True, True, True, False]
    assert s.remaining("k") == 0


def test_memory_store_enforce_raises():
    _limit(1)
    s = MemoryRateLimitStore()
    s.enforce("k")
    with pytest.raises(RateLimitError):
        s.enforce("k")


def test_memory_store_keys_isolated():
    _limit(1)
    s = MemoryRateLimitStore()
    assert s.allow("a") and not s.allow("a")
    assert s.allow("b")  # different key unaffected


def test_memory_store_reset_and_reset_all():
    _limit(1)
    s = MemoryRateLimitStore()
    assert s.allow("a") and not s.allow("a")
    s.reset("a")
    assert s.allow("a")
    # Exhaust both keys, then reset_all restores the full budget for each.
    s.allow("a"); s.allow("a")
    s.allow("b"); s.allow("b")
    s.reset_all()
    assert s.allow("a")  # recovered after reset
    assert s.allow("b")


# ------------------------------------------------------------- RedisRateLimitStore (fake client)

class _FakeRedis:
    """Minimal sorted-set redis surface used by RedisRateLimitStore."""

    def __init__(self):
        self.z: dict[str, dict[str, float]] = {}

    def zadd(self, key, mapping):
        self.z.setdefault(key, {}).update(mapping)

    def zremrangebyscore(self, key, lo, hi):
        self.z[key] = {m: v for m, v in self.z.get(key, {}).items() if not (lo <= v <= hi)}

    def zcard(self, key):
        return len(self.z.get(key, {}))

    def delete(self, *keys):
        for k in keys:
            self.z.pop(k, None)

    def scan(self, cursor, match=None, count=None):
        import fnmatch

        return 0, [k for k in self.z if fnmatch.fnmatch(k, match or "*")]


def test_redis_store_matches_memory_contract():
    _limit(3)
    s = RedisRateLimitStore(client=_FakeRedis())
    # Same cap semantics as memory: exactly `max` allowed, over-limit not recorded.
    assert [s.allow("api:1.2.3.4") for _ in range(4)] == [True, True, True, False]
    assert s.remaining("api:1.2.3.4") == 0


def test_redis_store_keys_isolated():
    _limit(1)
    s = RedisRateLimitStore(client=_FakeRedis())
    assert s.allow("api:a") and not s.allow("api:a")
    assert s.allow("api:b")


def test_redis_reset_all_clears_namespaced_keys_only():
    s = RedisRateLimitStore(client=_FakeRedis())
    s.allow("api:x")
    # A key outside our namespace must survive reset_all (shared Redis safety).
    s._client.z["other:namespace"] = {"m": 123.0}
    s.reset_all()
    assert "ratelimit:api:x" not in s._client.z
    assert s._client.z.get("other:namespace") == {"m": 123.0}


# ------------------------------------------------------------- End-to-end through app.main

def _override_auth(app):
    from app.api.auth import get_current_developer, get_current_user
    from app.core.database import get_db

    class FakeUser:
        id = 1
        role = "developer"

    app.dependency_overrides[get_current_developer] = lambda: FakeUser()
    app.dependency_overrides[get_current_user] = lambda: FakeUser()

    async def fake_get_db():
        yield object()

    app.dependency_overrides[get_db] = fake_get_db


def test_two_clients_from_same_socket_get_independent_buckets():
    """The core N4 regression: two real clients arriving from the *same* trusted socket
    (nginx / 127.0.0.1) must be rate-limited independently via X-Forwarded-For."""
    from app.main import app
    from app.services.rate_limiter import api_rate_limiter

    _override_auth(app)
    _limit(2)
    api_rate_limiter.reset_all()
    client = TestClient(app, raise_server_exceptions=False)
    try:
        # IP_A: two allowed, third over the cap. All POSTs (the route is POST-only) so
        # each request consumes a slot; with limit=2 the third is throttled.
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "203.0.113.10"}).status_code != 429
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "203.0.113.10"}).status_code != 429
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 429
        # IP_B, arriving from the same socket, still has its full budget.
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}, headers={"X-Forwarded-For": "203.0.113.99"}).status_code != 429
    finally:
        app.dependency_overrides.clear()
        api_rate_limiter.reset_all()


def test_no_xff_keeps_socket_ip_as_key():
    """Without a proxy header the client is keyed on its socket IP (127.0.0.1), so all
    TestClient requests share one bucket -- unchanged prior behavior."""
    from app.main import app
    from app.services.rate_limiter import api_rate_limiter

    _override_auth(app)
    _limit(1)
    api_rate_limiter.reset_all()
    client = TestClient(app, raise_server_exceptions=False)
    try:
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}).status_code != 429
        assert client.post("/data-query/sql", json={"sql": "SELECT 1"}).status_code == 429
    finally:
        app.dependency_overrides.clear()
        api_rate_limiter.reset_all()
