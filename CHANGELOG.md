# Changelog

All notable changes to this project are documented in this file.

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
format. Changes made before the initial public commit are captured in the git
history and are not listed here.

## [Unreleased]

### Added

- **N2 — Persisted AI/LLM settings (`system_settings.py`, `main.py`).** `PUT /settings/ai` now persists provider/model/base-URL/API-key/fallback chain to `system_settings` via `set_setting` instead of mutating only the in-memory `settings` object. Added a `load_ai_overrides()` startup loader (wired into `main.py`) so an admin's AI config survives restarts, mirroring the SMTP/LDAP/IMAP override pattern. `openai_api_key` and `anthropic_api_key` were added to `SECRET_SETTING_KEYS` so both keys are encrypted at rest like the other credentials. `GET /settings` continues to mask API keys as `***`.
- **N2 — Test suite** `tests/test_ai_settings_persistence.py` (7 tests): persistence, encryption-at-rest, masked-placeholder handling, GET masking, and restart reload via `load_ai_overrides`.

### Added

- **N4 — Proxy-header-aware, pluggable API rate limiting (`rate_limiter.py`, `main.py`, `core/config.py`).** Fixed the M5 per-IP limiter so it works in the intended deployment. Added `ProxyHeadersMiddleware` (registered outermost in `main.py`): when a request's socket peer is a trusted proxy (nginx), it rewrites `request.client` to the real client IP from `X-Forwarded-For` / `X-Real-IP`; rewriting is gated on the socket peer being trusted, so a direct attacker spoofing the header stays keyed on its real socket IP. The limiter is now pluggable behind a `RateLimitStore` interface with a default in-process `MemoryRateLimitStore` (single-worker) and an optional `RedisRateLimitStore` for multi-worker deployments (the production guide runs `gunicorn -w 4`, where a module-global memory store would multiply the effective limit by worker count). New settings: `RATE_LIMITER_BACKEND` (`memory` default / `redis`), `TRUSTED_PROXIES` (loopback + private Docker ranges + the Starlette test-peer host, so it works out of the box without trusting public IPs), and `REDIS_URL`.
- **N4 — Test suite** `tests/test_rate_limiter_n4.py` (17 tests): proxy rewrite from X-Forwarded-For, X-Real-IP fallback, untrusted-spoof rejection, non-http passthrough, network CIDRs; factory backend selection; memory + redis store contracts (redis driven by an in-memory fake client, no real Redis needed); and an end-to-end test proving two clients arriving from the *same* trusted socket get independent buckets.

### Changed

- **N2 — `update_ai_settings` signature.** Added `db: AsyncSession = Depends(get_db)` (previously missing, a latent `NameError` on the live route). Persistence is guarded by `_persist()`, which skips DB writes when the word is called directly without dependency injection so existing unit tests keep working.
- **N2 — `SECRET_SETTING_KEYS`** now includes `openai_api_key` and `anthropic_api_key`; updated `tests/test_findings_34_secret_encryption_at_rest.py::test_credential_keys_are_exactly_the_secrets` to match.

## [Unreleased]

### Changed

- **N5 — CORS (`main.py`, `core/config.py`).** `allow_headers` on the CORSMiddleware now includes `X-Tenant-Id` (sent by the frontend on every request for tenant switching) and `X-Request-ID` (echoed on responses for tracing); both were missing, so cross-origin preflight (OPTIONS) failed for them and tenant switching broke from a browser. Added the bundled Docker frontend origin `http://localhost:9000` (docker-compose maps `9000:80`) to `cors_origins`; only `localhost:3000`/`localhost:8000` were previously allowed, so the Docker deployment's cross-origin tenant switching preflighted-failed. `cors_origins` remains overridable via `CORS_ORIGINS` (JSON array).
- **N5 — Test suite** `tests/test_cors_n5.py` (5 tests): Docker + local-dev origins allowed, preflight carries both new headers, legacy headers still allowed, unknown origin rejected (fail-closed).
