# Incident Management Workflow

**Package file:** `backend/app/data/demo-workflows/incident-management.xml`  
**Workflow:** Incident Management  
**Steps:** 10 · **Forms:** 4 · **Groups:** 5

---

## Purpose

The Incident Management workflow restores normal service as quickly as possible. It captures the incident, lets the IT Triage Team set the assessed priority and owning team, routes the work to a specialist team, optionally verifies the fix with the user, and notifies the affected user.

It is also the easiest starting point for learning the platform: it uses forms, prefill, condition routing, human tasks, an optional rework loop, and an email step.

---

## Step map

```text
[1] Report Incident (form)
        │
        ▼
[2] Triage Assessment (human task — IT Triage Team)
        │
        ▼
[3] Route by Category (condition)
   ├─ Network Team ─────▶ [4] Network Team Resolution ──────┐
   ├─ Server Team ──────▶ [5] Server Team Resolution ───────┤
   ├─ Application Team ─▶ [6] Application Team Resolution ──┤
   └─ default ──────────▶ [7] Triage Team Resolution ───────┤
                                                            ▼
[8] QC Required? (condition)
   ├─ Yes ──▶ [9] QC Verification (QC Verification Team)
   │             ├─ No — Requires Further Action ──▶ back to [2]
   │             └─ default ────────────────────────▶ [10]
   └─ default ──────────────────────────────────────▶ [10]
                                                            ▼
[10] Notify Resolution (email to affected user)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Incident Report Form | Starts run with incident details |
| 2 | human_task | IT Triage Team | Incident Triage Form | Sets priority, team, QC flag |
| 3 | condition | — | — | Routes to a team resolution task |
| 4 | human_task | Network Team | Incident Resolution Form | Network fix |
| 5 | human_task | Server Team | Incident Resolution Form | Server fix |
| 6 | human_task | Application Team | Incident Resolution Form | Application fix |
| 7 | human_task | IT Triage Team | Incident Resolution Form | Direct fix / fallback |
| 8 | condition | — | — | Skips QC unless triage asked for it |
| 9 | human_task | QC Verification Team | QC Verification Form | Confirms with user or loops to triage |
| 10 | email | `$input.affected_email` | — | Resolution notification |

---

## Forms and fields

### Incident Report Form (`form-entry`)

Entry form shown to the reporter.

| Field | Type | Required | Notes |
|---|---|---|---|
| `incident_title` | string | Yes | Used in email subject |
| `affected_user` | string | Yes | Prefills later forms |
| `affected_email` | email | Yes | Resolution email recipient |
| `department` | select | Yes | Localize options if needed |
| `service_affected` | select | Yes | Align options with your service catalog |
| `device_or_system` | string | No | Device or system name |
| `ci_ref` | string | No | CMDB CI reference |
| `urgency` | select | Yes | `1-Critical` … `4-Low` |
| `impact` | select | Yes | Business impact |
| `category` | select | Yes | Reported category |
| `issue_description` | textarea | Yes | Main description |
| `steps_to_reproduce` | textarea | No | Diagnostic detail |
| `workaround_attempted` | textarea | No | What the user or desk tried |

### Incident Triage Form (`form-triage`)

Shared fields (`incident_title`, `affected_user`, `affected_email`, `service_affected`, `device_or_system`, `ci_ref`, `category`, `issue_description`, `steps_to_reproduce`, `workaround_attempted`) are prefilled automatically because their field names match the entry form.

Triage-only fields:

| Field | Type | Required | Notes |
|---|---|---|---|
| `triage_priority` | select | Yes | Assessed priority |
| `triage_category` | select | Yes | Controls step 3 routing |
| `enable_qc` | select | Yes | `Yes` routes to QC; `No` skips it |
| `triage_notes` | textarea | No | Initial assessment |

### Incident Resolution Form (`form-implementation`)

One form is shared by all four resolution tasks; only the assigned group changes.

| Field | Type | Required | Notes |
|---|---|---|---|
| `resolution_description` | textarea | Yes | Included in the notification |
| `resolution_code` | select | Yes | Includes **Deferred to Change** |
| `impl_notes` | textarea | No | Extra work notes |

Context fields (`incident_title`, `affected_user`, `service_affected`, `triage_category`, `issue_description`, `triage_notes`) are prefilled for the resolver.

### QC Verification Form (`form-qc`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `customer_confirmed` | select | Yes | `Yes — Satisfied` or `No — Requires Further Action` |
| `qc_notes` | textarea | No | Verification notes |

Context fields (`incident_title`, `affected_user`, `affected_email`, `resolution_description`) are prefilled.

---

## Routing logic

### Step 3 — Route by Category

```json
{
  "routes": [
    {"expression": "data['triage_category'] == 'Network Team'", "target_step_id": "step-4"},
    {"expression": "data['triage_category'] == 'Server Team'", "target_step_id": "step-5"},
    {"expression": "data['triage_category'] == 'Application Team'", "target_step_id": "step-6"}
  ],
  "default_target_step_id": "step-7"
}
```

- The expression reads the merged run data. The value must match the select option exactly.
- The default route catches `Handle in Triage` and any missing or unexpected value. The workflow always has a safe path.

### Step 8 — QC Required?

```json
{
  "routes": [
    {"expression": "data['enable_qc'] == 'Yes'", "target_step_id": "step-9"}
  ],
  "default_target_step_id": "step-10"
}
```

This is a binary branch with an explicit default. Only `Yes` triggers QC.

### Step 9 — QC loop

```json
{
  "routes": [
    {"expression": "data['customer_confirmed'] == 'No — Requires Further Action'", "target_step_id": "step-2"}
  ],
  "default_target_step_id": "step-10"
}
```

If the user says the issue is not resolved, the incident returns to **Triage Assessment** for reassessment. It does not return to the same resolution task, so triage can change the owning team or priority.

> **Loop safety:** every loop needs a clear exit condition. This loop exits when the user confirms resolution. In production, monitor repeated loops and review aging incidents.

### Step 10 — Resolution email

```text
To: $input.affected_email
Subject: Incident Resolved — $input.incident_title
Body: ...
```

The email executor replaces `$input.<field>` with values from the accumulated run input. Because task results are merged into run data, `resolution_description` and `resolution_code` from the resolution task are available here.

---

## How to learn from this workflow

1. Run the package linter and inspect the XML definitions.
2. Import the workflow and open it in the designer.
3. Submit a test incident and follow the run in the run monitor.
4. Watch how fields with matching names appear in the triage task form.
5. Open the triage task, choose **No** for QC, and complete the resolution task. Check the email log.
6. Repeat with **Yes** for QC and select **No — Requires Further Action**. Confirm the run returns to triage.

### Customization exercises

- **Add a Major Incident branch:** add a `major_incident` select field to triage, add a task for major incident coordination, and route to it before step 3.
- **Add a priority condition:** route `1-Critical` incidents to a dedicated escalation task before the normal team route.
- **Add a CMDB lookup step:** use `cmdb_lookup` with `ci_ref` before triage and display the CI owner in the triage form.
- **Add a reopen email:** add an email step after the resolution notification for follow-up surveys or metrics.
- **Restrict categories:** replace free-form category options with your service catalog categories.

---

## Operations notes

- **SLA/OLA:** the demo data seeder creates starter group OLA targets for IT Triage Team, Network Team, Server Team, Application Team, and QC Verification Team. Review them before production.
- **Email:** configure SMTP and test the resolution notification before publishing.
- **QC ownership:** QC Verification Team should be independent of the resolver when possible.
- **Re-triage loop:** review runs that loop more than once per week to find routing or triage-quality problems.
- **Deferred to Change:** when a resolution code is **Deferred to Change**, create a Change Management request and reference the incident. This package does not automatically create the change record.
- **Reporting:** use the run and task data to report volume by team, priority, and resolution code. Use the platform's reporting/SQL views to build dashboards.
