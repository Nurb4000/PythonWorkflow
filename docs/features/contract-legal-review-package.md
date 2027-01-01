# Contract and Legal Review Package

**Package file:** `backend/app/data/demo-workflows/contract-legal-review.xml`  
**Workflow:** Contract and Legal Review  
**Steps:** 15 · **Forms:** 7 · **Groups:** 5  
**Category:** Business Operations

---

## Purpose

The Contract and Legal Review package is a production-ready workflow for contract intake, procurement screening, legal review, approval, signature execution, archive, and closure.

It is useful for procurement, legal, finance, and business teams that need a repeatable contract process. It demonstrates these platform features together:

- a portal contract request with currency, dates, select fields, and a contact email;
- procurement intake screening before legal work starts;
- legal review with a bounded rework loop using `max_traversals: 2`;
- value-based approval routing: contracts above USD 50,000 need finance review and executive sponsor approval; smaller contracts use contract approver approval;
- rejection notifications at screening, legal review, approval, signature, or exhausted rework;
- contract date targets for expiry and review dates;
- archive and closure with a final closure email.

The workflow imports unpublished in `test` environment, like the other business packages. The package forms are marked published so the workflow can run after you publish the workflow.

---

## Step map

```text
[1] Submit Contract Request (form)
        │
        ▼
[2] Procurement Intake Review (human task — Procurement Team)
        │
        ▼
[3] Procurement Decision (condition)
   ├─ Reject ───────────────────────────────────────────────▶ [15] Notify Contract Rejected (email)
   └─ default ──▶ [4] Legal Review (human task — Legal Review Team)
                       │
                       ▼
                  [5] Legal Decision (condition)
                     ├─ Rejected ───────────────────────────▶ [15] Notify Contract Rejected
                     ├─ Rework Required ──▶ [6] Rework Request (Procurement Team)
                     │                         │ route True back to [4], max 2 traversals
                     │                         └─ default (limit reached) ──▶ [15] Notify Contract Rejected
                     ├─ Approved ──▶ [7] Route by Contract Value (condition)
                     │                 ├─ value > 50000 ──▶ [8] Finance Review
                     │                 │                      │ Approved
                     │                 │                      ▼
                     │                 │                 [9] Executive Sponsor Approval
                     │                 │                      │ Approved
                     │                 └─ default ──▶ [10] Contract Approver Approval
                     │                                      │ Approved
                     │                                      ├──────────────┐
                     │                                      ▼              ▼
                     │                                  [11] Signature Execution (Contract Approvers)
                     │                                      ├─ Declined ──▶ [15] Notify Contract Rejected
                     │                                      └─ default ──▶ [12] Set Contract Date Targets
                     │                                                            │
                     │                                                            ▼
                     │                                                   [13] Archive and Closure (Procurement Team)
                     │                                                            │
                     │                                                            ▼
                     │                                                   [14] Notify Contract Closure (email)
                     └─ default ───────────────────────────────▶ [15] Notify Contract Rejected
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Contract Request Form | Captures the contract request and dates |
| 2 | human_task | Procurement Team | Procurement Intake Review Form | Proceeds to legal review or rejects |
| 3 | condition | — | — | Sends rejected requests to the rejection email |
| 4 | human_task | Legal Review Team | Legal Review Form | Approves, requests rework, or rejects |
| 5 | condition | — | — | Routes rejected, rework, approved, and default outcomes |
| 6 | human_task | Procurement Team | Contract Rework Request Form | Coordinates changes and loops back to legal review |
| 7 | condition | — | — | Routes contracts above USD 50,000 to finance review |
| 8 | approval | Finance Review Team | Contract Approval Form | Approves or rejects the financial terms |
| 9 | approval | Executive Sponsors | Contract Approval Form | Approves or rejects high-value commitments |
| 10 | approval | Contract Approvers | Contract Approval Form | Approves or rejects smaller contracts |
| 11 | human_task | Contract Approvers | Contract Signature Form | Records signature outcome and date |
| 12 | calculation | — | — | Creates `contract_expiry_date` and `contract_review_date` date targets |
| 13 | human_task | Procurement Team | Contract Archive and Closure Form | Archives the contract and records closure |
| 14 | email | `$input.contact_email` | — | Sends the closure notification |
| 15 | email | `$input.contact_email` | — | Sends the rejection or stopped-review notification |

---

## Forms and fields

All forms use a two-column layout. Context fields reuse the same names as earlier forms, so the platform prefills them automatically. Context fields are not required on later forms.

### Contract Request Form (`form-intake`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `contract_title` | string | Yes | Used in task titles and email subjects |
| `counterparty_name` | string | Yes | Vendor, customer, or partner name |
| `contract_type` | select | Yes | Software License, Professional Services, Goods Supply, Facilities, Consulting, Other |
| `contract_owner` | string | Yes | Internal contract owner |
| `contract_value` | currency | Yes | USD; controls approval routing above 50,000 |
| `risk_level` | select | Yes | Low, Medium, High |
| `contract_effective_date` | date-time | Yes | Planned effective date |
| `contract_expiry_date` | date-time | Yes | Creates the `contract_expiry_date` date target |
| `contract_review_date` | date-time | Yes | Creates the `contract_review_date` date target |
| `contact_email` | email | Yes | All outcome notifications go here |
| `contract_summary` | textarea | Yes | Scope, terms, and key obligations |
| `request_notes` | textarea | No | Extra requester notes |

### Procurement Intake Review Form (`form-procurement-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `procurement_decision` | select | Yes | `Proceed` or `Reject`; controls step 3 |
| `procurement_notes` | textarea | No | Included in the rejection email |

### Legal Review Form (`form-legal-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `legal_decision` | select | Yes | `Approved`, `Rework Required`, or `Rejected`; controls step 5 |
| `legal_notes` | textarea | Yes | Review findings and rework instructions |

### Contract Rework Request Form (`form-rework`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `rework_summary` | textarea | Yes | Changes made after legal review |
| `revised_terms_summary` | textarea | No | Summary of revised terms |
| `rework_completion_notes` | textarea | No | Completion notes |

### Contract Approval Form (`form-approval`)

One shared form for finance review, executive sponsors, and contract approvers.

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `Approved` or `Rejected` |
| `approval_notes` | textarea | No | Decision rationale; included in the rejection email |

### Contract Signature Form (`form-signature`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `signature_status` | select | Yes | `Signed`, `Pending Counterparty`, or `Declined`; `Declined` goes to the rejection email |
| `signature_date` | date-time | Yes | Date of signature outcome |
| `signature_notes` | textarea | No | Signature notes or decline reason |

### Contract Archive and Closure Form (`form-closure`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `closure_summary` | textarea | Yes | Final summary; included in the closure email |
| `final_status` | select | Yes | `Executed` or `Terminated` |
| `archive_location` | string | Yes | Where the executed contract is stored |
| `archive_date` | date-time | Yes | Archive date |
| `lessons_learned` | textarea | No | Lessons for future contracts |

---

## Routing logic

### Step 3 — Procurement Decision

```json
{
  "routes": [
    {"expression": "data['procurement_decision'] == 'Reject'", "target_step_id": "step-15"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 5 — Legal Decision

```json
{
  "routes": [
    {"expression": "data['legal_decision'] == 'Rejected'", "target_step_id": "step-15"},
    {"expression": "data['legal_decision'] == 'Rework Required'", "target_step_id": "step-6"},
    {"expression": "data['legal_decision'] == 'Approved'", "target_step_id": "step-7"}
  ],
  "default_target_step_id": "step-15"
}
```

### Step 6 — Bounded Rework Loop

```json
{
  "routes": [
    {"expression": "True", "target_step_id": "step-4", "max_traversals": 2}
  ],
  "default_target_step_id": "step-15"
}
```

`step-6` returns to the same Legal Review step (`step-4`) and uses the bounded loop route with `max_traversals: 2`. The engine reopens the cycle steps and creates a new Legal Review task each time. After two rework cycles, the route is exhausted and the default target sends the stopped-review notification. Loop counts are stored in `run.custom_data.loop_traversals`.

### Step 7 — Route by Contract Value

```json
{
  "routes": [
    {"expression": "data['contract_value'] > 50000", "target_step_id": "step-8"}
  ],
  "default_target_step_id": "step-10"
}
```

Contracts above USD 50,000 go to Finance Review, then Executive Sponsor Approval. Other contracts go to Contract Approver Approval.

### Approval and signature steps

- Approval steps use `data['approval_decision'] == 'Approved'` to continue.
- `data['approval_decision'] == 'Rejected'` and the default route go to the rejection email.
- Signature execution sends `Declined` to the rejection email. Other values continue to the date target calculation.

### Step 12 — Contract Date Targets

```json
{
  "expression": "data['contract_expiry_date']",
  "date_target_key": "contract_expiry_date",
  "date_targets": [
    {"key": "contract_review_date", "expression": "data['contract_review_date']"}
  ],
  "next_step_ids": ["step-13"]
}
```

Step 12 creates both targets in order. The output `date_targets_created` lists each created target as `{target_key, id}`.

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the five contract groups, or replace the groups in the XML with your own group names.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the contract groups.
5. Submit a contract request from the portal and work through the tasks.

The package uses `environment="test"` and `isPublished="false"` on the workflow. Forms are marked `isPublished="true"`.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Procurement rejects | No legal review; rejection email is sent |
| Legal approves a contract of USD 10,000 | Contract Approver Approval → Signature → two date targets → archive → closure email |
| Legal approves a contract of USD 75,000 | Finance Review → Executive Sponsor Approval → Signature → date targets → archive → closure |
| Legal requests rework once or twice | Rework Request returns to the same Legal Review step each time; legal approval then continues |
| Legal requests rework a third time | Bounded loop limit is reached; rejection email is sent |
| Legal rejects | Rejection email is sent |
| Approval rejects | Rejection email is sent with approval notes |
| Signature is declined | Rejection email is sent; no date targets or archive task |
| Signature is pending counterparty | Task completes; date targets, archive, and closure continue |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to the five contract groups. |
| High-value contract skips finance review | Confirm `contract_value` is numeric and greater than 50000. |
| Rework does not return to legal review | Confirm step 6 is enabled and keeps the `max_traversals: 2` route to step 4. |
| Contract date targets are missing | Confirm expiry and review dates are valid `date-time` values and step 12 is enabled. |
| Notification not received | Check SMTP settings, the `contact_email` value, and spam filters. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
