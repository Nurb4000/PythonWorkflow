# Change Management Workflow

**Package file:** `backend/app/data/demo-workflows/change-management.xml`  
**Workflow:** Change Management  
**Steps:** 10 · **Forms:** 6 · **Groups:** 4

---

## Purpose

Change Management controls modifications to services and infrastructure. The workflow captures a Request for Change (RFC), routes Standard changes through a pre-approved path, sends Normal and Emergency changes through Manager, Team Supervisor, and Change Advisory Board (CAB) approval gates, sets a calendar implementation deadline, records implementation results, and completes a post-implementation review (PIR).

It is the most advanced learning reference in the package: it shows three approval gates, a change-type shortcut, rejected paths, a calculation date target, and post-implementation review.

---

## Step map

```text
[1] Submit Change Request (form)
        │
        ▼
[2] Change Type Routing (condition)
   ├─ Standard ─────────────────────────────────────────────▶ [6]
   └─ Normal / Emergency / default ──▶ [3] Manager Approval (Managers)
                                           ├─ approved ──▶ [4] Team Supervisor Approval
                                           │                    ├─ approved ──▶ [5] CAB Review
                                           │                    │                   ├─ approved ──▶ [6]
                                           │                    │                   └─ rejected ──▶ [10]
                                           │                    └─ rejected ───────────────────────▶ [10]
                                           └─ rejected ────────────────────────────────────────────────▶ [10]
                                                                                                       │
[6] Set Implementation Date Target (calculation)                                                       │
        │                                                                                              │
        ▼                                                                                              │
[7] Implement Change (human task — Change Implementation Team)                                         │
        │                                                                                              │
        ▼                                                                                              │
[8] Post-Implementation Review (human task — Team Supervisors)                                         │
        │                                                                                              │
        ▼                                                                                              │
[9] Notify Change Complete (email)                    [10] Notify Change Rejected (email) ◀────────────┘
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Change Request Form (RFC) | Starts the run |
| 2 | condition | — | — | Standard changes skip approvals |
| 3 | approval | Managers | Manager Approval Form | Manager decision |
| 4 | approval | Team Supervisors | Team Supervisor Approval Form | Supervisor decision |
| 5 | approval | Change Advisory Board | CAB Review Form | CAB decision |
| 6 | calculation | — | — | Date target from `target_end_date` |
| 7 | human_task | Change Implementation Team | Change Implementation Form | Executes change |
| 8 | human_task | Team Supervisors | Post-Implementation Review Form | Confirms stability |
| 9 | email | `$input.requester_email` | — | Completion notification |
| 10 | email | `$input.requester_email` | — | Rejection notification |

---

## Forms and fields

### Change Request Form (RFC) (`form-entry`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `change_title` | string | Yes | Used in notifications |
| `requester_name` | string | Yes | Prefills approvals |
| `requester_email` | email | Yes | Notification recipient |
| `change_type` | select | Yes | `Standard`, `Normal`, `Emergency` |
| `service_affected` | select | Yes | Align with service catalog |
| `ci_affected` | string | No | Affected configuration items |
| `change_description` | textarea | Yes | What and why |
| `implementation_plan` | textarea | Yes | How the change will be done |
| `rollback_plan` | textarea | Yes | Backout plan |
| `risk_level` | select | Yes | Low / Medium / High |
| `risk_justification` | textarea | No | Why the risk is acceptable |
| `target_start_date` | date-time | Yes | Planned start |
| `target_end_date` | date-time | Yes | Creates `change_target_completion` target |
| `outage_window` | select | Yes | Expected outage length |
| `outage_scope` | select | No | Outage scale |
| `test_plan` | textarea | No | Verification steps |
| `backout_criteria` | textarea | No | When to roll back |

> **Date-time fields:** use the platform's supported `date-time` type, not `datetime`. The entry form validates and submits ISO date-time values; the calculation step reads `target_end_date` directly.

### Manager Approval Form (`form-manager`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` / `rejected` |
| `decision_reason` | textarea | Yes | Shown in rejection email |

The form prefills the change title, requester, type, service, risk, outage window, description, implementation plan, and rollback plan.

### Team Supervisor Approval Form (`form-supervisor`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` / `rejected` |
| `decision_reason` | textarea | Yes | Shown in rejection email |

The form also shows the target dates and the manager's earlier `manager_comments`.

### CAB Review Form (`form-cab`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `cab_risk_assessment` | select | Yes | Accept / Elevated Risk with Conditions / Elevated Risk Rejected |
| `schedule_conflict` | select | Yes | No Conflicts / Conflict — Reschedule Required |
| `cab_conditions` | textarea | No | Conditions for implementation |
| `approval_decision` | select | Yes | `approved` / `rejected` |
| `decision_reason` | textarea | Yes | Shown in rejection email |

The form prefills the request, target dates, outage details, plans, and earlier approval rationale.

### Change Implementation Form (`form-implementation`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `actual_start_date` | date-time | Yes | Actual start |
| `actual_end_date` | date-time | Yes | Actual end |
| `change_outcome` | select | Yes | Successful / Successful with Minor Issues / Failed — Rolled Back / Deferred |
| `outage_experienced` | string | No | Actual outage duration |
| `impl_notes` | textarea | No | Implementation notes |

Context fields (`change_title`, `change_type`, `implementation_plan`, `rollback_plan`, `target_start_date`, `target_end_date`, `cab_conditions`) are prefilled.

### Post-Implementation Review Form (`form-pir`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `stable_confirmation` | select | Yes | Yes — Stable / No — Issues Detected |
| `lessons_learned` | textarea | No | Lessons learned |
| `follow_up_required` | select | Yes | `Yes` / `No` |
| `follow_up_notes` | textarea | No | Follow-up actions |

`change_title` and `change_outcome` are prefilled.

---

## Routing logic

### Step 2 — Change Type Routing

```json
{
  "routes": [
    {"expression": "data['change_type'] == 'Standard'", "target_step_id": "step-6"}
  ],
  "default_target_step_id": "step-3"
}
```

- **Standard** jumps straight to the implementation date target. Standard changes are pre-approved by a change model, so this package skips the approval gates.
- **Normal** and **Emergency** follow the full manager → supervisor → CAB path. The default is the full approval path, so an unknown or missing type cannot skip governance.

> **Production warning:** use Standard only for changes that are genuinely pre-approved. If you do not have a formal standard change model, remove the Standard option or restrict who can submit Standard changes. Many organizations also give Emergency changes a shorter path; customize the condition only after agreeing the risk policy.

### Steps 3, 4, 5 — Approval gates

Each approval step has the same route pattern:

```json
{
  "routes": [
    {"expression": "data['approval_decision'] == 'approved'", "target_step_id": "step-4"},
    {"expression": "data['approval_decision'] == 'rejected'", "target_step_id": "step-10"}
  ],
  "default_target_step_id": "step-10"
}
```

The default goes to rejection. A missing or unexpected decision never approves a change. The last rejection rationale is stored in `decision_reason` and used by the rejection email.

### Step 6 — Set Implementation Date Target

```json
{
  "expression": "data['target_end_date']",
  "date_target_key": "change_target_completion",
  "next_step_ids": ["step-7"]
}
```

The calculation executor evaluates `data['target_end_date']` and creates a date target with key `change_target_completion` for the run. The **Implement Change** task is tracked against this date target instead of a group OLA.

- Confirm the target appears on the run/task after you submit a test RFC.
- The value must be a valid date-time string from the entry form.

### Steps 9 and 10 — Notification emails

- Completion email: uses `requester_email`, `change_title`, `change_outcome`, `stable_confirmation`, `lessons_learned`, `follow_up_required`, `follow_up_notes`.
- Rejection email: uses `requester_email`, `change_title`, `approval_decision`, `decision_reason`.

---

## How to learn from this workflow

1. Submit a **Standard** change. Confirm the approval steps are skipped and the date target step runs.
2. Submit a **Normal** change and approve at every gate. Follow the run through implementation and PIR. Check the completion email.
3. Submit a **Normal** change and reject at the manager gate. Inspect the rejection email and confirm no implementation task is created.
4. Reject at the CAB gate. Confirm the rejection email uses the CAB rationale.
5. Open the **Implement Change** task and confirm the date target is visible.

### Customization exercises

- **Emergency fast path:** add a route for `Emergency` to a single emergency CAB approval, then converge at step 6.
- **CAB scheduling check:** add an approval or task for change scheduling conflicts, or integrate a calendar check.
- **Conditional supervisor approval:** skip step 4 for low-risk changes when `risk_level == 'Low'`.
- **Add a change calendar:** create a scheduled report or dashboard from change target dates and outage windows.
- **Link to Problem Management:** add a `problem_reference` field and a sub-workflow after import if you want automatic change creation from Problem Management.

---

## Operations notes

- **Approval groups:** populate Managers, Team Supervisors, and Change Advisory Board with real members and delegates. Approval tasks do not progress without a member of the assigned group.
- **Standard change governance:** maintain a published standard change catalogue outside or alongside the workflow. Do not let requesters self-select Standard for unapproved work.
- **Date targets:** `target_end_date` is a calendar target; confirm the date target widget is visible to the implementation team. Check timezone handling in your deployment.
- **Emergency changes:** the package routes Emergency through the full approval path. Decide whether that matches your emergency change policy and customize if needed.
- **PIR ownership:** Team Supervisors own the PIR. Route follow-up actions to Problem Management or another team when `follow_up_required == 'Yes'`.
- **Email:** configure SMTP and test both approved/completed and rejected messages before publishing.

---

## Migration note

An earlier version of this package used the invalid form field type `datetime` for date fields. The current package uses `date-time`. If you imported the older XML, reimport or update the forms so the date fields render and submit correctly, and re-test the calculation step.
