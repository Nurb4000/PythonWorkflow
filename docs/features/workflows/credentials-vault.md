# Credentials Vault

**Version:** 1.0+  
**Last Updated:** 2026-12-31

---

## Overview

The credentials vault stores named outbound credentials for `api_call` steps.
A step references a credential by name (`credential_name`). The secret is not
stored in the workflow definition, so it does not flow into workflow exports,
marketplace items or version snapshots.

- Credentials are **tenant-scoped**: a run can use only credentials in its own tenant.
- Secrets are **encrypted at rest** with `SECRET_KEY` (Fernet), never returned by the
  API after creation, and replaced by the rotate action.
- Supported auth types: `bearer` (`Authorization: Bearer <secret>`), `basic`
  (`Authorization: Basic base64(username:secret)`), `api_key` (custom header,
  default `X-API-Key`), and `oauth2` (OAuth2 client-credentials grant with
  automatic bearer token refresh).
- OAuth2 credentials store `token_url`, `client_id`, optional `scope` and the
  encrypted `secret` as the client secret. At run time the step gets a bearer
  token from the token endpoint. The token is cached encrypted until 60 seconds
  before `expires_in`; a `401` response forces one token refresh and retries the
  request once. Rotating the secret, changing OAuth2 settings or changing the
  auth type clears the cached token. The token endpoint URL goes through the
  same private-address block as outbound API calls.

## UI

Admins and developers manage credentials at `/credentials` (Develop > Credentials):
list metadata, create, edit, rotate the secret, and delete. The secret value is
never shown in the list or edit form.

## API

All endpoints require an admin or developer account and operate on the caller's
active tenant. Responses include metadata and `has_secret`, never the secret.

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/credentials` | List credentials in the tenant |
| `POST` | `/credentials` | Create a credential (`name`, `auth_type`, `secret`, optional `username`, `header_name`, `description`; `token_url`, `client_id`, `scope` for `oauth2`) |
| `GET` | `/credentials/{credential_id}` | Get one credential (metadata only) |
| `PUT` | `/credentials/{credential_id}` | Update metadata or replace the secret |
| `POST` | `/credentials/{credential_id}/rotate` | Rotate the secret (`{"secret": "..."}`) |
| `DELETE` | `/credentials/{credential_id}` | Delete the credential |

Names must be unique per tenant (1-100 letters, digits, dot, dash or underscore).
Duplicate names return 409; invalid input returns 400; missing or other-tenant
credentials return 404.

## Workflow Use

In the step editor, set **Credential name** on an `api_call` step:

```json
{
  "method": "POST",
  "url": "https://api.example.com/tickets",
  "credential_name": "billing-api",
  "headers": {"Content-Type": "application/json"},
  "body": {"title": "New ticket"}
}
```

At run time `APICallExecutor` resolves the named credential in the run tenant and
adds the auth header only to that request. A credential header overrides an inline
header with the same name. A missing credential, a cross-tenant name, or a call
without a workflow run context fails the step. A compensating call can also use
`credential_name`.

## Storage

Table `credentials` (migration `f7a8b9c0d1e2`, OAuth2 columns in
`c7d8e9f0a1b2`): `tenant_id`, `name`, `description`, `auth_type`, `username`,
`header_name`, `token_url`, `client_id`, `scope`, `secret_encrypted`,
`access_token_encrypted`, `access_token_expires_at`, `created_by`, timestamps
and `last_rotated_at`. Rotating the `SECRET_KEY` re-encrypts these rows with the
same `POST /settings/secrets/rotate-encryption` action as other stored secrets.
