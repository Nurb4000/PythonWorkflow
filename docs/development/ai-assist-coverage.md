# AI Assist Coverage

**Last Updated:** 2027-01-01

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
| `POST /ai/assist-cron` | Generate cron expressions |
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

The matching frontend buttons/panels are wired where the page uses `aiApi`:
workflow designer/step config, workflow generation (`generate-workflow`),
webhook step config (`assist-webhook`), task assignment (`assist-task`), email
step and scheduled-report email templates (`assist-email-template`), query
builder, form designer, data explorer, run error diagnosis, report builder
(`assist-report`), schedule manager (`assist-cron`), CI type manager
(`assist-ci-type`), marketplace metadata edit (`assist-marketplace`), and LDAP
user filter (`assist-ldap`). All AI assists are optional; every page keeps its
normal create/edit/save flow without AI.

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
| `cmdb/` | `ci_type_schema_kb.md` | ✅ |
| `tasks/` | `assignment_kb.md` | ✅ |
| `scheduler/` | `cron_kb.md` | ✅ |
| `ldap/` | `filter_kb.md` | ✅ |
| `reporting/` | `report_def_kb.md` | ✅ |
| `marketplace/` | `description_kb.md` | ✅ |
| `email/` | `template_kb.md` | ✅ |
| `webhooks/` | `config_kb.md` | ✅ |

`_load_knowledge_base()` scans all of those directories and strips the `_kb`
file suffix, so callers use stable keys such as `nodes.sql`, `scheduler.cron`,
`cmdb.ci_type_schema`, and `reporting.report_def` with `_get_relevant_kb`.
The loader is covered by `test_ai_assist_live_fixes.py`.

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

1. Implement remaining specialised assist endpoints above as needed.
2. Keep the endpoint table in sync when adding routes; the docs consistency
   test checks that every endpoint referenced here exists.

## Provider Notes

- llama.cpp uses the OpenAI-compatible `v1/chat/completions` route with a system message, JSON mode
  (`response_format`), and `chat_template_kwargs.enable_thinking=false`. This
  avoids long reasoning preambles on reasoning-capable local models. If an
  older server returns 400/422 for those optional fields, the service retries
  once with the minimal chat body.
- `_parse_response()` decodes strict JSON first, then a fenced block, then the
  first JSON object/array in the text. This tolerates reasoning preambles and
  repeated example objects.
- Generated `database_query` steps map the common `query_type` alias to the
  required `type` field before validation.
