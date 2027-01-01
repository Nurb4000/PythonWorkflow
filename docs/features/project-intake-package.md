# Project Intake and Management Package

**Package file:** `backend/app/data/demo-workflows/project-intake-management.xml`  
**Workflow:** Project Intake and Management  
**Steps:** 17 · **Forms:** 7 · **Groups:** 6  
**Category:** Business Operations

---

## Purpose

The Project Intake and Management package is a production-ready, non-ITSM reference workflow. It takes a project request from intake through governance, planning, delivery, business acceptance, and closure.

It is useful out of the box for PMOs, operations teams, product teams, and any company that needs a repeatable project request process. It also shows platform features that the ITSM packages do not cover together in one workflow:

- numeric fields (`estimated_budget`, `approved_budget`, `percent_complete`, `actual_cost`, `budget_spent`);
- tiered approval paths: small projects skip approval; standard projects use sponsor approval; strategic projects add finance review and portfolio board approval;
- multiple rejection paths that end in one decline notification;
- multiple date targets: project completion from `target_end_date`, plus UAT and go-live milestone dates;
- a bounded rework cycle with separate “Rework Delivery” and “Final Acceptance” steps;
- project closure with lessons learned and a final notification to the requester.

The workflow imports unpublished in `test` environment, like the ITSM packages. The package forms are marked published so the workflow can run after you publish the workflow.

---

## Step map

```text
[1] Submit Project Request (form)
        │
        ▼
[2] PMO Intake Review (human task — Project Management Office)
        │
        ▼
[3] Intake Decision (condition)
   ├─ Decline ─────────────────────────────────────────────▶ [17] Notify Project Declined (email)
   └─ default ──▶ [4] Route by Governance Tier (condition)
                     ├─ Tier 1 — Small ───────────────────▶ [9] Project Planning
                     └─ default ──▶ [5] Sponsor Approval (approval — Executive Sponsors)
                                       ├─ rejected ──────▶ [17] Notify Project Declined
                                       └─ approved ──────▶ [6] Funding Review Required? (condition)
                                                             ├─ Tier 3 — Strategic ──▶ [7] Finance Review
                                                             │                              │ approved
                                                             │                              ▼
                                                             │                         [8] Portfolio Board Approval
                                                             │                              │ approved
                                                             └─ default ────────────────────┤
                                                                                            ▼
                                                                                   [9] Project Planning (human task — PMO)
                                                                                            │
                                                                                            ▼
                                                                               [10] Set Project Date Targets (calculation)
                                                                                            │
                                                                                            ▼
                                                                               [11] Project Delivery Execution (human task — Delivery Team)
                                                                                            │
                                                                                            ▼
                                                                               [12] Business Acceptance (human task — Business Acceptance Team)
                                                                                    ├─ Rework Required ──▶ [13] Rework Delivery
                                                                                    │                              │
                                                                                    │                              ▼
                                                                                    │                         [14] Final Acceptance
                                                                                    │                              │
                                                                                    └─ Accepted / default ─────────┤
                                                                                                                   ▼
                                                                                                      [15] Project Closure and Lessons Learned (PMO)
                                                                                                                   │
                                                                                                                   ▼
                                                                                                      [16] Notify Project Closure (email)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Project Request Form | Captures the request and business case |
| 2 | human_task | Project Management Office | PMO Intake Review Form | Accepts or declines, sets tier |
| 3 | condition | — | — | Sends declined requests to the decline email |
| 4 | condition | — | — | Skips approval for Tier 1 — Small |
| 5 | approval | Executive Sponsors | Governance Approval Form | Approves or rejects the business case |
| 6 | condition | — | — | Requires finance review only for Tier 3 — Strategic |
| 7 | approval | Finance Review Team | Governance Approval Form | Approves or rejects funding |
| 8 | approval | Portfolio Board | Governance Approval Form | Final approval for strategic projects |
| 9 | human_task | Project Management Office | Project Plan Form | Creates the delivery plan |
| 10 | calculation | — | — | Creates `project_target_completion` from `target_end_date` and milestone targets `project_milestone_uat` and `project_milestone_go_live` |
| 11 | human_task | Delivery Team | Project Delivery Update Form | Executes the plan and reports progress |
| 12 | human_task | Business Acceptance Team | Business Acceptance Form | Accepts the work or starts one rework cycle |
| 13 | human_task | Delivery Team | Project Delivery Update Form | Completes requested rework |
| 14 | human_task | Business Acceptance Team | Business Acceptance Form | Records final acceptance after rework |
| 15 | human_task | Project Management Office | Project Closure Form | Closes the project and records lessons learned |
| 16 | email | `$input.requester_email` | — | Sends the closure report |
| 17 | email | `$input.requester_email` | — | Sends the decline decision |

---

## Forms and fields

All forms use a two-column layout. Context fields reuse the same names as earlier forms, so the platform prefills them automatically. Context fields are not required on later forms.

### Project Request Form (`form-intake`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `project_title` | string | Yes | Used in email subjects and task titles |
| `requester_name` | string | Yes | Prefills later forms |
| `requester_email` | email | Yes | All outcome notifications go here |
| `department` | select | Yes | Localize options if needed |
| `sponsor_name` | string | Yes | Business sponsor |
| `sponsor_email` | email | No | Sponsor contact |
| `project_type` | select | Yes | Product / Customer, Technology Enablement, Internal Process, Compliance, Facilities / Operations |
| `business_priority` | select | Yes | `1-Critical` … `4-Low` |
| `estimated_budget` | number | Yes | Numeric budget estimate |
| `target_start_date` | date-time | Yes | Target start |
| `target_end_date` | date-time | Yes | Creates the project date target |
| `business_problem` | textarea | Yes | Main business case |
| `expected_benefits` | textarea | No | Expected value |
| `success_measures` | textarea | No | How the business will measure success |

### PMO Intake Review Form (`form-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `intake_decision` | select | Yes | `Proceed` or `Decline`; controls step 3 |
| `project_tier` | select | Yes | `Tier 1 — Small`, `Tier 2 — Standard`, or `Tier 3 — Strategic`; controls governance routing |
| `review_notes` | textarea | No | PMO assessment |

### Governance Approval Form (`form-approval`)

One shared form for sponsor, finance, and portfolio board approvals.

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` or `rejected` |
| `approval_notes` | textarea | No | Decision rationale; included in the decline email |

### Project Plan Form (`form-plan`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `project_manager` | string | Yes | Delivery owner |
| `approved_budget` | number | Yes | Approved budget |
| `planned_start_date` | date-time | Yes | Planned start |
| `planned_end_date` | date-time | Yes | Planned end |
| `risk_level` | select | Yes | `Low`, `Medium`, or `High` |
| `plan_summary` | textarea | Yes | Delivery approach |
| `milestones` | textarea | Yes | Key deliverables and dates |
| `milestone_uat_date` | date-time | Yes | UAT date; creates the `project_milestone_uat` date target |
| `milestone_go_live_date` | date-time | Yes | Go-live date; creates the `project_milestone_go_live` date target |
| `resourcing_plan` | textarea | No | Team and resources |
| `dependencies` | textarea | No | External dependencies |
| `plan_notes` | textarea | No | Additional planning notes |

### Project Delivery Update Form (`form-execution`)

One shared form for initial delivery and rework delivery.

| Field | Type | Required | Notes |
|---|---|---|---|
| `delivery_status` | select | Yes | `On Track`, `At Risk`, or `Blocked` |
| `percent_complete` | number | Yes | Whole number from 0 to 100 |
| `work_completed` | textarea | Yes | Work done in this cycle |
| `blockers` | textarea | No | Risks and blockers |
| `next_steps` | textarea | No | Remaining work |
| `budget_spent` | number | No | Spend to date |

### Business Acceptance Form (`form-acceptance`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `acceptance_decision` | select | Yes | `Accepted` or `Rework Required`; step 12 routes rework to step 13 |
| `acceptance_notes` | textarea | Yes | Acceptance feedback or rework instructions |

### Project Closure Form (`form-closure`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `closure_summary` | textarea | Yes | Final summary; included in the closure email |
| `final_outcome` | select | Yes | Completed / Closed outcomes, including cancelled |
| `actual_end_date` | date-time | Yes | Actual completion date |
| `actual_cost` | number | Yes | Final cost |
| `benefits_realized` | textarea | No | Value delivered |
| `lessons_learned` | textarea | Yes | Lessons for future projects |
| `follow_up_actions` | textarea | No | Post-project actions |

---

## Routing logic

### Step 3 — Intake Decision

```json
{
  "routes": [
    {"expression": "data['intake_decision'] == 'Decline'", "target_step_id": "step-17"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 4 — Route by Governance Tier

```json
{
  "routes": [
    {"expression": "data['project_tier'] == 'Tier 1 — Small'", "target_step_id": "step-9"}
  ],
  "default_target_step_id": "step-5"
}
```

### Step 6 — Funding Review Required?

```json
{
  "routes": [
    {"expression": "data['project_tier'] == 'Tier 3 — Strategic'", "target_step_id": "step-7"}
  ],
  "default_target_step_id": "step-9"
}
```

### Step 10 — Project Date Targets

```json
{
  "expression": "data['target_end_date']",
  "date_target_key": "project_target_completion",
  "date_targets": [
    {"key": "project_milestone_uat", "expression": "data['milestone_uat_date']"},
    {"key": "project_milestone_go_live", "expression": "data['milestone_go_live_date']"}
  ]
}
```

Step 10 creates all three targets in order. The output `date_targets_created` lists
each created target as `{target_key, id}`. A missing or invalid milestone date is
logged and skipped.

### Approval steps

Each approval step uses the same route pattern:

- `data['approval_decision'] == 'approved'` continues the process.
- `data['approval_decision'] == 'rejected'` goes to step 17, the decline email.
- The default route also goes to step 17, so an unexpected value fails closed.

### Step 12 — Business Acceptance

```json
{
  "routes": [
    {"expression": "data['acceptance_decision'] == 'Rework Required'", "target_step_id": "step-13"},
    {"expression": "data['acceptance_decision'] == 'Accepted'", "target_step_id": "step-15"}
  ],
  "default_target_step_id": "step-15"
}
```

The package models one bounded rework cycle with separate steps 13 and 14. Graph runs execute each step at most once per run, so a node cannot loop back to itself or an already completed node. A second rework cycle or an unlimited loop needs a different design or new engine support.

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the six project groups, or replace the groups in the XML with your own group names.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the project groups with default OLA targets.
5. Submit a project request from the portal and work through the tasks.

The package uses `environment="test"` and `isPublished="false"` on the workflow, like the ITSM packages. Forms are marked `isPublished="true"` and import with that flag.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Tier 1 — Small, PMO proceeds | Skips all approvals → planning → three date targets → delivery → acceptance → closure → closure email |
| Tier 2 — Standard, sponsor approves | Sponsor approval → planning → delivery → acceptance → closure |
| Tier 3 — Strategic, all approvals approve | Sponsor → finance → portfolio board → planning → delivery → acceptance → closure |
| PMO declines request | No planning; decline email is sent |
| Sponsor, finance, or portfolio board rejects | No planning; decline email is sent with approval notes |
| Business acceptance selects Rework Required | Rework Delivery task → Final Acceptance task → closure |
| Delivery update marks At Risk or Blocked | Task still completes; blockers are saved for later tasks and closure |

---

## Feature gaps this package highlights

The package works with current features, but it exposed gaps worth addressing:

| Gap | Effect in this package | Possible improvement |
|---|---|---|
| No project or portfolio entity | Project data lives in workflow run data and form submissions; there is no project record, portfolio view, or rollup across projects. | Add a projects entity or a reporting view that groups project runs. |
| Currency has no project budget rollup | Forms now support `currency` fields with a currency code. The package still has no currency conversion or budget-vs-actual report across projects. | Add project budget reports and currency conversion. |
| Conditional rules are simple only | Forms now support single-condition `visible_if` and `required_if` rules. Grouped AND/OR conditions and rule templates are still missing. | Add a grouped condition builder and reusable rule sets. |
| Sequential approvals only | Sponsor, finance, and portfolio board are separate sequential steps; there is no multi-approver quorum or single task that needs N approvals. | Add approval policies or parallel approval tasks with fan-in. |
| Dynamic assignment needs designer support | Human-task and approval steps now support ordered `assignment_rules` with `when` expressions. Rules use internal IDs, and there is no designer UI or lookup-based routing yet. | Add designer controls and lookup-based routing. |
| Email templates and reusable recipient groups | Email steps now support multiple `to` recipients plus `cc` and `bcc`; reusable templates and named recipient groups are still not available. | Add a shared email template library and recipient groups. |
| No milestone entity or calendar UI | Milestone dates now create multiple date targets (`project_milestone_uat`, `project_milestone_go_live`), but there is no milestone entity, calendar view, or due-soon notification. | Add milestone records, a calendar view, and scheduled notifications. |
| No reusable loop step in graph mode | The rework path needs separate Rework Delivery and Final Acceptance steps because graph nodes run at most once per run. | Add bounded loop or counter support for repeated review cycles. |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to the project groups, or confirm the imported group names match your production groups. |
| Tier 1 still asks for approval | Confirm the PMO selected exactly `Tier 1 — Small` in the tier field. |
| Tier 3 skips finance or portfolio board | Confirm the PMO selected exactly `Tier 3 — Strategic`; conditions compare exact option text. |
| Project date target is missing | Confirm `target_end_date` and the milestone dates are valid `date-time` values and step 10 is enabled. |
| Notification not received | Check SMTP settings, the `requester_email` value, and spam filters. |
| Import succeeds but forms are unpublished | Publish the forms or re-import with the current package; package forms include `isPublished="true"`. |

---

## Related documentation

- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
- [Git Export/Import CLI](workflows/git-export-cli.md)
