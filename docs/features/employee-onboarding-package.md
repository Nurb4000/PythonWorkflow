# Employee Onboarding and Offboarding Package

**Package file:** `backend/app/data/demo-workflows/employee-onboarding-offboarding.xml`  
**Workflow:** Employee Onboarding and Offboarding  
**Steps:** 14 · **Forms:** 8 · **Groups:** 4  
**Category:** Human Resources

---

## Purpose

This package is a production-ready employee lifecycle reference workflow. It handles both onboarding and offboarding requests in one process:

- portal intake for onboarding or offboarding;
- HR review with an approval or cancellation decision;
- conditional routing to separate onboarding and offboarding paths;
- manager checklists for onboarding and exit preparation;
- IT provisioning for new employees, or access removal and asset recovery for leavers;
- date targets for the employee start date, last working date, exit completion date, and equipment readiness;
- onboarding confirmation or offboarding closure;
- cancellation and completion notifications to the requester and manager.

The workflow imports unpublished in the `test` environment. Package forms are marked published so the workflow can run after you publish it.

---

## Step map

```text
[1] Submit Employee Lifecycle Request (form)
        │
        ▼
[2] HR Lifecycle Review (human task — HR Operations Team)
        │
        ▼
[3] HR Decision (condition)
   ├─ Cancelled ──────────────────────────────────────────▶ [13] Notify Lifecycle Request Cancelled (email)
   └─ default ──▶ [4] Route by Request Type (condition)
                     ├─ Onboarding ──▶ [5] Manager Onboarding Checklist (Hiring Managers)
                     │                         │
                     │                         ▼
                     │                 [6] IT Account and Equipment Provisioning (IT Onboarding Team)
                     │                         │
                     │                         ▼
                     │                 [7] Set Onboarding Date Targets (calculation)
                     │                         │
                     │                         ▼
                     │                 [8] Onboarding Completion and Confirmation (HR)
                     │                         │
                     │                         ▼
                     │                 [14] Notify Employee Lifecycle Completed (email)
                     └─ default (Offboarding) ──▶ [9] Manager Exit Checklist (Hiring Managers)
                                                   │
                                                   ▼
                                          [10] IT Access Removal and Asset Recovery (IT Offboarding Team)
                                                   │
                                                   ▼
                                          [11] Offboarding Closure (HR)
                                                   │
                                                   ▼
                                          [12] Set Offboarding Date Targets (calculation)
                                                   │
                                                   ▼
                                          [14] Notify Employee Lifecycle Completed (email)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Employee Lifecycle Request Form | Captures the request and employee details |
| 2 | human_task | HR Operations Team | HR Lifecycle Review Form | Approves or cancels the request |
| 3 | condition | — | — | Sends cancelled requests to the cancellation email |
| 4 | condition | — | — | Routes onboarding and offboarding requests |
| 5 | human_task | Hiring Managers | Manager Onboarding Checklist Form | Assigns a buddy and first-week plan |
| 6 | human_task | IT Onboarding Team | IT Onboarding Provisioning Form | Creates accounts and prepares equipment |
| 7 | calculation | — | — | Creates `employee_start_date` and `onboarding_equipment_due` targets |
| 8 | human_task | HR Operations Team | Onboarding Completion and Confirmation Form | Confirms onboarding is complete |
| 9 | human_task | Hiring Managers | Manager Exit Checklist Form | Confirms handover and exit arrangements |
| 10 | human_task | IT Offboarding Team | IT Offboarding and Asset Recovery Form | Removes access and recovers assets |
| 11 | human_task | HR Operations Team | Offboarding Closure Form | Closes offboarding and checks payroll handoff |
| 12 | calculation | — | — | Creates `last_working_date` and `exit_completion_date` targets |
| 13 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends the cancellation notice |
| 14 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends the completion confirmation |

---

## Forms and fields

All forms use a two-column layout. Context fields reuse the same names as earlier forms, so the platform prefills them automatically. Context fields are not required on later forms.

### Employee Lifecycle Request Form (`form-request`)

Entry form shown on the portal. The date fields use conditional visibility and required rules.

| Field | Type | Required | Notes |
|---|---|---|---|
| `request_type` | select | Yes | `Onboarding` or `Offboarding`; controls routing |
| `employee_name` | string | Yes | Employee name used in notifications |
| `employee_id` | string | Yes | Employee identifier |
| `requester_name` | string | Yes | Person who submits the request |
| `requester_email` | email | Yes | Cancellation and completion notifications go here |
| `department` | select | Yes | Engineering, Finance, HR, IT, Operations, Product, Sales, Other |
| `job_title` | string | Yes | Role title |
| `manager_name` | string | Yes | Hiring or line manager |
| `manager_email` | email | Yes | Copied on notifications |
| `employee_start_date` | date-time | Conditional | Visible and required for Onboarding |
| `last_working_date` | date-time | Conditional | Visible and required for Offboarding |
| `location` | select | No | Remote, Office, Hybrid |
| `equipment_needed` | boolean | No | Equipment request flag |
| `equipment_details` | textarea | No | Equipment notes |
| `notes` | textarea | No | Additional request notes |

### HR Lifecycle Review Form (`form-hr-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `hr_decision` | select | Yes | `Approved` or `Cancelled`; controls step 3 |
| `hr_notes` | textarea | Yes | Decision rationale; included in cancellation email |
| `cancellation_reason` | textarea | Conditional | Visible and required when HR selects Cancelled |

### Manager Onboarding Checklist Form (`form-onboarding-checklist`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `manager_checklist_status` | select | Yes | Complete, In Progress, Blocked |
| `buddy_assigned` | string | Yes | Onboarding buddy |
| `first_week_plan` | textarea | Yes | First-week schedule |
| `team_intro_date` | date-time | No | Team introduction date |
| `checklist_notes` | textarea | No | Additional notes |

### IT Onboarding Provisioning Form (`form-it-provisioning`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `account_status` | select | Yes | Created, Pending, Blocked |
| `accounts_created` | textarea | Yes | Accounts and applications provisioned |
| `equipment_status` | select | Yes | Prepared, Shipped, Pending, Not Required |
| `equipment_assigned` | textarea | Conditional | Required when equipment is not marked Not Required |
| `equipment_due_date` | date-time | No | Creates the `onboarding_equipment_due` date target |
| `access_groups` | textarea | No | Access groups assigned |
| `it_notes` | textarea | No | IT notes |

### Onboarding Completion and Confirmation Form (`form-onboarding-completion`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `onboarding_outcome` | select | Yes | Completed or Completed with Follow-up |
| `completion_date` | date-time | Yes | Onboarding completion date |
| `completion_summary` | textarea | Yes | Included in completion email |
| `follow_up_actions` | textarea | No | Follow-up actions |
| `onboarding_notes` | textarea | No | Additional notes |

### Manager Exit Checklist Form (`form-offboarding-checklist`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `exit_checklist_status` | select | Yes | Complete, In Progress, Blocked |
| `handover_plan` | textarea | Yes | Work handover plan |
| `knowledge_transfer_owner` | string | Yes | Person taking over knowledge transfer |
| `exit_interview_date` | date-time | No | Exit interview date |
| `checklist_notes` | textarea | No | Additional notes |

### IT Offboarding and Asset Recovery Form (`form-it-offboarding`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `access_removal_status` | select | Yes | Removed, Pending, Blocked |
| `systems_removed` | textarea | Yes | Systems and access removed |
| `asset_return_status` | select | Yes | Returned, Scheduled, Pending, Not Required |
| `assets_recovered` | textarea | Conditional | Required when assets are not marked Not Required |
| `return_tracking_reference` | string | No | Return tracking reference |
| `it_notes` | textarea | No | IT notes |

### Offboarding Closure Form (`form-offboarding-closure`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `offboarding_outcome` | select | Yes | Closed or Closed with Follow-up |
| `payroll_handoff_status` | select | Yes | Complete or Pending |
| `completion_date` | date-time | Yes | Exit completion date; creates the `exit_completion_date` target |
| `completion_summary` | textarea | Yes | Included in completion email |
| `follow_up_actions` | textarea | No | Follow-up actions |
| `offboarding_notes` | textarea | No | Additional notes |

---

## Routing logic

### Step 3 — HR Decision

```json
{
  "routes": [
    {"expression": "data['hr_decision'] == 'Cancelled'", "target_step_id": "step-13"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 4 — Route by Request Type

```json
{
  "routes": [
    {"expression": "data['request_type'] == 'Onboarding'", "target_step_id": "step-5"}
  ],
  "default_target_step_id": "step-9"
}
```

### Step 7 — Onboarding Date Targets

```json
{
  "expression": "data['employee_start_date']",
  "date_target_key": "employee_start_date",
  "date_targets": [
    {"key": "onboarding_equipment_due", "expression": "data['equipment_due_date']"}
  ],
  "next_step_ids": ["step-8"]
}
```

### Step 12 — Offboarding Date Targets

```json
{
  "expression": "data['last_working_date']",
  "date_target_key": "last_working_date",
  "date_targets": [
    {"key": "exit_completion_date", "expression": "data['completion_date']"}
  ],
  "next_step_ids": ["step-14"]
}
```

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the four groups, or replace the XML group names with your own groups.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the groups with default OLA targets.
5. Submit an onboarding or offboarding request from the portal and work through the tasks.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Onboarding, HR approves | Manager checklist → IT provisioning → start date target → onboarding completion → completion email |
| Onboarding, equipment marked Not Required | `equipment_assigned` is optional; workflow continues |
| Offboarding, HR approves | Manager exit checklist → IT access removal → offboarding closure → date targets → completion email |
| HR cancels request | No manager or IT tasks; cancellation email is sent |
| Onboarding form without start date | Validation blocks submit until the start date is filled |
| Offboarding form without last working date | Validation blocks submit until the last working date is filled |
| Manager checklist or IT task is Blocked | Task completes and blocker notes are saved for later tasks and closure |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to HR Operations Team, IT Onboarding Team, IT Offboarding Team, and Hiring Managers. |
| Onboarding path not selected | Confirm `request_type` is exactly `Onboarding`. |
| Offboarding path not selected | Confirm `request_type` is exactly `Offboarding`; this is the default route. |
| Start or last working date is missing | Fill the date field that matches the selected request type. |
| Date target is missing | Confirm the source date field is valid and the matching calculation step is enabled. |
| Notification not received | Check SMTP settings, requester and manager email addresses, and spam filters. |
| Import succeeds but forms are unpublished | Publish the forms or re-import this package; package forms include `isPublished="true"`. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
