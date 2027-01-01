# ITSM Workflow Package

**Version:** 1.0  
**Last Updated:** 2027-01-01

---

## Overview

The **ITSM Workflow Package** is a reference implementation of four connected IT Service Management processes for Instant Workflow:

| Process | Package file | Steps | Forms | Groups | Primary outcome |
|---|---|---:|---:|---:|---|
| Incident Management | `incident-management.xml` | 10 | 4 | 5 | Restore service and notify the affected user |
| Problem Management | `problem-management.xml` | 12 | 6 | 4 | Remove the root cause and record a known error |
| Change Management | `change-management.xml` | 10 | 6 | 4 | Assess, approve, implement, and review a change |
| Service Request Fulfilment | `service-request-fulfilment.xml` | 12 | 5 | 5 | Deliver a standard service request |

The packages live in `backend/app/data/demo-workflows/` and are registered in `DEMO_METADATA` in `backend/app/main.py`.

The package is split into four workflows on purpose:

- Each process has its own owner, approval rules, and reporting.
- Each workflow stays small enough to read, test, and change safely.
- Teams can install only the processes they need.
- Cross-process handoffs are explicit and documented instead of hiding workflow IDs inside a single large workflow.

Each workflow is also a **learning reference**. The reference pages explain the routing expressions, form prefill, data passing, loops, approval gates, and date targets so you can copy a pattern into your own workflow.

> **What you get:** ready-to-import XML packages, forms, groups, clear task descriptions, and sample SLA/OLA seed data.  
> **What you must configure:** real staff and group memberships, production SLA/OLA targets, SMTP, workflow publication/permissions, and any local approval rules.

---

## Package map

```text
┌─────────────────────┐      root cause needs a fix      ┌─────────────────────┐
│  Problem Management │ ───────────────────────────────▶ │  Change Management  │
│  known error record │      (Change Handoff task)       │  approval + CAB     │
└──────────┬──────────┘                                  └──────────┬──────────┘
           │ recurring incidents / workarounds                      │ release / fix
           ▼                                                        ▼
┌─────────────────────┐                                  ┌─────────────────────┐
│ Incident Management │ ◀──── "Deferred to Change" ───── │  Shared services,   │
│  triage + QC loop   │                                  │  CMDB, KB, SMTP     │
└─────────────────────┘                                  └─────────────────────┘

┌──────────────────────────────┐
│ Service Request Fulfilment   │  review → optional approval → fulfil → confirm
└──────────────────────────────┘
```

The four workflows are installed separately. The only cross-process links are documented handoffs:

- **Problem → Change:** the Problem workflow includes a **Coordinate Change Request** task. The problem manager raises the change in Change Management and records the change reference. It does not hard-code a workflow ID.
- **Incident → Change:** use the **Deferred to Change** resolution code when the permanent fix needs Change Management. Create the change request in the Change Management workflow and reference the incident in the change description.
- **Incident → Problem:** when the same incident repeats, create a Problem Management request and list the related incident IDs.

---

## Reference pages

- [Incident Management](itsm/incident-management.md) — triage routing, QC loop, resolution notification.
- [Problem Management](itsm/problem-management.md) — investigation routing, change handoff, verification loop, known error.
- [Change Management](itsm/change-management.md) — change-type routing, approval gates, date target, PIR.
- [Service Request Fulfilment](itsm/service-request-fulfilment.md) — conditional approval, fulfilment routing, delivery confirmation loop.

---

## Install the package

### Option A — Marketplace

1. Start the application. Marketplace demo seeding adds the four ITSM items from `DEMO_METADATA` when they are missing.
2. Open **Marketplace**.
3. Search for `itsm`, `itil`, or `reference`.
4. Install each process you need.

If an older copy of Incident Management or Change Management is already in the marketplace, update or reinstall it from the package XML so you get the latest forms and routing.

### Option B — Import from the UI

1. Open **Workflows → Import**.
2. Upload one file from `backend/app/data/demo-workflows/`:

   ```text
   incident-management.xml
   problem-management.xml
   change-management.xml
   service-request-fulfilment.xml
   ```

3. Review the import preview, then import.
4. Repeat for each process.

### Option C — Lint before import

Run the offline package linter from the backend directory or backend container:

```bash
python -m app.cli lint app/data/demo-workflows/incident-management.xml
python -m app.cli lint app/data/demo-workflows/problem-management.xml
python -m app.cli lint app/data/demo-workflows/change-management.xml
python -m app.cli lint app/data/demo-workflows/service-request-fulfilment.xml
```

The linter checks package parsing, step/form/group references, route targets, and form schema shape. It does not need a database.

### What import creates

For each package, import creates or links:

- One workflow in the **test** environment, not published.
- The entry form and task forms named in the XML.
- The internal groups named in the XML. Existing groups with the same name are reused.
- Form field types are validated by the platform; the package uses only supported types such as `string`, `email`, `textarea`, `select`, `date`, `date-time`, and `info`.
- The package forms are marked published in the XML, and import now copies that publish flag. If an existing form with the same name is reused and is still unpublished, publish it in the Form Designer before running the workflow.

After import:

1. Open each workflow in the designer and review it.
2. Test a full run in the test environment.
3. Publish the workflow in **Production** (or set group permissions for a non-production portal).
4. Confirm portal visibility, icon, and order if you use the portal.

> Imported workflows start in **test** and **unpublished** by design. Publish only after you configure groups, SLAs, and SMTP.

---

## Shared setup

### 1. Groups and memberships

The workflows assign tasks by group. Add real users to each group and confirm on-call coverage.

| Group | Used by | Responsibility |
|---|---|---|
| IT Triage Team | Incident, Service Request | Incident triage, service request review, fallback fulfilment, delivery confirmation |
| Network Team | Incident, Problem, Service Request | Network investigation/fulfilment |
| Server Team | Incident, Problem, Service Request | Server investigation/fulfilment |
| Application Team | Incident, Problem, Service Request | Application investigation/fulfilment |
| QC Verification Team | Incident | Optional post-resolution QC with the affected user |
| Managers | Change, Service Request | Manager approval gates |
| Team Supervisors | Change | Team supervisor approval and post-implementation review |
| Change Advisory Board | Change | CAB risk assessment and final approval |
| Change Implementation Team | Change | Execute approved changes |
| Problem Management Team | Problem | Problem triage, investigation, change handoff, verification, known error |

The platform's demo data seeder creates these ten groups with sample OLA targets. If you do not use the seeder, create them manually.

### 2. Service catalog, SLA, and OLA targets

The demo data seeder (`POST /admin/seed-demo-data` in the admin UI/API) creates starter IT Operations categories, services, and group OLA targets, including the **Problem Management Team** group.

Before production use:

- Review the IT Operations services and set real SLA response/resolution targets.
- Review each group's OLA pickup and closure hours for each priority level.
- Confirm that priority values used in forms (`1-Critical` … `4-Low`) map to the priority levels used by your SLA/OLA calculations.
- Check that the IT Service Desk service covers incident and service request reporting, and that Change Management has a service/category for change reporting.
- The package records CMDB CI references in forms. It does **not** create CMDB items automatically; extend the workflow with CMDB steps if you need automatic lookup or update.

### 3. Email (SMTP)

Every workflow ends with an email step. Configure SMTP in the platform before you rely on notifications.

- Check **Admin → Settings → Email/SMTP** (or the SMTP environment variables in `.env`).
- Send a test email.
- Run one test workflow per process and confirm the reporter/requester receives the message.
- Without working SMTP, the email step cannot deliver; test notifications first.

### 4. Calendar date target (Change Management)

The Change Management workflow has a **calculation** step named **Set Implementation Date Target**. It uses `target_end_date` from the change request form and creates a date target with key `change_target_completion` for the **Implement Change** task.

- Confirm the date target appears in the task/run view after you submit a test change.
- Review the target with the implementation team; it is a calendar deadline, not an OLA.
- Keep `target_end_date` in `date-time` format (the entry form uses the `date-time` field type).

### 5. Knowledge Base (Problem Management)

The **Known Error Record** task captures a known error summary, workaround, Knowledge Base reference, and a publish decision. Creating or publishing the Knowledge Base article is a manual handoff in this package. Use the Knowledge Base module to create the article and paste its reference back into the form or the task record.

---

## Production readiness checklist

- [ ] All groups exist and have real members and backups.
- [ ] OLA pickup/closure targets are set for each group and priority.
- [ ] SLA targets are set on the IT Operations services.
- [ ] SMTP is configured and a test email arrives.
- [ ] Each workflow was run end to end in the test environment, including rejection and loop paths.
- [ ] Entry forms are reviewed for local names, department lists, service lists, and approval wording.
- [ ] Change Management `Standard` changes are limited to genuinely pre-approved change models. Remove the Standard route if your organization does not have one.
- [ ] Change Management date target `change_target_completion` is visible and correct.
- [ ] Portal visibility/order/icons match your service catalog.
- [ ] Workflows are published in Production (or group permissions are set for a test portal).
- [ ] Run retention, audit, and notification ownership are agreed with IT operations.
- [ ] Cross-process handoffs (Problem → Change, Incident → Change, Incident → Problem) are included in team procedures.

---

## Learning path

Each reference page uses the same structure: purpose, step map, form fields, routing logic, data flow, how to test, and customization exercises.

Suggested order:

1. **Incident Management** — learn entry forms, triage, condition routing, human tasks, optional QC loop, and email notification.
2. **Service Request Fulfilment** — learn conditional approval, shared forms, a second routing fan-out, and a confirmation loop.
3. **Problem Management** — learn root-cause capture, a change-request handoff, verification loop, and known error documentation.
4. **Change Management** — learn multi-stage approvals, a change-type shortcut, a calculation date target, implementation, and PIR.

### Patterns demonstrated

| Pattern | Where to look |
|---|---|
| Entry form → task prefill by matching field names | All four workflows |
| Multi-way condition routing with a default path | Incident step 3, Problem step 3, Service Request step 5 |
| Binary condition routing | Incident step 8, Problem step 8, Change step 2, Service Request step 3 |
| Approval gate with reject route | Change steps 3–5, Service Request step 4 |
| Reopen / rework loop | Incident step 9 → step 2, Problem step 10 → step 2, Service Request step 10 → step 2 |
| Shared task form for several teams | Incident resolution form, Problem investigation form, Service Request fulfilment form |
| Email placeholder interpolation | Final email steps: `$input.<field>` |
| Calendar date target calculation | Change step 6 |
| Manual cross-process handoff | Problem step 9 (Change Handoff) |
| Safe route expressions | `data['field'] == 'value'` expressions in condition routes |

### Test scenarios to run

| Workflow | Test | Expected result |
|---|---|---|
| Incident | Category = Network Team, QC = No | Network resolution task → resolution email |
| Incident | QC = Yes, customer confirms Yes | QC task → resolution email |
| Incident | QC = Yes, customer selects “No — Requires Further Action” | Returns to Triage Assessment |
| Problem | `fix_requires_change` = Yes | Change Handoff task → verification → known error → closure email |
| Problem | Verification = Not Resolved | Returns to Problem Triage |
| Change | Change type = Standard | Skips approvals → date target → implementation → PIR → complete email |
| Change | Normal change rejected by CAB | Rejected email with CAB rationale; no implementation |
| Service Request | Approval required = Yes, approved | Approval → fulfilment → confirmation → fulfilled email |
| Service Request | Approval required = Yes, rejected | Rejected email; no fulfilment |
| Service Request | Delivered = No | Returns to Service Desk Review |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Task is assigned to nobody | Group exists but has no members, or imported group names differ from your production groups. |
| Email not received | SMTP configuration, sender address, spam filter, and the reporter/requester email value in the test run. |
| Condition takes the default path unexpectedly | Inspect the last task submission; the condition reads the merged run data (`data['field']`), and the selected select option must match the route value exactly, including case and punctuation. |
| Change date target missing | Confirm `target_end_date` is submitted in valid `date-time` format and the calculation step is enabled. |
| Task form is blank | Field names in the task form must match earlier form field names for automatic prefill. |
| Import succeeds but portal users cannot see the workflow | The workflow is in test/unpublished state. Publish it in Production or set group permissions and portal visibility. |
| Old workflow behavior after marketplace update | Reinstall/import the latest XML package; existing installed workflows are not overwritten automatically. |

---

## Related documentation

- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Submission Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
- [Original incident/change design notes](../incident-change-plan.md)
- [Git Export/Import CLI](workflows/git-export-cli.md)
