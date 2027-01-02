"""Real Redis integration test for the shared rate limiter (residual 7).

Opt-in: set ``REDIS_TEST_URL`` (for example ``redis://127.0.0.1:6379/0``) to run
against a live Redis service. The default test suite uses the in-memory fake.
"""
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("REDIS_TEST_URL"),
    reason="REDIS_TEST_URL is not set; skipping live Redis rate-limiter test",
)


def test_redis_rate_limiter_against_live_service():
    from app.core.config import settings
    from app.services.rate_limiter import RedisRateLimitStore

    old_url = settings.redis_url
    old_max = settings.api_requests_per_window
    old_window = settings.api_request_window_seconds
    prefix = f"ratelimit-test-{uuid.uuid4().hex}:"
    store = RedisRateLimitStore(prefix=prefix)
    try:
        settings.redis_url = os.environ["REDIS_TEST_URL"]
        settings.api_requests_per_window = 3
        settings.api_request_window_seconds = 60
        assert [store.allow("api:1.2.3.4") for _ in range(4)] == [True, True, True, False]
        assert store.remaining("api:1.2.3.4") == 0
        assert store.allow("api:5.6.7.8") is True
        store.reset("api:1.2.3.4")
        assert store.remaining("api:1.2.3.4") == 3
        store.reset_all()
        assert store.remaining("api:5.6.7.8") == 3
    finally:
        store.reset_all()
        settings.redis_url = old_url
        settings.api_requests_per_window = old_max
        settings.api_request_window_seconds = old_window
