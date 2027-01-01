# Webhook Operations

**Version:** 1.0+
**Last Updated:** 2026-12-28

---

## Overview

Outgoing webhooks (the notification webhook channel, Slack webhooks and manual
replays) are signed, retried and logged. The admin page **Admin → Webhook Logs**
(`/admin/webhook-logs`) and the admin API below cover the operations tasks:

- **Dead-letter view** — failed outgoing deliveries that need attention.
- **Per-endpoint retry/backoff policy** — tune attempts, delay and timeout per endpoint.
- **Payload redaction controls** — mask extra field names, cap stored payload size,
  or stop storing payloads altogether.
- **Signing secret rotation** — generate a new shared webhook signing secret.
- **Log retention** — delete old log rows.
- **Inbound webhook management** — show workflow URLs, test with a sample
  payload, and rotate the shared signing secret.

All endpoints are admin-only and tenant-scoped (an admin sees their tenant's rows
plus platform-level rows).

---

## Inbound Webhook Management

Open **Admin → Webhook Logs** (`/admin/webhook-logs`) and select the **Inbound**
tab. The tab lists active workflows in your tenant so you can:

- **Show the webhook URL**: `<origin>/api/webhook/{workflow_id}` (the public
  `/api` prefix is removed by the proxy before it reaches the backend route
  `POST /webhook/{workflow_id}`).
- **Use a per-workflow secret**: in **Inbound**, select a workflow and use **Set workflow secret** / **Rotate workflow secret** / **Clear workflow secret**. A per-workflow secret takes precedence over the shared secret for that workflow only. The list shows whether the workflow uses its own secret, the shared secret or none.
- **See the authentication rule**: send the effective signing secret (workflow secret if set, otherwise the shared secret) in the
  `X-Webhook-Secret` header. Requests fail closed when no secret is configured
  (HTTP 401) or when the header does not match (HTTP 403).
- **Edit a sample JSON payload** and click **Send test request** to start a test
  run through the real inbound trigger path. The request is logged as an
  incoming webhook event with source IP `admin-test`.
- **Rotate the shared signing secret** from the same tab (or the Settings tab).
  The new secret is shown once; update external clients immediately.

### API

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/admin/inbound-webhooks` | List active tenant workflows with their inbound webhook endpoint and whether a signing secret is configured |
| `POST` | `/api/admin/inbound-webhooks/{workflow_id}/test` | Send a sample payload (`{"payload": {...}}`) through the inbound trigger path; admin only and tenant-scoped |
| `POST` | `/api/admin/inbound-webhooks/{workflow_id}/secret` | Set or rotate a per-workflow webhook secret (`{"secret": "..."}`); omit `secret` to generate one. Returns the secret once. The secret is encrypted at rest |
| `DELETE` | `/api/admin/inbound-webhooks/{workflow_id}/secret` | Clear the per-workflow secret so the shared `WEBHOOK_SECRET` applies again |

The test endpoint returns HTTP 400 when the workflow is inactive or no signing
secret is configured, and HTTP 404 when the workflow is missing or belongs to
another tenant.

---

## Dead-Letter View

A delivery is in the dead-letter view when ALL of these are true:

- Direction is `outgoing` (incoming triggers are not deliveries).
- The latest attempt for its `idempotency_key` failed (`success = false`).
- The latest attempt is not waiting for an automatic retry (`will_retry = false`).
- It was not discarded by an operator.

Because the view looks at the latest attempt per idempotency key:

- An earlier failed attempt disappears once a later replay succeeds.
- A retry that fails again replaces the entry with the newer attempt.
- Discarding removes the entry from the view but keeps the audit row.

### API

```http
GET /api/admin/webhook-logs/dead-letter?event_type=notification_webhook&q=slack&page=1&page_size=50
```

Each item is a webhook log row with `dead_letter: true` and `discarded: false`.

- **Retry** a dead-letter entry (or any failed outgoing row):
  ```http
  POST /api/admin/webhook-logs/{log_id}/retry
  ```
  The stored payload, idempotency key and URL are reused. New attempt rows are
  written continuing the attempt chain. Replay is refused (HTTP 400) when payload
  storage is disabled (`store_payloads=false`).
- **Discard** (acknowledge) an entry:
  ```http
  POST /api/admin/webhook-logs/{log_id}/discard
  ```
  Only failed outgoing rows can be discarded (HTTP 400 otherwise).
- The stats endpoint `GET /api/admin/webhook-logs/stats` includes a
  `dead_letter` count of the current unresolved entries.

In the admin UI, open the **Dead-letter** tab to review failed deliveries, then
click **Retry** or **Discard**.

---

## Per-Endpoint Retry and Backoff Policy

Retry defaults are: `max_retries=3`, `base_delay=0.5` seconds, `max_delay=30`
seconds, `timeout=10` seconds. A policy stored for an endpoint overrides these
for that endpoint (used by the webhook notification channel and by manual
replays).

Policies are keyed by the **sanitized endpoint URL** (`safe_endpoint`): query
strings and long opaque path tokens (Slack webhook tokens) are removed or masked,
so the policy list never stores a credential. A URL with a different query string
still matches the same policy.

### Fields

| Field | Type | Range | Meaning |
|-------|------|-------|---------|
| `max_retries` | integer | 1–10 | Total attempts for one delivery |
| `base_delay` | number | 0–60 | First backoff delay in seconds (exponential, with jitter) |
| `max_delay` | number | 0–600 | Cap on any single backoff delay; must be ≥ `base_delay` |
| `timeout` | number | 0.1–120 | HTTP request timeout in seconds |

A per-request `max_retries` override still takes precedence over the endpoint
policy. Retryable failures are HTTP 408, 429, 5xx and network/timeout errors.

### API

```http
GET /api/admin/webhook-logs/retry-policies
```

Returns `{"defaults": {...}, "policies": {"<sanitized endpoint>": {...}}}`.

```http
PUT /api/admin/webhook-logs/retry-policies
Content-Type: application/json

{
  "endpoint": "https://hooks.example.com/services/T1/B2/abcdefghijklmnopqrstuvwxyz",
  "max_retries": 5,
  "base_delay": 1.0,
  "max_delay": 60,
  "timeout": 15
}
```

Omitted fields use the defaults. Invalid values return HTTP 400.

```http
DELETE /api/admin/webhook-logs/retry-policies?endpoint=https://hooks.example.com/...
```

Deletes the policy so the endpoint falls back to the defaults (HTTP 404 when no
policy exists). Policies are loaded at startup; multi-worker deployments reload
them on the next start (use the same admin call on each worker or restart).

In the admin UI, open the **Retry policies** tab to add or remove a policy.

---

## Payload Redaction Controls

Webhook log payloads are redacted before storage. Built-in sensitive field
fragments (matched case-insensitively as substrings) are: `password`, `passwd`,
`secret`, `token`, `api_key`, `apikey`, `authorization`, `signature`,
`credential`, `private_key`. Matching fields are replaced with `<redacted>`.
Headers are never stored.

Three controls can be changed at runtime:

| Setting | Default | Meaning |
|---------|---------|---------|
| `redact_fields` | empty | Extra field-name fragments to mask (comma-separated or list) |
| `payload_chars` | `4000` | Maximum serialized payload size; larger payloads become `{"_truncated": true, "preview": "..."}` (256–50000) |
| `store_payloads` | `true` | When `false`, stored payloads are `null` and manual replay is disabled |

Environment defaults come from `WEBHOOK_LOG_REDACT_FIELDS`,
`WEBHOOK_LOG_PAYLOAD_CHARS` and `WEBHOOK_LOG_STORE_PAYLOADS`; saved admin settings
override them.

```http
GET /api/admin/webhook-logs/redaction
```

Returns `{"defaults": {...}, "effective": {...}}`.

```http
PUT /api/admin/webhook-logs/redaction
Content-Type: application/json

{
  "redact_fields": "ssn, employee_id, iban",
  "payload_chars": 2000,
  "store_payloads": true
}
```

Only the provided fields change. Invalid values return HTTP 400. Changes apply
to new log rows (existing rows are not rewritten).

In the admin UI, open the **Settings** tab to edit these values.

---

## Signing Secret Rotation

The shared webhook signing secret (`webhook_secret`) signs outgoing deliveries
with HMAC-SHA256 (`X-Signature: sha256=<hex>`) and verifies inbound
`POST /webhook/{workflow_id}` calls.

- Rotate it from the **Settings** tab in Admin → Webhook Logs, or:
  ```http
  POST /api/settings/secrets/rotate
  Content-Type: application/json

  {"key": "webhook_secret"}
  ```
  The new secret is returned **once**; update inbound and outbound clients with
  it. It is stored encrypted at rest and used immediately.
- If an external secret backend supplies `webhook_secret` (`SECRET_BACKEND=env`
  or `file`), rotation returns HTTP 409. Rotate it in that secret store instead.
- For rotating the encryption key that protects stored credentials
  (`SECRET_KEY` / `SECRET_KEY_PREVIOUS`), see
  [Secret Management and Rotation](../deployment/production.md#secret-management-and-rotation).
- Check secret source and encryption state with `GET /api/settings/secrets`.

---

## Log Retention

Old rows are pruned automatically after each delivery at most once per hour using
`WEBHOOK_LOG_RETENTION_DAYS` (default 30). Manual cleanup:

```http
DELETE /api/admin/webhook-logs?older_than_days=30
```

---

## Related Documentation

- [Monitoring and Logs](./monitoring.md)
- [Production Setup](../deployment/production.md)
- [Backup Procedures](./backups.md)
