# Known Issues

Open problems that are known and not fixed yet. Each entry says how to reproduce
the problem, what causes it and how to fix it. Remove an entry when the fix is
merged.

---

## Data Explorer table list is empty for admin and fails for users with role names

- **Reproduce:** Open `/admin/data` as an admin with `users.roles = []` (default bootstrap state): `GET /data-query/tables` returns `{"tables": [], "total": 0, "allowed_count": 0}`, so the table picker has no options. Give a user any role name in `users.roles` (for example `["analyst"]`) with a matching `role_permissions` row: `GET /data-query/tables` returns HTTP 500 `Failed to load tables: 'str' object has no attribute 'id'`.
- **Cause:** `backend/app/services/query_security_service.py::get_allowed_tables` builds `role_ids = [r.id for r in (user.roles or [])]`, but `User.roles` is a JSON list of role-name strings, not role objects. Also, `admin`/`developer` have no bypass there (unlike `validate_query_access`), so an admin with `roles=[]` sees no tables.
- **Fix:** Resolve role names in `users.roles` to `custom_roles.id` rows and return all tables for the built-in `admin`/`developer` roles; add tests for both cases.

