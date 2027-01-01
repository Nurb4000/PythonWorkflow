# List Pagination Contract

Every JSON list endpoint uses the same query parameters and response envelope.

## Query parameters

| Parameter | Type | Default | Rules |
|-----------|------|---------|-------|
| `page` | integer | `1` | `>= 1`; 1-indexed |
| `page_size` | integer | `50` | `1` to `200` |

Invalid values return HTTP `422` (FastAPI query validation). Filters and search
parameters combine with pagination. `total` is always the full filtered count,
not the size of the current page.

## Response envelope

```json
{
  "items": [],
  "total": 0,
  "page": 1,
  "page_size": 50,
  "pages": 0
}
```

- `items`: rows for the requested page.
- `total`: total number of matching rows for the current filters.
- `page`: echoed page number.
- `page_size`: echoed page size.
- `pages`: `ceil(total / page_size)`; `0` when `total` is `0`.

The shared helpers live in `backend/app/core/pagination.py`
(`DEFAULT_PAGE_SIZE`, `MAX_PAGE_SIZE`, `page_envelope`, `paginate_sequence`).
Ordering is deterministic for endpoints that paginate in SQL and for endpoints
that slice an ordered in-memory sequence.

## Examples

```
GET /api/v1/workflows?page=2&page_size=25
GET /api/v1/tasks?status=open&page=1&page_size=50
GET /api/v1/audit/?entity_type=workflow&page=1&page_size=100
GET /api/v1/kb-articles?page=1&page_size=20
```

## Frontend helper

`frontend/src/utils/listItems.ts` extracts `items` from the envelope for every
list screen (`listItems(response.data)`). This removed the old mix of plain
arrays and inconsistent keys (`entries`, `runs`, `tasks`, `notifications`,
`tokens`, `sessions`, `logs`, `comments`, `attachments`).

## Deliberate non-list responses

These endpoints do not return a flat collection and keep their own response
shapes:

- Single-object and aggregate/stats routes (`/admin/stats`, `/cmdb/stats`,
  `/services/sla-stats`, `/runs/{id}/inspector`, `/workflows/{id}/versions/compare`).
- Download/export routes (CSV, JSON package, file download).
- Lookup/autocomplete picker routes (`/forms/{id}/lookup-options`,
  `/lookup/users`, `/lookup/ci-items`) that return a small bounded `results`
  list.
- Grouped search (`/search/`) and metadata objects that contain nested arrays
  (for example `/marketplace/categories`, `/notifications/channels`,
  `/knowledge-base`, `/cmdb/items/{id}/graph`).

Nested record collections such as task comments/attachments, workflow versions,
run steps, form submissions, KB comments/revisions, and CMDB relationships and
history use the same envelope as top-level lists.
