# Known Issues

Open problems that are known and not fixed yet. Each entry says how to reproduce
the problem, what causes it and how to fix it. Remove an entry when the fix is
merged.

---

## Demo data seed returns HTTP 500

- **Reproduce:** As an admin, call `POST /admin/seed-demo-data` on a database at
  the current migration head.
- **Result:** HTTP 500. The log shows
  `NotNullViolationError: null value in column "tenant_id" of relation "categories" violates not-null constraint`
  for the row `IT Operations` (`it_operations`).
- **Cause:** The demo seed code inserts categories (and possibly other content
  rows) without `tenant_id`, which became `NOT NULL` in the multi-tenancy
  phase 3 migration `z6a7b8c9d0e1`.
- **Fix:** In the seed service, stamp the current tenant id on every seeded
  content model that has `tenant_id` (categories, services, knowledge base
  articles, marketplace items and the rest), and add a test that calls
  `POST /admin/seed-demo-data` on an empty migrated database.
