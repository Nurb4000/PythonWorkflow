# Problem Management Workflow

**Package file:** `backend/app/data/demo-workflows/problem-management.xml`  
**Workflow:** Problem Management  
**Steps:** 12 · **Forms:** 6 · **Groups:** 4

---

## Purpose

Problem Management finds and removes the **root cause** of incidents. It prevents repeat incidents, records workarounds for the service desk, and creates a known error record.

This workflow uses the **Problem Management Team** as the owner of the process and routes investigation work to specialist teams when needed. It also demonstrates a manual handoff to Change Management when the permanent fix needs an approved change.

---

## Step map

```text
[1] Report Problem (form)
        │
        ▼
[2] Problem Triage (human task — Problem Management Team)
        │
        ▼
[3] Route Investigation (condition)
   ├─ Network Team ─────▶ [4] Network Root Cause Investigation ─────┐
   ├─ Server Team ──────▶ [5] Server Root Cause Investigation ──────┤
   ├─ Application Team ─▶ [6] Application Root Cause Investigation ─┤
   └─ default ──────────▶ [7] Problem Management Investigation ─────┤
                                                                    ▼
[8] Change Required? (condition)
   ├─ Yes ──▶ [9] Coordinate Change Request (Problem Management Team)
   │                              │
   └─ No / default ───────────────┴──────────────▶ [10] Verify Problem Resolution
                                                         ├─ Not Resolved ──▶ back to [2]
                                                         └─ default ───────▶ [11]
                                                                                   ▼
[11] Document Known Error (Problem Management Team)
        │
        ▼
[12] Notify Problem Closed (email to reporter)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Problem Report Form | Starts the run |
| 2 | human_task | Problem Management Team | Problem Triage Form | Sets priority and owner team |
| 3 | condition | — | — | Routes to an investigation task |
| 4 | human_task | Network Team | Root Cause Analysis Form | Network RCA |
| 5 | human_task | Server Team | Root Cause Analysis Form | Server RCA |
| 6 | human_task | Application Team | Root Cause Analysis Form | Application RCA |
| 7 | human_task | Problem Management Team | Root Cause Analysis Form | Fallback RCA |
| 8 | condition | — | — | Branches when a change is needed |
| 9 | human_task | Problem Management Team | Problem Change Handoff Form | Records change reference |
| 10 | human_task | Problem Management Team | Problem Verification Form | Verifies fix or loops |
| 11 | human_task | Problem Management Team | Known Error Record Form | Documents known error |
| 12 | email | `$input.reporter_email` | — | Closure notification |

---

## Forms and fields

### Problem Report Form (`form-entry`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `problem_title` | string | Yes | Short problem title |
| `reporter_name` | string | Yes | Reporter |
| `reporter_email` | email | Yes | Closure notification recipient |
| `affected_service` | select | Yes | Align with service catalog |
| `affected_ci` | string | No | CI or system reference |
| `impact` | select | Yes | Business impact |
| `urgency` | select | Yes | Urgency |
| `problem_statement` | textarea | Yes | Why root-cause work is needed |
| `symptoms` | textarea | No | Repeated symptoms |
| `related_incidents` | string | No | Incident references |
| `workaround_available` | select | Yes | `Yes` / `No` |
| `workaround_details` | textarea | No | Existing workaround |

### Problem Triage Form (`form-triage`)

Context is prefilled from the report.

| Field | Type | Required | Notes |
|---|---|---|---|
| `problem_priority` | select | Yes | `1-Critical` … `4-Low` |
| `owner_team` | select | Yes | Controls step 3 routing |
| `problem_manager_notes` | textarea | No | Triage notes |

### Root Cause Analysis Form (`form-investigation`)

Shared by all four investigation tasks.

| Field | Type | Required | Notes |
|---|---|---|---|
| `investigation_notes` | textarea | Yes | What was investigated |
| `root_cause_category` | select | Yes | Hardware/Software/Configuration/Process/Security/Capacity/Third-Party/Unknown |
| `root_cause_summary` | textarea | Yes | Root cause statement |
| `workaround` | textarea | Yes | Enter “None identified” if none |
| `permanent_fix` | textarea | Yes | Permanent fix statement |
| `fix_requires_change` | select | Yes | `Yes` enters change handoff |
| `proposed_change_summary` | textarea | No | Change scope |
| `preventive_actions` | textarea | No | Preventive actions |

### Problem Change Handoff Form (`form-change-handoff`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `change_submitted` | select | Yes | `Yes — Change Request Raised` or `Not Required` |
| `change_reference` | string | No | Change ID/reference |
| `change_owner` | string | No | Change owner |
| `target_completion_date` | date | No | Planned completion |
| `handoff_notes` | textarea | No | Handoff notes |

### Problem Verification Form (`form-verification`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `verified_by` | string | Yes | Person or role verifying |
| `verification_method` | select | Yes | Monitoring / User Confirmation / Test Plan / Other |
| `verification_result` | select | Yes | `Resolved — Close Problem` or `Not Resolved — Reopen Investigation` |
| `verification_notes` | textarea | No | Evidence and notes |

### Known Error Record Form (`form-known-error`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `known_error_title` | string | Yes | Title for the known error |
| `known_error_summary` | textarea | Yes | Summary for the service desk |
| `workaround` | textarea | No | Known error workaround |
| `kb_reference` | string | No | Knowledge Base article or link |
| `publish_to_kb` | select | Yes | `Yes` / `No` — manual KB publish decision |

---

## Routing logic

### Step 3 — Route Investigation

Routes `owner_team` to Network Team, Server Team, or Application Team. The default is **Problem Management Team** investigation. The default is safe for `Problem Management Team` and unknown values.

### Step 8 — Change Required?

```json
{
  "routes": [
    {"expression": "data['fix_requires_change'] == 'Yes'", "target_step_id": "step-9"}
  ],
  "default_target_step_id": "step-10"
}
```

When `fix_requires_change` is `Yes`, the run goes to the change handoff task. Otherwise it goes directly to verification.

### Step 9 — Change handoff

The task asks the Problem Management Team to raise or confirm the change request in the Change Management workflow and record the change reference. The package does **not** hard-code the Change Management workflow ID. To automate this in your own environment, import both packages and configure a `sub_workflow` step with the actual Change Management workflow ID and version.

### Step 10 — Verification loop

```json
{
  "routes": [
    {"expression": "data['verification_result'] == 'Not Resolved — Reopen Investigation'", "target_step_id": "step-2"}
  ],
  "default_target_step_id": "step-11"
}
```

If verification fails, the problem returns to **Problem Triage**, not directly to investigation. Triage can change priority, owner team, or scope. The loop exits when verification succeeds.

### Step 12 — Closure email

The email uses `$input.reporter_email`, `$input.problem_title`, `$input.root_cause_summary`, `$input.permanent_fix`, `$input.workaround`, `$input.known_error_title`, and `$input.kb_reference`. These fields come from earlier form submissions and are merged into the run input.

---

## How to learn from this workflow

1. Submit a problem with `owner_team = Network Team` and `fix_requires_change = No`. Follow the run to verification, known error, and the closure email.
2. Repeat with `fix_requires_change = Yes`. Confirm the Change Handoff task appears before verification.
3. Select **Not Resolved — Reopen Investigation** at verification. Confirm the run returns to Problem Triage.
4. Open the known error record and inspect the field prefill from the investigation form.

### Customization exercises

- **Add automatic change creation:** after import, replace or extend step 9 with a `sub_workflow` step that starts the Change Management workflow and returns its run/workflow reference. Keep the manual task as a fallback.
- **Add CMDB update:** add a `cmdb_update` step after verification to mark the affected CI as problem-resolved.
- **Add a workaround email:** notify the service desk or affected users when the known error record is published.
- **Add problem age escalation:** use a scheduled workflow or task OLA to escalate open investigations.
- **Add major problem review:** route `1-Critical` problems to a Problem Review board approval.

---

## Operations notes

- **Group membership:** add problem managers and service desk leads to **Problem Management Team**; the demo data seeder creates this group with sample OLA targets.
- **Change handoff:** agree a clear procedure with Change Management. The form records the change reference, but does not approve or implement the change.
- **Knowledge Base:** publishing is manual. Create the KB article in the Knowledge Base module and record the reference.
- **Root cause quality:** review `root_cause_category` and “Unknown” root causes regularly. Unknown root causes should trigger a re-investigation or management review.
- **Verification:** verify with monitoring or user confirmation, and record evidence in `verification_notes`.
- **Email:** closure notifications require working SMTP.
