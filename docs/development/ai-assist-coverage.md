# AI Assist Coverage

**Last Updated:** 2026-12-28

---

## Overview

The AI service (`backend/app/services/ai_service.py`, `backend/app/api/ai.py`)
uses a provider chain (`AI_PROVIDER` / `AI_FALLBACK_PROVIDERS`: `llama_cpp`,
`openai`, `anthropic`) and markdown knowledge-base files under
`knowledge-base/`.

This page lists the endpoints and knowledge-base domains that exist today and
the coverage that is still missing.

---

## Active Endpoints

All routes are under `/ai` (public URL `/api/ai/...` through nginx). Routes
`/ai/*` are rate limited per source IP in addition to the per-user AI cost
throttle.

| Endpoint | Purpose |
|----------|---------|
| `POST /ai/generate-step` | Generate one workflow step from a description |
| `POST /ai/generate-workflow` | Generate a full workflow |
| `POST /ai/generate-form` | Generate a form schema |
| `POST /ai/assist-node` | Generate / explain / fix / optimize a step config |
| `POST /ai/assist-query` | Generate / explain / fix SQL queries |
| `POST /ai/assist-form` | Assist with form design |
| `POST /ai/assist-report` | Generate a report definition |
| `POST /ai/assist-cron` | Generate/validate cron expressions |
| `POST /ai/assist-webhook` | Assist with webhook configuration |
| `POST /ai/assist-ci-type` | Generate a CI type field schema |
| `POST /ai/assist-task` | Assist with task configuration |
| `POST /ai/assist-ldap` | Assist with LDAP filters/configuration |
| `POST /ai/assist-marketplace` | Generate marketplace item descriptions |
| `POST /ai/assist-email-template` | Generate email templates |
| `POST /ai/validate-standards` | Validate a definition against platform standards |
| `POST /ai/explain-error` | Diagnose a workflow error |
| `GET /ai/knowledge-base` | List loaded KB domains and valid step types |
| `GET /ai/health` | Provider health (llama.cpp probe; OpenAI/Anthropic config check) |

The matching frontend buttons/panels are wired where the page uses `aiApi`
(workflow designer/step config, query builder, form designer, and the other
assist entry points).

---

## Knowledge-Base Files

`ai_service._load_knowledge_base()` loads every `*.md` file from these
directories under `knowledge-base/`:

| Directory | Files | Loaded today |
|-----------|-------|--------------|
| `steering/` | `master.md` | ✅ |
| `nodes/` | `api_call_kb.md`, `sql_kb.md`, `email_kb.md`, `condition_kb.md`, `custom_code_kb.md`, `webhook_kb.md`, `report_kb.md`, `delay_kb.md` | ✅ |
| `queries/` | `query_builder_kb.md` | ✅ |
| `forms/` | `form_schema_kb.md` | ✅ |
| `debugging/` | `error_analysis_kb.md` | ✅ |
| `admin/` | `admin_tools_kb.md` | ✅ |
| `cmdb/` | `ci_type_schema_kb.md` | ❌ not in loader |
| `tasks/` | `assignment_kb.md` | ❌ not in loader |
| `scheduler/` | `cron_kb.md` | ❌ not in loader |
| `ldap/` | `filter_kb.md` | ❌ not in loader |
| `reporting/` | `report_def_kb.md` | ❌ not in loader |
| `marketplace/` | `description_kb.md` | ❌ not in loader |
| `email/` | `template_kb.md` | ❌ not in loader |
| `webhooks/` | `config_kb.md` | ❌ not in loader |

**Gap:** the newer KB directories (`cmdb`, `tasks`, `scheduler`, `ldap`,
`reporting`, `marketplace`, `email`, `webhooks`) exist on disk, but
`_load_knowledge_base()` only scans `steering`, `nodes`, `queries`, `forms`,
`debugging` and `admin`. Add those directory names to the loader (and pass the
matching domain keys to `_get_relevant_kb`) so the new assist endpoints can use
them.

---

## Remaining Gaps

These capabilities from the original audit are still missing (no endpoint):

- **CMDB:** relationship suggestions, bulk CSV/CI import field mapping
  (`assist-ci-type` exists; schema generation is covered).
- **Tasks:** assignee suggestions, priority/escalation recommendations
  (`assist-task` exists; the specialised helpers do not).
- **Scheduler:** schedule conflict detection (`assist-cron` exists).
- **LDAP:** attribute mapping (`assist-ldap` exists).
- **Reporting:** view-column selection (`assist-report` exists).
- **Marketplace:** category suggestions (`assist-marketplace` exists).
- **Webhooks:** URL/payload validation (`assist-webhook` exists).
- **Email templates:** `assist-email-template` exists; no dedicated variable
  suggestion helper.

---

## Next Steps

1. Add the newer KB directories to `_load_knowledge_base()` and verify the
   assist endpoints include the right domain keys.
2. Implement remaining specialised assist endpoints above as needed.
3. Keep the endpoint table in sync when adding routes; the docs consistency
   test checks that every endpoint referenced here exists.
