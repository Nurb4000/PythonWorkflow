# Visual Query Builder

**Version:** 1.0+  
**Last Updated:** 2026-12-28

---

## Overview

**Admin → Data Explorer** (`/admin/data`, admin and developer roles) has two tabs:

- **Visual** — build a query by picking a table, filter rows, choose `AND`/`OR`,
  sort and set a limit/offset. No SQL is written by hand.
- **SQL** — run a read-only SQL statement (validated; no INSERT/UPDATE/DELETE/DDL).

Results are paginated and can be exported to CSV. An optional AI prompt can
suggest a visual query. Queries are not stored on the server (no saved-query
table or endpoints).

---

## Building a Visual Query

1. **Select a table** from the dropdown. The list comes from
   `GET /api/data-query/tables` and is filtered by the caller's table-level
   permissions (view access).
2. **Add filters.** Each filter row can be:
   - **Native** — a column on the table (`field`, `operator`, `value`).
   - **Custom** — a `custom_data` key (`is_custom: true`).
   - **Relationship** — a chained lookup (`relationship_chain` of
     `{target_table, fk_column}` entries).
3. **Combine filters** with `AND` (default) or `OR`.
4. **Sort** by a column (`sort_by`, `sort_order` = `asc`/`desc`).
5. **Limit / page** with `limit` (default 100, clamped to 10,000) and `offset`.

Visible fields are filtered per role after the query runs, so hidden fields
never appear in the response.

### Operators

`=`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `starts_with`, `ends_with`,
`is_null`, `in` (comma-separated values).

---

## Query Builder API

### List Tables

```http
GET /api/data-query/tables
```

Returns queryable tables with native columns, relationship columns and custom
fields. Tables the caller cannot view are omitted.

### Execute Visual Query

```http
POST /api/data-query/build
Content-Type: application/json

{
  "table": "configuration_items",
  "filters": [
    {"field": "status", "operator": "=", "value": "active", "is_custom": false, "relationship_chain": []}
  ],
  "logic": "AND",
  "sort_by": "name",
  "sort_order": "asc",
  "limit": 100,
  "offset": 0
}
```

**Response:**
```json
{
  "items": [
    {"id": 1, "name": "web-prod-01", "status": "active"}
  ],
  "total": 42,
  "limit": 100,
  "offset": 0
}
```

### Execute Raw SQL

```http
POST /api/data-query/sql
Content-Type: application/json

{"sql": "SELECT name, status FROM configuration_items ORDER BY name LIMIT 20"}
```

Read-only statements only. The server applies a 30-second query timeout
(`statement_timeout` where supported) and caps the result at 10,000 rows.

### Custom Data Updates

```http
PUT  /api/data-query/records/{table_name}/{record_id}/custom-data
POST /api/data-query/bulk-update/custom-data
```

Update one or many records' `custom_data` (`field_key`, `value`), subject to
table access and field-level edit permissions.

---

## Export Results

- **Current query** — `POST /api/data-export/query` with the same visual query
  fields (`table`, `filters`, `logic`, `sort_by`, `sort_order`, `limit`),
  returning CSV.
- **Whole table** — `GET /api/data-export/table/{table_name}` returning CSV
  (default limit 10,000, hard cap 100,000).

Limits and alerts: reaching the 100,000-row cap (or an oversized limit clamped
to it) emits a deduped `export_cap_reached` admin notification; export
rate-limit hits emit `export_rate_limited`. Only table name, limits, row count,
user/IP and path are included — never query filters or values. See the README
Export Column Policy for the secret-column denylist and field-level RBAC.

---

## Security Considerations

### Read-Only Access

The SQL tab accepts read-only statements only:
- No INSERT, UPDATE, DELETE, MERGE operations
- No DDL (CREATE, ALTER, DROP) or stored procedure calls

### Table and Field Restrictions

- Table access is checked per role/table (`query_security_service`).
- Returned rows are filtered to the caller's visible fields.
- Exports also strip the secret-column denylist (`password_hash`, tokens,
  secrets, `custom_data`, …).

### Query Limits and Rate Limiting

- Visual query limit: default 100, clamped to 10,000.
- Raw SQL: 30-second timeout and 10,000-row cap.
- `/data-query/*` and `/data-export/*` calls are rate limited per source IP
  (HTTP 429 with `Retry-After`).

---

## Troubleshooting

### Query Returns No Results

- Check filter values and column names (exact match).
- Confirm the table has data and the filter mode matches the field (native vs
  custom).
- Custom-field filters match on `custom_data` keys, not native columns.

### Query Takes Too Long

- Add more specific filters or lower the limit.
- Raw SQL is cancelled after 30 seconds; check for missing indexes.

### Permission Denied

- The role has no view access to the table, or fields were filtered by field
  permissions. Adjust table/field permissions as an admin.

---

## Related Documentation

- [SQL Views](./sql-views.md)
- [Reporting](../reporting/overview.md)
