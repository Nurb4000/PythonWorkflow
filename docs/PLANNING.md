# Planning & Status — COMPLETE ✅

**Last Updated:** 2026-11-28

**Status:** All items complete — ready for team review

---

## Completed Items

### High Priority ✅ (3/3)
1. **Frontend Role Assignment UI** — `UserRoleManager.tsx` with role checkboxes, backend API updated
2. **Where-Used Scanning (C5)** — `where_used_service.py` scans forms/CI types for field references
3. **Field Library Adoption** — `field_library_migration.py` scans for inline fields ready for promotion

### Medium Priority ✅ (3/3)
4. **CMDB Relationship UI Polish** — `CMDBRelationshipGraph.tsx` with React Flow visualization
5. **Report Builder** — `ReportBuilder.tsx` visual drag-and-drop tool with schedule support
6. **Audit Trail Enhancement** — `audit_service.py` with detailed change history, API at `/audit/`

### Low Priority ✅ (3/3)
7. **AI Standards Enforcement (A5)** — `ai_standards_enforcer.py` validates naming, sanitizes output
8. **Graphical Data-Maintenance Console (E5)** — `DataMaintenanceConsole.tsx` for direct data editing
9. **Type Webhooks Admin** — Backend API endpoints for per-CI-type webhook configuration

---

## Security Enhancements ✅ Complete
- Multi-role support with `roles` JSON array field
- Admin role management UI with CRUD API
- Table/field-level security (Phases 1-5)

## AI Assist Features ✅ Complete
- All 8 AI assist features implemented (reporting, cron, webhooks, CI types, tasks, LDAP, marketplace, email templates)

## Documentation ✅ Complete
- 21 comprehensive guides covering all features
- Architecture overview, developer/contributor guides
- Administration procedures, API references

---

## Multi-Tenancy (Feature-Plan §3.1) — Foundation Complete ✅
Shared-schema, column-level tenant isolation. A `Tenant` is the isolation boundary;
every tenant-owned row carries a `tenant_id` and queries are scoped to the current
user's tenant.

- **Model** — `app/models/tenancy.py` `Tenant`; `User.tenant_id` + `Group.tenant_id`
  (groups are tenant-local so group→workflow grants cannot cross tenants).
- **Scoping** — `app/services/tenant_scoping.py`: `resolve_tenant_id`,
  `apply_tenant_scope`, `scope_current_tenant`, `ensure_default_tenant`. Resolution
  point is `User.tenant_id`; tenant filter is outermost, RBAC applied within tenant.
- **Migration** — `o5p6q7r8s9t0` seeds the default tenant (`slug='default'`);
  `p6q7r8s9t0u1` adds `tenant_id` (NOT NULL + FK to `tenants`) to all 9 core content tables
  and backfills existing rows to the default tenant; `z6a7b8c9d0e1` adds the same
  column/index/FK and backfill to the remaining content tables (CMDB, KB/services,
  marketplace, reports/scheduled reports, SQL views, field library, custom fields,
  schedules, date targets, email processing log). Verified end-to-end against live
  PostgreSQL (upgrade → seed-without-tenant → backfill → downgrade).
- **Tests** — `tests/test_findings_multi_tenancy_foundation.py` (7): schema, columns,
  resolution, scoping isolation, idempotent default-tenant seeding;
  `tests/test_n1_content_tenant_isolation.py` (8): two-tenant route isolation for every
  remaining content domain.

**Completed** — tenant provisioning API (`backend/app/api/tenancy.py`, commit `d86ae23`: create/list/update tenants + membership management) and endpoint-level scoping wiring (`X-Tenant-Id` middleware in `backend/app/middleware/active_tenant.py`, `scope_current_tenant` on workflows/runs/tasks/forms/notifications, and the frontend tenant switcher). Regression coverage: `backend/tests/test_findings_tenancy_multi_tenant_switching.py`.

---

## Next Steps

### Immediate
- Team review of all documentation and features
- Production deployment preparation
- User acceptance testing

### Recently completed
- **M9 — Workflow-level join / fan-in aggregation** (`join` executor + designer node)
- **M8 — Automatic LLM provider fallback** (`AI_FALLBACK_PROVIDERS` + `X-AI-Provider` attribution)
- **M7 — Mobile-responsive admin UI** (media-scoped CSS + phone-viewport E2E check)

### Planned Work Items (converted from Future Enhancements)
- **F1 — Advanced reporting (charts, dashboards)** — *Complete*. `ReportBuilder` now runs saved reports in place and renders dependency-free SVG bar/line/donut charts with label/value selection and row aggregation; no new dependencies or schema changes. Dashboard-card embedding and scheduled delivery remain out of scope.
- **F2 — Performance optimization** — *Complete*. `run_email_in_executor` keeps SMTP admin notices off the event loop; KB admin/export group loading is one query; non-admin workflow listing filters permitted IDs in SQL; CMDB lookup pushes `ci_data` equality filters into SQL; tenant/status/date indexes ship in migration `x4y5z6a7b8c9`; and the workflow engine batches commits to one per step boundary (completion, run context and route commit together; failures, human waits, pauses and timeouts still commit immediately).
- **F3 — Additional AI models (GPT-4, Claude)** — *Complete*. Settings now offers GPT-4 model presets and an `anthropic` provider using the existing httpx dependency; Claude has full M8 parity (settings/key masking, fallback chain, `X-AI-Provider` attribution, and config-only health).

---

*F1, F2 and F3 complete. Ready for team review.*
