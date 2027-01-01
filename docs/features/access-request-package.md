# Access Request and Review Package

**Package file:** `backend/app/data/demo-workflows/access-request-review.xml`  
**Workflow:** Access Request and Review  
**Steps:** 14 · **Forms:** 6 · **Groups:** 4  
**Category:** Business Operations

---

## Purpose

The Access Request and Review package is a production-ready workflow for application and system access. It takes a request from portal intake through manager approval, application owner approval, optional security review for privileged access, provisioning or removal, access date targets, confirmation, and outcome notification.

It also covers periodic access reviews. A periodic review skips manager approval and goes directly to the application owner review task before date targets and confirmation.

The workflow imports unpublished in `test` environment, like the other business packages. The package forms are marked published so the workflow can run after you publish it and enable Show in Portal.

---

## Step map

```text
[1] Submit Access Request (form)
        │
        ▼
[2] Identity Access Intake Review (human task — Identity Access Team)
        │
        ▼
[3] Intake Decision (condition)
   ├─ Decline ─────────────────────────────────────────────▶ [14] Notify Access Request Declined (email)
   └─ default ──▶ [4] Route by Access Type (condition)
                     ├─ Periodic Review ──────────────────▶ [13] Periodic Access Review (Application Owners)
                     │                                              │
                     └─ default ──▶ [5] Manager Approval             │
                                       ├─ rejected ──▶ [14]          │
                                       └─ approved ──▶ [6] Privileged Access? (condition)
                                                          ├─ Privileged ──▶ [7] Security Review
                                                          │                    ├─ rejected ──▶ [14]
                                                          │                    └─ approved ──▶ [8]
                                                          └─ default ──────────────────────▶ [8] Application Owner Approval
                                                                                                ├─ rejected ──▶ [14]
                                                                                                └─ approved ──▶ [9] Provision, Change, or Remove Access
                                                                                                                   │
                                                                                                                   ▼
                                                                                                      [10] Set Access Date Targets (calculation)
                                                                                                                   │
                                                                                                                   ▼
                                                                                                      [11] Access Confirmation and Review (Identity Access Team)
                                                                                                                   │
                                                                                                                   ▼
                                                                                                      [12] Notify Access Outcome (email)
```

[13] Periodic Access Review also flows into [10] Set Access Date Targets, then [11] confirmation, then [12] outcome email.

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Access Request Form | Captures the request, justification, dates, and manager contact |
| 2 | human_task | Identity Access Team | Access Intake Review Form | Accepts or declines the request |
| 3 | condition | — | — | Sends declined requests to the rejection email |
| 4 | condition | — | — | Routes periodic reviews to the application owner review task |
| 5 | approval | Managers | Access Approval Form | Approves or rejects the request |
| 6 | condition | — | — | Requires security review only for Privileged access |
| 7 | approval | Security Reviewers | Access Approval Form | Approves or rejects privileged access |
| 8 | approval | Application Owners | Access Approval Form | Approves or rejects the application access |
| 9 | human_task | Identity Access Team | Access Provisioning Form | Provisions, changes, or removes access |
| 10 | calculation | — | — | Creates `access_expiry_date` and `periodic_access_review` date targets |
| 11 | human_task | Identity Access Team | Access Confirmation Form | Confirms the final access state and follow-up actions |
| 12 | email | requester, CC manager | — | Sends the completed access outcome |
| 13 | human_task | Application Owners | Periodic Access Review Form | Records retain, modify, or revoke review decision |
| 14 | email | requester, CC manager | — | Sends the declined access decision |

---

## Forms and fields

All forms use a two-column layout. Later forms repeat requester, manager, application, access type, and access level as optional context fields so they prefill from earlier forms.

### Access Request Form (`form-access-request`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `requester_name` | string | Yes | Person who needs access |
| `requester_email` | email | Yes | Outcome notification address |
| `department` | select | Yes | Localize options if needed |
| `manager_name` | string | Yes | Requester manager |
| `manager_email` | email | Yes | Manager copy and approval contact |
| `application_name` | string | Yes | System, application, or resource |
| `access_type` | select | Yes | `New Access`, `Access Change`, `Access Removal`, or `Periodic Review`; controls step 4 |
| `access_level` | select | Yes | `Standard` or `Privileged`; controls step 6 |
| `business_justification` | textarea | Yes | Reason access is needed |
| `access_start_date` | date-time | Yes | Planned access start |
| `access_expiry_date` | date-time | Yes | Creates the `access_expiry_date` date target |
| `next_review_date` | date-time | Yes | Creates the `periodic_access_review` date target |

### Access Intake Review Form (`form-intake-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `intake_decision` | select | Yes | `Proceed` or `Decline`; controls step 3 |
| `review_notes` | textarea | No | Intake assessment |

### Access Approval Form (`form-approval`)

Shared form for manager, security, and application owner approval steps.

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` or `rejected` |
| `approval_notes` | textarea | No | Decision rationale; included in the decline email |

### Access Provisioning Form (`form-provisioning`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `provisioning_action` | select | Yes | `Provisioned`, `Modified`, or `Removed` |
| `provisioning_status` | select | Yes | `Completed` or `Pending` |
| `provisioning_details` | textarea | Yes | Role, group, account, or removal details |
| `provisioning_notes` | textarea | No | Additional notes |

### Periodic Access Review Form (`form-periodic-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `periodic_review_decision` | select | Yes | `Retain Access`, `Modify Access`, or `Revoke Access` |
| `updated_review_date` | date-time | Yes | Updated review date |
| `review_notes` | textarea | Yes | Review rationale |

### Access Confirmation Form (`form-confirmation`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `confirmation_status` | select | Yes | `Confirmed` or `Follow-up Required` |
| `confirmation_notes` | textarea | Yes | Confirmation details; included in the outcome email |

---

## Routing logic

### Step 3 — Intake Decision

```json
{
  "routes": [
    {"expression": "data['intake_decision'] == 'Decline'", "target_step_id": "step-14"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 4 — Route by Access Type

```json
{
  "routes": [
    {"expression": "data['access_type'] == 'Periodic Review'", "target_step_id": "step-13"}
  ],
  "default_target_step_id": "step-5"
}
```

### Step 6 — Privileged Access?

```json
{
  "routes": [
    {"expression": "data['access_level'] == 'Privileged'", "target_step_id": "step-7"}
  ],
  "default_target_step_id": "step-8"
}
```

### Approval steps

Each approval step uses the same route pattern:

- `data['approval_decision'] == 'approved'` continues the process.
- `data['approval_decision'] == 'rejected'` goes to step 14, the decline email.
- The default route also goes to step 14, so an unexpected value fails closed.

### Step 10 — Access Date Targets

```json
{
  "expression": "data['access_expiry_date']",
  "date_target_key": "access_expiry_date",
  "date_targets": [
    {"key": "periodic_access_review", "expression": "data['next_review_date']"}
  ],
  "next_step_ids": ["step-11"]
}
```

Step 10 creates the access expiry target first, then the periodic review target. The output `date_targets_created` lists each created target as `{target_key, id}`. A missing or invalid review date is logged and skipped.

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the four groups: Identity Access Team, Application Owners, Security Reviewers, and Managers.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the groups with default OLA targets.
5. Submit an access request from the portal and work through the tasks.

The package uses `environment="test"` and `isPublished="false"` on the workflow, like the other business packages. Forms are marked `isPublished="true"`.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Standard New Access, all approve | Intake → manager → app owner → provisioning → date targets → confirmation → outcome email |
| Privileged New Access, all approve | Manager → security → app owner → provisioning → date targets → confirmation |
| Access Removal, all approve | Intake → manager → app owner → provisioning (`Removed`) → date targets → confirmation |
| Periodic Review | Intake → application owner review → date targets → confirmation → outcome email |
| PMO intake declines | Rejection email; no approvals or provisioning |
| Manager, security, or application owner rejects | Rejection email with approval notes |
| Invalid approval value | Default route sends rejection email (fail closed) |
| Missing next review date | Access expiry target is created; review target is skipped with a log entry |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to Identity Access Team, Application Owners, Security Reviewers, or Managers. |
| Manager approval is skipped | Confirm `access_type` is not `Periodic Review`; periodic reviews go to step 13. |
| Security review is skipped | Confirm `access_level` is exactly `Privileged`. |
| Access review date target is missing | Confirm `next_review_date` is a valid `date-time` value and step 10 is enabled. |
| Notification not received | Check SMTP settings, requester and manager email addresses, and spam filters. |
| Import succeeds but forms are unpublished | Publish the forms or re-import the current package; package forms include `isPublished="true"`. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Date Targets and Calendar](workflows/project-portfolio.md)
