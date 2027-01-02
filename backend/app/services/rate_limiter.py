"""
Shared API rate limiter (per-client sliding window).

Login brute-force protection (``app.api.auth``) already bounds ``POST /auth/login``
and a per-user AI cost throttle (``app.services.ai_usage_service``) caps paid LLM
calls per account. But the high-cost / high-touch endpoints -- ``/ai/*``,
``/data-query/*`` and ``/data-export/*`` -- had *no* request-frequency limit at
all, so a single source could flood them (DoS) or, for AI, rack up unbounded LLM
cost across many accounts.

This module provides:

* A pluggable sliding-window :class:`RateLimitStore` (see below) plus a FastAPI
  dependency (``require_api_rate_limit``) that enforces a per-client cap on those
  endpoints and maps an over-limit result to HTTP 429 with a ``Retry-After`` header.
* A small trusted-proxy-aware :class:`ProxyHeadersMiddleware` that recovers the real
  client IP from proxy headers so the per-client key is actually per *client*.

Design notes:
* The limiter mirrors the existing sliding-window style used by the login guard and
  the webhook limiter (monotonic timestamps, prune-then-count) but is factored into a
  reusable, dependency-free interface so every endpoint shares one implementation.
* Limits are read from ``settings`` on every call (like ``ai_usage_service``) so
  operators can tune them via env vars without restarting, and tests can raise or
  lower them.
* The hot path (``RateLimitStore``) has no FastAPI dependency, so it is unit-testable
  without the API layer; only ``require_api_rate_limit`` translates the result into an
  HTTP response.

N4 fix (proxy headers + per-process):
  Historically the client key was ``request.client.host`` -- the transport socket IP.
  Behind the bundled nginx that is always the nginx container's IP, so *all* real
  clients shared a single bucket (one busy user throttled everyone; login lockouts
  treated every account as one source). This module adds
  :class:`ProxyHeadersMiddleware`, which rewrites ``request.client`` to the real client
  IP from ``X-Forwarded-For`` / ``X-Real-IP`` -- but *only* when the socket peer is a
  trusted proxy, so a direct attacker cannot spoof the header to escape its bucket.
  The limiter is also pluggable: :class:`MemoryRateLimitStore` (default, single-worker)
  and :class:`RedisRateLimitStore` (shared multi-worker store). Because the production
  guide runs multiple Gunicorn workers, a module-global memory store would multiply the
  effective limit by worker count; operators of multi-worker deployments should set
  ``RATE_LIMITER_BACKEND=redis`` (and ``REDIS_URL``) so every worker shares one bucket.
"""
import ipaddress
import time
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from typing import Optional

from fastapi import HTTPException, Request
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings


class RateLimitError(Exception):
    """Raised internally when a key exceeds its window quota (maps to HTTP 429)."""

    def __init__(self, window_seconds: float):
        self.window_seconds = int(window_seconds)
        super().__init__("API rate limit exceeded")


class RateLimitStore(ABC):
    """Sliding-window counter backend.

    Two implementations ship with this module: :class:`MemoryRateLimitStore` (default,
    in-process, single-worker) and :class:`RedisRateLimitStore` (shared across workers).
    Both read the window / quota from ``settings`` on every call, so tests can tune them
    and operators can change limits without restarting.
    """

    @property
    @abstractmethod
    def max_requests(self) -> int: ...

    @property
    @abstractmethod
    def window_seconds(self) -> float: ...

    @abstractmethod
    def allow(self, key: str) -> bool: ...

    def enforce(self, key: str) -> None:
        """Consume a slot for *key* or raise :class:`RateLimitError`.

        The single decision point used by the FastAPI dependency; keeping it here
        (rather than in an endpoint) makes the throttle unit-testable without importing
        the API layer.
        """
        if not self.allow(key):
            raise RateLimitError(self.window_seconds)

    @abstractmethod
    def remaining(self, key: str) -> int: ...

    @abstractmethod
    def reset(self, key: str) -> None: ...

    @abstractmethod
    def reset_all(self) -> None: ...


class MemoryRateLimitStore(RateLimitStore):
    """In-process sliding-window counter (default; single-worker deployments).

    asyncio runs single-threaded and every FastAPI handler is a coroutine on that event
    loop, so the synchronous read-modify-write here is safe across requests (same
    guarantee as the login / webhook limiters). Not shared across processes, so it must
    only be used with a single worker.
    """

    def __init__(self) -> None:
        self._requests: dict[str, deque[float]] = defaultdict(deque)

    @property
    def max_requests(self) -> int:
        return int(getattr(settings, "api_requests_per_window", 60))

    @property
    def window_seconds(self) -> float:
        # Keep as float so short windows (e.g. in tests) are not truncated to 0.
        return float(getattr(settings, "api_request_window_seconds", 60))

    def _prune(self, key: str, now: float) -> None:
        dq = self._requests[key]
        cutoff = now - self.window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()

    def allow(self, key: str) -> bool:
        """Record a request for *key*; return True if allowed, False if over quota.

        Does not record when over limit so the window recovers naturally.
        """
        now = time.monotonic()
        self._prune(key, now)
        dq = self._requests[key]
        if len(dq) >= self.max_requests:
            return False
        dq.append(now)
        return True

    def remaining(self, key: str) -> int:
        now = time.monotonic()
        self._prune(key, now)
        return max(0, self.max_requests - len(self._requests[key]))

    def reset(self, key: str) -> None:
        self._requests.pop(key, None)

    def reset_all(self) -> None:
        self._requests.clear()


def _parse_sentinel_hosts(raw: str) -> list[tuple[str, int]]:
    """Parse 'host:port,host:port' into a list of (host, port) tuples."""
    hosts: list[tuple[str, int]] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        host, sep, port = part.rpartition(":")
        if not sep:
            host, port = part, "26379"
        try:
            port_num = int(port)
        except ValueError:
            continue
        if host:
            hosts.append((host.strip(), port_num))
    return hosts


class RedisRateLimitStore(RateLimitStore):
    """Redis-backed sliding-window counter for multi-worker deployments.

    Uses a sorted set per key (member = ``"<now>:<uuid>"``, score = ``now`` wall-clock
    time, which is comparable across processes unlike ``time.monotonic``). On each
    request we add the entry, prune anything older than the window, and count what
    remains. Requires the optional ``redis`` package and ``REDIS_URL``; both are imported
    / connected lazily so the app still runs with a single worker (the default) and so
    tests can inject an in-memory fake client.
    """

    KEY_PREFIX = "ratelimit:"

    def __init__(self, client=None, prefix: str = KEY_PREFIX) -> None:
        self._client = client  # injected in tests / dependency-injected elsewhere
        self._prefix = prefix
        self._connected = client is not None

    @property
    def max_requests(self) -> int:
        return int(getattr(settings, "api_requests_per_window", 60))

    @property
    def window_seconds(self) -> float:
        return float(getattr(settings, "api_request_window_seconds", 60))

    def _ensure(self) -> None:
        if self._connected:
            return
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "rate_limiter_backend='redis' requires the optional 'redis' package "
                "(pip install redis) and REDIS_URL to be set."
            ) from exc
        url = getattr(settings, "redis_url", None)
        sentinel_hosts = _parse_sentinel_hosts(
            getattr(settings, "redis_sentinel_hosts", "") or ""
        )
        if sentinel_hosts:
            from urllib.parse import urlsplit

            from redis.sentinel import Sentinel

            parsed = urlsplit(url) if url else None
            password = parsed.password if parsed else None
            username = parsed.username if parsed else None
            db = 0
            if parsed is not None and parsed.path and parsed.path != "/":
                try:
                    db = int(parsed.path.strip("/"))
                except ValueError:
                    db = 0
            sentinel_password = getattr(settings, "redis_sentinel_password", "") or password
            sentinel_kwargs = {"password": sentinel_password} if sentinel_password else {}
            master_kwargs = {}
            if username:
                master_kwargs["username"] = username
            if password:
                master_kwargs["password"] = password
            if db:
                master_kwargs["db"] = db
            master_name = (getattr(settings, "redis_sentinel_master", "") or "mymaster").strip()
            sentinel = Sentinel(sentinel_hosts, sentinel_kwargs=sentinel_kwargs)
            self._client = sentinel.master_for(
                master_name or "mymaster", redis_class=redis.Redis, **master_kwargs
            )
            self._connected = True
            return
        if not url:
            raise RuntimeError(
                "rate_limiter_backend='redis' requires REDIS_URL or REDIS_SENTINEL_HOSTS to be set."
            )
        self._client = redis.Redis.from_url(url)
        self._connected = True

    def _namespaced(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def allow(self, key: str) -> bool:
        self._ensure()
        assert self._client is not None
        now = time.time()
        k = self._namespaced(key)
        # Prune first, then decide -- mirroring the memory store: an over-limit request
        # is NOT recorded, so the window recovers as entries age and `remaining` reflects
        # a genuinely full window (rather than resetting to the cap like a delete would).
        self._client.zremrangebyscore(k, 0, now - self.window_seconds)
        if int(self._client.zcard(k)) >= self.max_requests:
            return False
        # Unique member so simultaneous requests in the same microsecond don't collapse.
        member = f"{now:.9f}:{id(self)}{now!s}".replace(".", "_")
        self._client.zadd(k, {member: now})
        return True

    def remaining(self, key: str) -> int:
        self._ensure()
        assert self._client is not None
        now = time.time()
        k = self._namespaced(key)
        self._client.zremrangebyscore(k, 0, now - self.window_seconds)
        return max(0, self.max_requests - int(self._client.zcard(k)))

    def reset(self, key: str) -> None:
        self._ensure()
        assert self._client is not None
        self._client.delete(self._namespaced(key))

    def reset_all(self) -> None:
        self._ensure()
        assert self._client is not None
        match = f"{self._prefix}*"
        cursor = "0"
        while True:
            cursor, keys = self._client.scan(cursor, match=match, count=100)
            if keys:
                self._client.delete(*keys)
            if cursor == 0 or cursor == b"0":
                break


def get_rate_limit_store() -> RateLimitStore:
    """Return the configured limiter backend (``RATE_LIMITER_BACKEND``).

    ``memory`` (default) is a single-worker in-process store; ``redis`` shares one
    bucket across Gunicorn workers and needs ``REDIS_URL`` plus the optional ``redis``
    package. Unknown values fall back to memory with a logged warning.
    """
    backend = str(getattr(settings, "rate_limiter_backend", "memory")).lower()
    if backend == "redis":
        return RedisRateLimitStore()
    if backend != "memory":
        from app.core.config import logger  # local import to avoid a cycle at boot
        logger.warning("Unknown RATE_LIMITER_BACKEND=%r; using in-memory store.", backend)
    return MemoryRateLimitStore()


# Shared limiter instance for the general API / data / AI request-frequency cap.
api_rate_limiter = get_rate_limit_store()


def _client_ip(request: Optional[Request]) -> str:
    """Return the client's transport socket IP (not the spoofable X-Forwarded-For).

    After :class:`ProxyHeadersMiddleware` runs, ``request.client.host`` is the real
    client IP when the connection came from a trusted proxy (nginx), and the socket IP
    otherwise. Keying on it -- rather than reading X-Forwarded-For directly here -- means
    an untrusted proxy in front cannot spread one attacker across many forged source IPs.
    ``None`` is allowed for direct coroutine calls in tests and for internal callers
    without an HTTP request.
    """
    client = getattr(request, "client", None)
    if client is not None and getattr(client, "host", None):
        return client.host
    return "unknown"


def require_api_rate_limit(request: Request) -> None:
    """FastAPI dependency: reject with HTTP 429 when the client IP is over quota.

    Apply it to a router with ``APIRouter(dependencies=[Depends(require_api_rate_limit)])``
    or ``app.include_router(r, dependencies=[Depends(require_api_rate_limit)])`` so
    every route in that router shares the per-IP cap. Cheap and auth-independent, so it
    bounds request frequency before any heavier dependency (DB lookups, model calls) runs.
    """
    key = f"api:{_client_ip(request)}"
    try:
        api_rate_limiter.enforce(key)
    except RateLimitError as e:
        remaining = int(api_rate_limiter.remaining(key))
        raise HTTPException(
            status_code=429,
            detail=(
                "API rate limit exceeded. Try again in ~{}s ({} requests "
                "remaining in the next window)."
            ).format(e.window_seconds, remaining),
            headers={"Retry-After": str(e.window_seconds)},
        )


async def require_export_rate_limit(request: Request) -> None:
    """Export-router variant of :func:`require_api_rate_limit` (G7).

    Same per-client sliding-window guard and 429 response, but an over-limit event on a
    /data-export path also emits a best-effort admin alert. Kept separate so /ai/* and
    /data-query/* throttling stays silent; making the shared dependency async would also
    break its existing synchronous callers.
    """
    key = f"api:{_client_ip(request)}"
    try:
        api_rate_limiter.enforce(key)
    except RateLimitError as e:
        # Lazy import avoids pulling notification services into the hot path of every
        # request and keeps the RateLimiter unit-testable in isolation.
        from app.services.export_alert_service import alert_export_rate_limited

        url = getattr(request, "url", None)
        try:
            await alert_export_rate_limited(
                client_ip=_client_ip(request),
                path=getattr(url, "path", None) or "/data-export",
                retry_after=e.window_seconds,
                limit=api_rate_limiter.max_requests,
                window_seconds=e.window_seconds,
            )
        except Exception:
            # Alerting is best-effort; a notification failure must never turn the 429 into
            # a 500 or swallow the Retry-After header.
            pass
        remaining = int(api_rate_limiter.remaining(key))
        raise HTTPException(
            status_code=429,
            detail=(
                "API rate limit exceeded. Try again in ~{}s ({} requests "
                "remaining in the next window)."
            ).format(e.window_seconds, remaining),
            headers={"Retry-After": str(e.window_seconds)},
        )


class ProxyHeadersMiddleware:
    """Rewrite ``request.client`` to the real client IP from proxy headers.

    A minimal, dependency-free reimplementation of Starlette's ``ProxyHeadersMiddleware``
    (not present in the pinned starlette version). When a request's socket peer is one of
    the configured trusted proxies (nginx), it recovers the real client IP from
    ``X-Forwarded-For`` / ``X-Real-IP`` and rewrites ``scope["client"]`` so downstream
    code -- notably the per-client rate limiter -- keys on the true source instead of the
    proxy.

    Security: rewriting is gated on the socket peer being a *trusted* proxy, so a client
    that talks to the backend directly (bypassing nginx) and spoofs ``X-Forwarded-For``
    is still keyed on its real socket IP. Only trusted-proxy connections honor the headers.
    """

    def __init__(self, app: ASGIApp, trusted_proxies: Optional[str] = None) -> None:
        self.app = app
        self._networks, self._hosts = self._parse_trusted(
            trusted_proxies if trusted_proxies is not None else settings.trusted_proxies
        )

    @staticmethod
    def _parse_trusted(value: str) -> tuple[list[ipaddress._BaseNetwork], set[str]]:
        """Split the trusted list into IP networks and bare hostnames.

        Bare names (e.g. the Starlette TestClient peer ``testclient``) cannot be parsed
        as IPs, so they are tracked separately and matched by exact string.
        """
        nets: list[ipaddress._BaseNetwork] = []
        hosts: set[str] = set()
        for spec in (value or "").split(","):
            spec = spec.strip()
            if not spec:
                continue
            try:
                if "/" in spec:
                    nets.append(ipaddress.ip_network(spec, strict=False))
                else:
                    nets.append(ipaddress.ip_network(f"{spec}/32" if ":" not in spec else f"{spec}/128", strict=False))
            except ValueError:
                # Not an IP/CIDR -- treat as a bare hostname to match exactly.
                hosts.add(spec)
        return nets, hosts

    def _is_trusted(self, host: str) -> bool:
        if host in self._hosts:
            return True
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(addr in net for net in self._networks)

    def _real_ip_from_headers(self, headers, socket_host: str) -> Optional[str]:
        # X-Forwarded-For is comma-separated (client, proxy1, proxy2...); nginx appends
        # $proxy_add_x_forwarded_for, so the rightmost *untrusted* IP is the real client.
        xff = headers.get("x-forwarded-for")
        if xff:
            for raw in reversed(xff.split(",")):
                ip = raw.strip()
                if ip and not self._is_trusted(ip):
                    return ip
        # X-Real-IP is a single IP nginx sets from $remote_addr.
        xrip = headers.get("x-real-ip")
        if xrip:
            ip = xrip.strip()
            if ip and not self._is_trusted(ip):
                return ip
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Read headers/client before possibly rewriting scope.
        request = StarletteRequest(scope, receive=receive, send=send)
        socket_host = request.client.host if request.client else None
        if socket_host and self._is_trusted(socket_host):
            real_ip = self._real_ip_from_headers(request.headers, socket_host)
            if real_ip:
                port = request.client.port if request.client else 0
                scope["client"] = (real_ip, port)

        await self.app(scope, receive, send)
