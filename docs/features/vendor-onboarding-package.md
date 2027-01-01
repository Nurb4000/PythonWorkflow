# Vendor Onboarding and Risk Review Package

**Package file:** `backend/app/data/demo-workflows/vendor-onboarding-risk-review.xml`  
**Workflow:** Vendor Onboarding and Risk Review  
**Steps:** 16 · **Forms:** 7 · **Groups:** 5  
**Category:** Business Operations

---

## Purpose

The Vendor Onboarding and Risk Review package is a production-ready workflow for procurement, risk, security, legal, and finance teams. It takes a vendor request from intake through risk assessment, approvals, contract finalization, activation, verification, and renewal tracking.

It covers:

- procurement intake with an accept or decline decision;
- vendor risk assessment with Low, Medium, and High tiers;
- security and legal approvals only for high-risk vendors;
- finance approval only when the contract value is USD 50,000 or more;
- contract finalization with contract reference and payment terms;
- two date targets: `contract_renewal_date` from `contract_end_date` and `vendor_review_date` from `next_review_date`;
- vendor activation with a verification step and a bounded rework loop;
- activation and decline email notifications to the requester and vendor contact;
- conditional form fields for vendor data access notes and high-risk mitigation plans.

The workflow imports unpublished in the `test` environment. Package forms are marked published so the workflow can run after you publish it.

---

## Step map

```text
[1] Submit Vendor Request (form)
        │
        ▼
[2] Procurement Intake Review (human task — Procurement Team)
        │
        ▼
[3] Procurement Decision (condition)
   ├─ Decline ─────────────────────────────────────────────▶ [16] Notify Vendor Declined (email)
   └─ default ──▶ [4] Vendor Risk Assessment (human task — Vendor Risk Team)
                        │
                        ▼
                 [5] High-Risk Review Required? (condition)
                   ├─ High ──▶ [6] Security Review (approval — Information Security Reviewers)
                   │                │ approved
                   │                ▼
                   │            [7] Legal Review (approval — Legal Review Team)
                   │                │ approved
                   └─ default ──────┤
                                    ▼
                          [8] Finance Approval Required? (condition)
                             ├─ contract_value >= 50000 ──▶ [9] Finance Review (approval — Finance Review Team)
                             └─ default ───────────────────┤
                                                           ▼
                                              [10] Contract Finalization (human task — Procurement Team)
                                                           │
                                                           ▼
                                              [11] Set Vendor Date Targets (calculation)
                                                           │
                                                           ▼
                                              [12] Activate Vendor (human task — Procurement Team)
                                                           │
                                                           ▼
                                              [13] Verify Vendor Activation (human task — Vendor Risk Team)
                                                           │
                                                           ▼
                                              [14] Activation Verification Decision (condition)
                                                 ├─ Rework Required (max 2) ──▶ [12] Activate Vendor
                                                 └─ default ──────────────────▶ [15] Notify Vendor Activated (email)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Vendor Request Form | Captures the vendor request and business need |
| 2 | human_task | Procurement Team | Procurement Review Form | Accepts or declines the request and names the contract owner |
| 3 | condition | — | — | Sends declined requests to the decline email |
| 4 | human_task | Vendor Risk Team | Vendor Risk Assessment Form | Sets risk tier and records findings |
| 5 | condition | — | — | Routes High-risk vendors through security and legal review |
| 6 | approval | Information Security Reviewers | Vendor Approval Form | Approves or rejects security and data access |
| 7 | approval | Legal Review Team | Vendor Approval Form | Approves or rejects legal and compliance terms |
| 8 | condition | — | — | Requires finance approval for contract value >= USD 50,000 |
| 9 | approval | Finance Review Team | Vendor Approval Form | Approves or rejects the contract value and budget |
| 10 | human_task | Procurement Team | Contract Finalization Form | Records contract reference, terms, and dates |
| 11 | calculation | — | — | Creates `contract_renewal_date` and `vendor_review_date` |
| 12 | human_task | Procurement Team | Vendor Activation Form | Activates the vendor and records access |
| 13 | human_task | Vendor Risk Team | Vendor Activation Verification Form | Verifies activation or requests rework |
| 14 | condition | — | — | Sends rework back to activation with a limit of 2 traversals |
| 15 | email | `$input.requester_email`, CC `$input.vendor_contact_email` | — | Sends the activation notice |
| 16 | email | `$input.requester_email`, CC `$input.vendor_contact_email` | — | Sends the decline notice |

---

## Forms and fields

All forms use a two-column layout. Context fields reuse the same names as earlier forms, so the platform prefills them automatically. Context fields are not required on later forms.

### Vendor Request Form (`form-intake`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `vendor_name` | string | Yes | Legal vendor name; used in emails and task titles |
| `requester_name` | string | Yes | Prefills later forms |
| `requester_email` | email | Yes | Status and decision notifications go here |
| `department` | select | Yes | Localize options if needed |
| `vendor_contact_name` | string | Yes | Main vendor contact |
| `vendor_contact_email` | email | Yes | Copied on activation and decline emails |
| `vendor_website` | string | No | Vendor website |
| `service_category` | select | Yes | Software, Hardware, Consulting, Facilities, Staffing, Other |
| `contract_value` | currency (USD) | Yes | Controls finance approval routing |
| `contract_start_date` | date-time | Yes | Contract start |
| `contract_end_date` | date-time | Yes | Creates the contract renewal date target |
| `data_access` | select | Yes | No, Limited, or Sensitive |
| `security_notes` | textarea | Conditional | Visible and required when `data_access` is not `No` |
| `business_justification` | textarea | Yes | Main business case |

### Procurement Review Form (`form-procurement-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `contract_owner` | string | Yes | Internal owner of the vendor relationship |
| `intake_decision` | select | Yes | `Proceed` or `Decline`; controls step 3 |
| `procurement_notes` | textarea | No | Procurement assessment; included in the decline email |

### Vendor Risk Assessment Form (`form-risk`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `risk_tier` | select | Yes | `Low`, `Medium`, or `High`; controls step 5 |
| `risk_notes` | textarea | Yes | Risk findings |
| `high_risk_notes` | textarea | Conditional | Visible and required when `risk_tier` is `High` |

### Vendor Approval Form (`form-approval`)

One shared form for security, legal, and finance approvals.

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` or `rejected` |
| `approval_notes` | textarea | No | Decision rationale; included in the decline email |

### Contract Finalization Form (`form-contract`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `contract_reference` | string | Yes | Contract or purchase order reference |
| `contract_end_date` | date-time | Yes | Creates `contract_renewal_date` |
| `next_review_date` | date-time | Yes | Creates `vendor_review_date` |
| `payment_terms` | select | Yes | Net 30, Net 45, Net 60, Annual Prepay |
| `contract_summary` | textarea | Yes | Scope and key obligations |

### Vendor Activation Form (`form-activation`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `activated_by` | string | Yes | Person who completed activation |
| `activation_date` | date-time | Yes | Activation date |
| `portal_access_granted` | select | Yes | Yes, No, Not Applicable |
| `activation_notes` | textarea | Yes | Activation details; included in the activation email |

### Vendor Activation Verification Form (`form-verification`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `verification_outcome` | select | Yes | `Verified` or `Rework Required`; controls step 14 |
| `verification_notes` | textarea | Yes | Verification findings or rework instructions |

---

## Routing logic

### Step 3 — Procurement Decision

```json
{
  "routes": [
    {"expression": "data['intake_decision'] == 'Decline'", "target_step_id": "step-16"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 5 — High-Risk Review Required?

```json
{
  "routes": [
    {"expression": "data['risk_tier'] == 'High'", "target_step_id": "step-6"}
  ],
  "default_target_step_id": "step-8"
}
```

High-risk vendors go to Security Review and then Legal Review. Low- and Medium-risk vendors skip both approvals and go to the finance check.

### Step 8 — Finance Approval Required?

```json
{
  "routes": [
    {"expression": "data['contract_value'] >= 50000", "target_step_id": "step-9"}
  ],
  "default_target_step_id": "step-10"
}
```

### Approval steps

Each approval step uses the same route pattern:

- `data['approval_decision'] == 'approved'` continues the process.
- `data['approval_decision'] == 'rejected'` goes to step 16, the decline email.
- The default route also goes to step 16, so an unexpected value fails closed.

### Step 11 — Vendor Date Targets

```json
{
  "expression": "data['contract_end_date']",
  "date_target_key": "contract_renewal_date",
  "date_targets": [
    {"key": "vendor_review_date", "expression": "data['next_review_date']"}
  ],
  "next_step_ids": ["step-12"]
}
```

Step 11 creates `contract_renewal_date` and `vendor_review_date`. The targets appear in the Calendar for the workflow run.

### Step 14 — Activation Verification Decision

```json
{
  "routes": [
    {
      "expression": "data['verification_outcome'] == 'Rework Required'",
      "target_step_id": "step-12",
      "max_traversals": 2
    }
  ],
  "default_target_step_id": "step-15"
}
```

The route back to Activate Vendor is bounded to 2 traversals. After the limit is reached, the workflow continues to step 15.

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the five vendor groups, or replace the group names in the XML with your own groups.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the groups with default OLA targets.
5. Submit a vendor request from the portal and work through the tasks.

The package uses `environment="test"` and `isPublished="false"` on the workflow, like the other business packages. Forms are marked `isPublished="true"`.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Low-risk vendor, contract below USD 50,000 | Skips security, legal, and finance → contract finalization → date targets → activation → verification → activation email |
| High-risk vendor, contract at or above USD 50,000 | Security approved → legal approved → finance approved → contract → activation → verification → activation email |
| High-risk vendor, security or legal rejects | No contract or activation; decline email is sent |
| Contract below USD 50,000 | Finance approval is skipped |
| Procurement selects Decline | No risk assessment; decline email is sent |
| Vendor Risk selects Rework Required | Activation task runs again, up to 2 traversals, then verification continues |
| Contract or review date missing or invalid | Date target creation skips the invalid target and logs it |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to the vendor groups, or confirm imported group names match your production groups. |
| Finance approval is skipped | Confirm `contract_value` is numeric and is at least 50000. |
| Security or legal approval is skipped | Confirm the risk assessment selected exactly `High`. |
| Contract renewal or review target is missing | Confirm `contract_end_date` and `next_review_date` are valid `date-time` values and step 11 is enabled. |
| Notification not received | Check SMTP settings, the requester and vendor contact email values, and spam filters. |
| Import succeeds but forms are unpublished | Publish the forms or re-import with the current package; package forms include `isPublished="true"`. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Git Export/Import CLI](workflows/git-export-cli.md)
