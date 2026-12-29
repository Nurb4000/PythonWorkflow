# Project History

This page lists the completed development phases of Instant Workflow. Recent
changes are in the [CHANGELOG](../../CHANGELOG.md).

## Development Phases (Completed)

- ✅ **Phase 0**: Foundations (test baseline, alembic, e2e harness, regression net)
- ✅ **Phase 1**: Engine correctness (condition contract, strict errors, Model B, unified execution, state machine, timeout/retries/hooks)
- ✅ **Phase 2**: Real executors (Email, DB Query, Form, Custom Code/Webhook, Webhooks router, Scheduler)
- ✅ **Phase 3**: Human-in-the-loop (Designer nodes, task lifecycle, Portal entry forms + tasks)
- ✅ **Phase 4**: Designer & UI (Remove dead field, full node palette, Run monitor enhancements)
- ✅ **Phase 5**: Feature gaps (Calculation, AI condition, Report/Form, Step templates, Programmable delay)
- ✅ **Phase 6**: Hardening (SSRF protection, pagination, docs, dead-code sweep)
- ✅ **AI Assist**: Hybrid KB steering, backend AI endpoints, per-node/query/form/error AI assist (all 6 phases)
- ✅ **Phase 10**: Internal Marketplace — publish/discover/install workflows and node templates; My Nodes library; security audit preview; demo migration
- ✅ **Multi-Tenancy**: Shared-schema tenant isolation, per-request tenant switching via `X-Tenant-Id`, multiple tenants per user (`user_tenants`), admin tenant provisioning + membership API, active-tenant query scoping

See `docs/` for reference documentation (`docker-deployment.md`, `scheduling.md`, `entry-forms-and-tasks.md`) and the active plan (`incident-change-plan.md`). Completed feature plans are removed once shipped; notable history lives in `CHANGELOG.md`.