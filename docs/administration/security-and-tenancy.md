# Security, Tenancy, and Permissions

This guide covers the access rules enforced by the backend: request security,
multi-tenant data isolation, CSV export restrictions, and role-based field
permissions. For login options, see [User Management](./user-management.md),
[OIDC SSO](./sso-oidc.md), and [SAML SSO](./sso-saml.md).

## Security

- **SSRF Protection**: Blocks private/loopback IPs in API calls
- **Webhook Secrets**: HMAC verification for incoming webhooks (fails closed when unset)
- **Role-Based Access**: Admin/Developer/Staff/User permissions
- **Rate Limiting & Brute-Force Protection** (shipped): per-username lockout + per-IP rate limiting on `POST /auth/login`; a shared per-IP sliding-window limiter (`app.services.rate_limiter`, wired via the `require_api_rate_limit` dependency) also bounds request frequency on the high-cost / high-touch routers — `/ai/*` (on top of the per-user AI cost throttle), `/data-query/*` and `/data-export/*` — returning HTTP 429 with a `Retry-After` header when a source IP exceeds the cap. `/data-export/*` uses the alerting variant (`require_export_rate_limit`, G7) so throttled and cap-sized exports notify admins through the configured channels. Limits are env-configurable (`API_REQUESTS_PER_WINDOW`, `API_REQUEST_WINDOW_SECONDS`).
- **Code Sandboxing**: Custom code steps run in a forked child process. The code passes a restricted AST check (no dunder or frame attributes, no imports, no `str.format` attribute traversal), runs with restricted builtins and proxied `input_data`, and the child clears its environment and installs an audit hook that denies process creation, network access, native-code loading and file access (except the result temp file). CPU/memory limits and a hard timeout bound runaway code. By default this is a Python-level boundary. For a container boundary, set `CUSTOM_CODE_SANDBOX_MODE=docker` (and `CUSTOM_CODE_DOCKER_IMAGE` if needed): each custom-code step then runs in a locked-down container with `--network none`, read-only filesystem, all capabilities dropped, `no-new-privileges`, low PID/memory limits and an unprivileged user, while the same Python AST sandbox still runs inside it. The Docker CLI and image must be available to the backend host; if they are missing the step fails closed.
- **Export Denylist**: CSV export hard-strips sensitive columns (`password_hash`, `ldap_dn`, `custom_data`, tokens, keys) via a secret-column denylist on top of table-level RBAC — prevents bulk-dumping secrets.
## Multi-Tenancy

- **Shared-Schema Isolation**: Tenant-owned rows carry a `tenant_id`. Every content domain is scoped to the caller's tenant at the SQL level — workflows, runs/steps/tasks, forms and notifications, CMDB, KB, services, schedules, fields, reports, SQL views, marketplace, custom fields, date targets and the email log — and workflow access checks fail closed for every role
- **Per-Tenant Switching**: Send `X-Tenant-Id` on any request to operate as a member of another tenant; resolved and membership-validated by `get_current_user`, then applied by `scope_current_tenant` — no per-endpoint changes needed
- **Multiple Tenants Per User**: `user_tenants` association table lets a user belong to several tenants while `User.tenant_id` remains their default/primary tenant
- **Tenant Provisioning API**: Admin-only CRUD over `Tenant` records (create/list/get/update) with unique-slug enforcement (409) and not-found (404); tenant records also carry optional run quotas (`max_concurrent_runs`, `max_run_duration_seconds`, `max_steps_per_run`, `max_run_input_bytes`, 0 = no tenant-specific limit). Quota violations at run trigger return HTTP 429; duration quotas cap the run timeout; see [Workflow Engine](../features/workflow-engine.md) for details
- **Membership Management**: Admin endpoints to list/add/remove a user's membership in a tenant
- **Platform Scope**: Callers with no tenant get an unscoped view; every real user has a non-null `tenant_id` after provisioning
- **UI Tenant Switcher**: The navbar shows a tenant dropdown for users in multiple tenants. Selection is persisted to `localStorage` and sent as the `X-Tenant-Id` header on every request (services/api.ts); switching reloads the page so all open pages re-fetch scoped data. `/auth/me` returns the user's `tenants` and resolved `active_tenant_id`; a stale selection that yields 403 is auto-reset to the default tenant
## Export Column Policy

CSV export applies **defense in depth** so sensitive fields can never be bulk-dumped:
1. **Table-level RBAC** — both endpoints call `query_security_service.validate_query_access(..., "view")` and return `403` without access (same guard as `/data-query/build`).
2. **Secret-column denylist** — `data_query_service._SECRET_EXPORT_COLUMNS` is the source of truth. `strip_secret_export_columns()` removes any of these even when explicitly requested: `password_hash`, `ldap_dn`, `custom_data`, `refresh_token`, `api_token`, `token`, `secret`, `private_key`, `auth_token`. Applied to both table and query export.
3. **Field-level RBAC** — when a `current_user` is present, per-user visible fields are also applied.
- **Limits**: default `limit` 10,000, hard cap 100,000 (`Query(ge=1, le=100000)`). **Rate limiting**: per-IP sliding-window cap (via `app.services.rate_limiter`) on `/data-export/*` — and `/data-query/*`, `/ai/*` — returns HTTP 429 + `Retry-After` when a source IP exceeds the window (`API_REQUESTS_PER_WINDOW` / `API_REQUEST_WINDOW_SECONDS`).
- **Export Alerting (G7)**: hitting the 100,000-row cap (or an oversized `/data-export/query` limit being clamped to it) and export rate-limit hits emit deduped admin notifications via the configured notification channels (`export_cap_reached` / `export_rate_limited` → email, Slack, Microsoft Teams, signed webhook). Metadata includes only table/limits/row count/user/IP/path — never query filters or values. Alerts are best-effort and never alter the export response. Config: `EXPORT_ALERTS_ENABLED` (default true), `EXPORT_ALERT_COOLDOWN_SECONDS` (default 300).
## Roles & Field-Level Permissions

- **Roles**: Manage roles and their permissions (`/admin/roles`)
- **Field RBAC**: Per-table visible/editable-field policies; check which fields a role may view or edit (`/admin/role-permissions/visible-fields/{table_name}`, `/admin/role-permissions/editable-fields/{table_name}`, `/admin/role-permissions/check/{table_name}`)