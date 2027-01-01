# API Versioning and Deprecation Policy

**Current stable version:** `v1`  
**Base path:** `/api/v1`  
**Legacy unversioned base path:** `/api` (deprecated)  
**Legacy sunset date:** Sat, 31 Dec 2028 23:59:59 GMT

---

## Versioned API

All REST endpoints are available under `/api/v1`. The frontend uses `/api/v1`
for every request, and the OpenAPI document at `/openapi.json` lists only the
versioned routes.

Examples:

```
POST /api/v1/auth/login
GET  /api/v1/workflows
POST /api/v1/workflows/{workflow_id}/run
POST /api/v1/webhook/{workflow_id}
POST /api/v1/trigger/{workflow_id}
GET  /api/v1/version
```

`GET /api/v1/version` returns the current API version and the legacy sunset
date. Responses from versioned routes include the `X-API-Version: v1` header.

The bundled nginx proxy and the Vite dev proxy keep the `/api/v1` prefix when
they forward requests to the backend. The old `/api/...` public paths are
rewritten to the unversioned backend aliases.

## Legacy unversioned API (deprecated)

The previous public paths without a version (for example `/api/workflows` and
direct backend paths such as `/workflows`) still work, but they are deprecated.
Legacy responses include these headers:

| Header | Value | Meaning |
|--------|-------|---------|
| `Deprecation` | `true` | The route is deprecated |
| `Sunset` | `Sat, 31 Dec 2028 23:59:59 GMT` | Planned removal time of the legacy aliases |
| `Link` | `</api/v1/workflows>; rel="successor-version"` | Versioned path to use instead |

The `Link` header keeps the request path and query string, adding `/api/v1` in
front. Non-API operational endpoints (`/`, `/health`, `/liveness`, `/readiness`,
`/metrics`, `/docs`, `/redoc`, `/openapi.json`) stay unversioned and are not
marked deprecated.

## Deprecation policy

1. **Additive changes** do not need a new version: new optional fields, new
   endpoints, new query parameters with defaults, and new response fields are
   safe inside `v1`.
2. **Breaking changes** need a new major version path (`/api/v2`). Examples are
   removing or renaming fields, changing field types or meanings, changing
   required request data, changing default behavior, or changing error status
   codes for the same condition.
3. **Breaking changes require at least 12 months of overlap.** While both
   versions are supported, each deprecated version returns `Deprecation: true`,
   a `Sunset` HTTP date at least 12 months in the future, and a `Link` header
   with `rel="successor-version"` that points to the replacement route.
4. **Announce before removal.** The changelog and release notes list the
   deprecated route, the replacement, and the sunset date. The OpenAPI schema
   lists the current version only.
5. **Removal after sunset.** A deprecated route is removed only after its
   `Sunset` date has passed. Removing it requires a changelog entry and a
   version note in this document.
6. **Security fixes do not wait for a version bump.** A security fix may change
   behavior in `v1` when needed to close a vulnerability; the changelog
   describes the change.

### Current legacy plan

The unversioned aliases were deprecated when `/api/v1` became the stable API
on 2027-01-01. They will stay available until **2028-12-31** and can be removed
after that date. New clients must call `/api/v1`.

## Adding a future version

To introduce `/api/v2`:

- Mount the routers under the new prefix in `backend/app/main.py` beside the
  existing version in `_include_api_routers` (keep `v1` mounted).
- Update the nginx and Vite proxy rules if the path layout changes.
- Add the new prefix and its sunset/overlap dates to this document and to the
  `app/core/api_versioning.py` constants.
- Add route, header, and documentation regression tests in
  `backend/tests/test_api_versioning.py`.

## Related Documentation

- [API Reference](./api-reference.md)
- [Adding Features](./adding-features.md)
