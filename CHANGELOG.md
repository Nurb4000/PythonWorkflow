# Changelog

All notable changes to this project are documented in this file.

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
format. Changes made before the initial public commit are captured in the git
history and are not listed here.

## [Unreleased]

### Added

- **N9 — Production deployment docs and defaults hardened.** `docs/deployment/production.md` now matches the repository: removed the missing `docker-compose.prod.yml.example` copy step, replaced the non-existent `app.scripts.create_admin` with `scripts/setup_admin.py --show`, fixed broken backup/monitoring links, documented the real `/health` `/liveness` `/readiness` `/metrics` endpoints, and uses `uvicorn --workers 4` (already pinned) instead of gunicorn. `docker-compose.prod.yml` now requires `SECRET_KEY` and `POSTGRES_PASSWORD` (`${VAR:?}`), drops the host port mappings for Postgres and the backend with `ports: !reset []`, drops the dev source bind mounts with `volumes: !override`, and runs migrations plus `uvicorn` without auto-reload from the built image. `Dockerfile.frontend` uses `npm ci` with the committed `package-lock.json` on Node 20; `Dockerfile.backend` sets `PYTHONPATH=/app` and bundles `knowledge-base/`. `config.check_secret_key` now rejects empty or `CHANGE_ME...` values when `DEBUG=False`; `init_db` skips `create_all` in production so schema comes only from Alembic. New tests: `backend/tests/test_n9_deployment_defaults.py` (8 passed). `docker compose -f docker-compose.yml -f docker-compose.prod.yml config` verified: only frontend publishes `9000`, backend command includes `alembic upgrade head` with no reload, volumes are uploads/backend_data only.
- **N1 follow-on — tenant gating for all workflow routes (`api/workflows.py`, `api/workflow_import_export.py`, `services/workflow_engine.py`).** `PUT/DELETE /workflows/{id}`, version list/get/restore, associated-forms, permissions, step add/update/delete, export and duplicate now all enforce `user_can_access_workflow` (404 if missing, 403 for another tenant). Duplicate-name checks on create/update are now per tenant, so two tenants can use the same workflow name. New regression suite `tests/test_n1_workflow_route_tenant_isolation.py` (3 tests); `tests/test_workflow_versioning.py` fixture updated to carry a tenant.

### Added

- **T5.6 — Frontend theme / dark mode (`index.css`, `ThemeToggle.tsx`, `index.html`, `App.tsx`, `SettingsPage.tsx`).** Added CSS design tokens (`:root` light values + `[data-theme="dark"]` overrides) and replaced hardcoded light surfaces across CSS and 20 TSX files with variables. New `ThemeToggle` component (nav bar + Settings > Appearance card) saves the choice in `localStorage` as `theme`; an inline script in `index.html` applies the saved or system-preferred theme before first paint. Verified in the running browser: toggle switches body/card/table/input colors and persists; Settings Appearance card, Task Detail Collaboration card, Sessions modal, and WorkflowDetail Dry Run button all render correctly in dark mode.
- **Regression fix — `GET /auth/me` returned 500 (`api/auth.py`).** `list_member_tenants()` is async but was called without `await`, so the response contained a coroutine and JSON serialization failed (`'coroutine' object is not iterable`), which broke login in the UI. Now awaited; regression test added in `tests/test_auth_me_tenants.py`.

### Added

- **T3.6 — Workflow dry-run / simulation (`services/workflow_dry_run.py`, `api/workflows.py`, `WorkflowDetail.tsx`).** New `POST /workflows/{id}/dry-run` (body `{input_data}`) validates and simulates a workflow with sample input. It creates no run rows and executes no side effects: every step gets a mocked output (email/webhook/api_call/cmdb_update/human_task/form/etc. marked simulated), condition routes are evaluated with the sample input via the engine's condition evaluator, and the report lists per-step status/route/simulated output plus errors (unknown step types, custom-code syntax errors, missing target steps, bad condition expressions) and warnings (unsupported template references, unreachable steps). WorkflowDetail gets a **Dry Run** button with a sample-input prompt and a result panel. 5 tests in `tests/test_workflow_dry_run_t36.py`.

### Added

- **T3.8 — GDPR personal-data export and erasure (`api/privacy.py`, `main.py`).** New `/privacy` router. `GET /privacy/users/{id}/export` returns a JSON download of all personal data held for the user (profile without secrets, memberships, tokens/sessions metadata, notifications, audit logs, tasks, task comments/attachments, form submissions/uploads, KB comments/ratings, marketplace items/templates); admins can export any user, users can export their own. `POST /privacy/users/{id}/erase` (admin only, refuses self-erase and last active admin) anonymizes the user row into a tombstone, removes group/tenant memberships, revokes refresh tokens and API tokens, unassigns tasks, detaches form submissions/uploads, and writes an `erase_user_data` audit entry. 4 tests in `tests/test_privacy_gdpr_t38.py`.

### Added

- **T3.7 — Task delegation, reassignment, comments, attachments, and auto-escalation.** New `Task.delegated_to_user_id`, `Task.escalation_level`, `Task.escalated_at` columns plus `task_comments` and `task_attachments` tables (migration `w3x4y5z6a7b8`, merges the two previous Alembic heads). New task endpoints: `GET /tasks/assignable-users`, `POST /tasks/{id}/delegate` (current assignee or admin; records delegation history, optional note as a comment, in-app notification), `POST /tasks/{id}/reassign` (user and/or group; assignee/group member/admin), `GET`/`POST /tasks/{id}/comments`, `GET`/`POST /tasks/{id}/attachments` (10 MiB cap, stored under `data_dir/task_attachments`), `GET /tasks/{id}/attachments/{att_id}/download`. The SLA monitor (`scheduler._check_task_escalations`) now auto-escalates active tasks that breach pickup or closure OLA once: stamps `escalation_level`/`escalated_at`, records breach reasons, optionally reassigns to `custom_data.escalation_user_id`/`escalation_group_id`, and notifies the assignee and admins. TaskDetail UI adds a Collaboration card (delegate, comments, attachments) and shows delegation/escalation details. 8 tests in `tests/test_task_delegation_t37.py`.

### Added

- **T4.3 — Run input/output size limits (`workflow_engine.py`, `core/config.py`).** Added configurable caps measured as UTF-8 JSON bytes: `MAX_STEP_OUTPUT_BYTES` (default 1 MiB) rejects an oversized single step output and `MAX_RUN_CONTEXT_BYTES` (default 5 MiB) rejects an oversized trigger input up front and an oversized accumulated context after each step merge. Size violations raise `PayloadTooLargeError` (a `ValueError`, so the run trigger API returns 400) and fail the step immediately without retrying, since a retry cannot shrink the payload. Setting either limit to 0 disables that check. Test suite `tests/test_run_size_limits_t43.py` (5 tests).
- **N13 — Stale bootstrap admin password is cleared (`api/auth.py`, `api/system_settings.py`).** Added `delete_setting()`. When the bootstrapped admin changes their password (via `PUT /auth/me/password` or an admin password reset via `PUT /auth/users/{id}`), the stored `bootstrap_admin_password` setting is deleted and the `bootstrap` marker is removed from `custom_data`, so the old secret is no longer retrievable with `scripts/setup_admin.py --show`. Test suite `tests/test_bootstrap_password_cleanup_n13.py` (2 tests). Secret rotation/API-key rotation and an external secret backend remain open under N13.

### Added

- **N6 — Refresh-token rotation, server-side logout, and Active Sessions UI (`components/Auth.tsx`, `components/SessionsPanel.tsx`, `App.tsx`, `api/auth.py`, `services/auth_service.py`).** Login now stores the refresh token returned by the backend; an axios response interceptor (and the pre-expiry timer) exchanges it via `POST /auth/refresh` for a fresh token pair, so an active session no longer hits the ~24h access-token wall. `logout()` now calls `POST /auth/logout` and `POST /auth/logout-refresh` before clearing local state, so a token is revoked server-side immediately. New `DELETE /auth/sessions/{session_id}` lets a user sign out a single device (ownership checked server-side, 404 otherwise), and the new **Sessions** button in the nav bar opens an Active Sessions panel listing live sessions with per-device revoke and "Sign out everywhere" (`POST /auth/logout-all`).
- **N6 — Test suite** (`tests/test_refresh_token_rotation.py` +3 tests): single-session revoke retires the token, another user's session id returns 404 without touching the owner's session, and a missing id returns 404.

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
