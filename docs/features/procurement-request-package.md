# Procurement Purchase Request Package

**Package file:** `backend/app/data/demo-workflows/procurement-purchase-request.xml`  
**Workflow:** Procurement Purchase Request  
**Steps:** 22 · **Forms:** 10 · **Groups:** 6  
**Category:** Business Operations

---

## Purpose

The Procurement Purchase Request package is a production-ready workflow for buying goods and services. It covers purchase intake, Procurement review, tiered approvals, purchase orders, delivery tracking, goods receipt, invoice matching, closure, and exception notifications.

It is useful for procurement, finance, operations, and shared service teams. The package shows these platform features in one workflow:

- currency fields (`estimated_amount`, `invoice_amount`, `actual_amount`, `corrected_invoice_amount`);
- amount-based routing: requests up to 5000 skip approval; requests above 5000 need Manager approval; requests above 50000 also need Finance Review and Executive Sponsors approval;
- bounded revision loop when Procurement returns a request to the requester;
- multiple date targets: `purchase_required_by` from the required-by date and `expected_delivery_date` from the expected delivery date;
- bounded goods-receipt resolution loop for damaged or missing deliveries;
- bounded invoice-mismatch correction loop;
- separate closure, rejection, receipt-exception, and invoice-exception notifications.

The workflow imports unpublished in the `test` environment. Package forms are marked published so the workflow can run after you publish it.

---

## Step map

```text
[1] Submit Purchase Request (form)
          │
          ▼
[2] Procurement Review (human task — Procurement Team)
          │
          ▼
[3] Procurement Decision (condition)
   ├─ Return ─────────────▶ [4] Revise Purchase Request
   │                           ├─ back to [2] (max 2 traversals)
   │                           └─ after limit ───────────▶ [20] Notify Request Rejected
   ├─ Reject ────────────────────────────────────────────▶ [20] Notify Request Rejected
   ├─ Proceed ──▶ [5] Route by Amount (condition)
   │                 ├─ amount <= 5000 ──────────────────▶ [10] Issue Purchase Order
   │                 └─ default ──▶ [6] Manager Approval
   │                                   ├─ rejected ──────▶ [20] Notify Request Rejected
   │                                   └─ approved ──────▶ [7] High Value Review Required?
   │                                                         ├─ amount > 50000 ──▶ [8] Finance Review
   │                                                         │                         │ approved
   │                                                         │                         ▼
   │                                                         │                    [9] Executive Sponsors Approval
   │                                                         │                         │ approved
   │                                                         └─ default ──────────────┤
   │                                                                                   ▼
   │                                                                     [10] Issue Purchase Order (Procurement Team)
   │                                                                                   │
   │                                                                                   ▼
   │                                                                     [11] Set Procurement Date Targets (calculation)
   │                                                                                   │
   │                                                                                   ▼
   │                                                                     [12] Goods Receipt (Receiving Team)
   │                                                                                   │
   │                                                                                   ▼
   │                                                                     [13] Receipt Decision (condition)
   │                                                                        ├─ Accepted ─────────────▶ [15] Invoice Matching
   │                                                                        ├─ Damaged/Missing ─────▶ [14] Supplier Resolution
   │                                                                        │                              ├─ back to [12] (max 2 traversals)
   │                                                                        │                              └─ after limit ─────▶ [21] Notify Receipt Exception
   │                                                                                                      │
   │                                                                     [15] Invoice Matching (Accounts Payable Team)
   │                                                                                   │
   │                                                                                   ▼
   │                                                                     [16] Invoice Decision (condition)
   │                                                                        ├─ Match ────────────────▶ [18] Procurement Closure
   │                                                                        ├─ Mismatch ────────────▶ [17] Resolve Invoice Mismatch
   │                                                                        │                              ├─ back to [15] (max 2 traversals)
   │                                                                        │                              └─ after limit ─────▶ [22] Notify Invoice Exception
   │                                                                                                      │
   │                                                                     [18] Procurement Closure (Procurement Team)
   │                                                                                   │
   │                                                                                   ▼
   │                                                                     [19] Notify Closure (email)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Purchase Request Form | Captures the request, supplier, amount, dates, and budget code |
| 2 | human_task | Procurement Team | Procurement Review Form | Proceeds, returns, or rejects the request |
| 3 | condition | — | — | Starts bounded revision loop, sends rejection, or routes by amount |
| 4 | human_task | Procurement Team | Revise Purchase Request Form | Updates returned request details |
| 5 | condition | — | — | Sends requests up to 5000 to Purchase Order; others to Manager approval |
| 6 | approval | Managers | Purchase Approval Form | Approves or rejects requests above 5000 |
| 7 | condition | — | — | Sends requests above 50000 to Finance Review; others to Purchase Order |
| 8 | approval | Finance Review Team | Purchase Approval Form | Approves or rejects high-value requests |
| 9 | approval | Executive Sponsors | Purchase Approval Form | Final approval for requests above 50000 |
| 10 | human_task | Procurement Team | Purchase Order Form | Issues the purchase order and records delivery estimate |
| 11 | calculation | — | — | Creates `purchase_required_by` and `expected_delivery_date` date targets |
| 12 | human_task | Receiving Team | Goods Receipt Form | Records accepted, damaged, or missing delivery |
| 13 | condition | — | — | Routes accepted delivery to invoice matching, exceptions to bounded resolution, or repeated exceptions to notice |
| 14 | human_task | Procurement Team | Supplier Resolution Form | Records replacement or correction details |
| 15 | human_task | Accounts Payable Team | Invoice Matching Form | Matches or mismatches invoice |
| 16 | condition | — | — | Routes matched invoice to closure, mismatch to bounded correction, or repeated mismatch to notice |
| 17 | human_task | Procurement Team | Invoice Mismatch Resolution Form | Records corrected invoice or supplier credit details |
| 18 | human_task | Procurement Team | Procurement Closure Form | Records outcome, actual amount, delivery date, and supplier performance |
| 19 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends closure notice |
| 20 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends rejection notice |
| 21 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends receipt exception notice |
| 22 | email | `$input.requester_email`, CC `$input.manager_email` | — | Sends invoice exception notice |

---

## Forms and fields

All forms use a two-column layout. Later forms repeat context fields so the platform prefills request data and notifications have the values they need. Context fields are not required on later forms.

### Purchase Request Form (`form-request`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `item_description` | textarea | Yes | Item or service to buy |
| `requester_name` | string | Yes | Used in notifications |
| `requester_email` | email | Yes | All outcome notifications go here |
| `department` | select | Yes | Engineering, Finance, HR, IT, Operations, Product, Sales, Other |
| `manager_email` | email | Yes | Manager receives approval and exception copies |
| `supplier_name` | string | Yes | Preferred supplier or `TBD` |
| `category` | select | Yes | IT Hardware, Software, Services, Office Supplies, Facilities, Marketing, Other |
| `estimated_amount` | currency | Yes | USD currency field |
| `currency_code` | select | No | USD, EUR, or GBP |
| `required_by_date` | date-time | Yes | Creates `purchase_required_by` date target |
| `expected_delivery_date` | date-time | No | Optional supplier delivery estimate |
| `justification` | textarea | Yes | Business reason for the purchase |
| `budget_code` | string | Yes | Cost centre or budget reference |

### Procurement Review Form (`form-procurement-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `procurement_decision` | select | Yes | `Proceed`, `Return`, or `Reject` |
| `procurement_notes` | textarea | Yes | Reason for return/rejection or review notes |

### Revise Purchase Request Form (`form-revise-request`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `supplier_name` | string | Yes | Updated supplier |
| `item_description` | textarea | Yes | Updated item or service |
| `estimated_amount` | currency | Yes | Updated amount |
| `currency_code` | select | No | USD, EUR, or GBP |
| `required_by_date` | date-time | Yes | Updated required-by date |
| `expected_delivery_date` | date-time | No | Updated delivery estimate |
| `revision_notes` | textarea | Yes | Changes made by the requester |

### Purchase Approval Form (`form-approval`)

Shared by Manager, Finance Review, and Executive Sponsors steps.

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` or `rejected` |
| `approval_notes` | textarea | No | Decision rationale; included in rejection email |

### Purchase Order Form (`form-po`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `purchase_order_number` | string | Yes | Purchase order reference |
| `currency_code_select` | select | No | USD, EUR, or GBP |
| `expected_delivery_date` | date-time | Yes | Creates `expected_delivery_date` date target |
| `po_notes` | textarea | No | Delivery or supplier notes |

### Goods Receipt Form (`form-receipt`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `receipt_decision` | select | Yes | `Accepted`, `Damaged`, or `Missing` |
| `receipt_notes` | textarea | Yes | Receipt findings |
| `received_date` | date-time | No | Date goods or services arrived |
| `received_by` | string | No | Receiving team member |

### Supplier Resolution Form (`form-resolution`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `resolution_notes` | textarea | Yes | Replacement or correction agreed with supplier |
| `replacement_expected_date` | date-time | No | Expected replacement date |
| `supplier_contact` | string | No | Supplier contact person |

### Invoice Matching Form (`form-invoice-match`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `invoice_number` | string | Yes | Supplier invoice reference |
| `invoice_amount` | currency | Yes | USD currency field |
| `invoice_decision` | select | Yes | `Match` or `Mismatch` |
| `invoice_notes` | textarea | Yes | Matching notes or mismatch reason |

### Invoice Mismatch Resolution Form (`form-invoice-resolution`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `invoice_resolution_notes` | textarea | Yes | Correction or credit details |
| `corrected_invoice_number` | string | No | Corrected invoice reference |
| `corrected_invoice_amount` | currency | No | Corrected amount |

### Procurement Closure Form (`form-closure`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `closure_summary` | textarea | Yes | Final summary; included in closure email |
| `final_outcome` | select | Yes | `Completed — Paid`, `Completed — Partially Paid`, `Closed — Cancelled` |
| `actual_delivery_date` | date-time | Yes | Actual delivery or completion date |
| `actual_amount` | currency | Yes | Final amount |
| `supplier_performance` | textarea | No | Supplier score or comments |
| `lessons_learned` | textarea | No | Lessons for future purchases |

---

## Routing logic

### Procurement decision and revision loop

```json
{
  "routes": [
    {"expression": "data['procurement_decision'] == 'Return'", "target_step_id": "step-4"},
    {"expression": "data['procurement_decision'] == 'Reject'", "target_step_id": "step-20"},
    {"expression": "data['procurement_decision'] == 'Proceed'", "target_step_id": "step-5"}
  ],
  "default_target_step_id": "step-20"
}
```

Step 4 uses a bounded back-edge route:

```json
{
  "routes": [
    {"expression": "True", "target_step_id": "step-2", "max_traversals": 2}
  ],
  "default_target_step_id": "step-20"
}
```

Step 4 returns to step 2. The back-edge route can run twice. A third revision skips the exhausted route and follows the default route to the rejection email. Unexpected decisions fail closed to rejection.

### Amount routing

```json
{
  "routes": [
    {"expression": "data['estimated_amount'] <= 5000", "target_step_id": "step-10"}
  ],
  "default_target_step_id": "step-6"
}
```

Requests at or below 5000 go directly to Purchase Order. Requests above 5000 go to Manager approval. After Manager approval, step 7 sends requests above 50000 to Finance Review and then Executive Sponsors approval. Other approved requests go to Purchase Order.

### Date targets

```json
{
  "expression": "data['required_by_date']",
  "date_target_key": "purchase_required_by",
  "date_targets": [
    {"key": "expected_delivery_date", "expression": "data['expected_delivery_date']"}
  ],
  "next_step_ids": ["step-12"]
}
```

Step 11 creates `purchase_required_by` and `expected_delivery_date`. `required_by_date` is required on the request form, and `expected_delivery_date` is required on the Purchase Order Form, so both values exist when the calculation runs.

### Receipt loop

`Accepted` goes to Invoice Matching. `Damaged` and `Missing` go to Supplier Resolution. Supplier Resolution routes back to Goods Receipt up to two times. When the limit is reached, Supplier Resolution goes to `Notify Receipt Exception`.

### Invoice loop

`Match` goes to Procurement Closure. `Mismatch` goes to Resolve Invoice Mismatch. Resolve Invoice Mismatch routes back to Invoice Matching up to two times. When the limit is reached, Resolve Invoice Mismatch goes to `Notify Invoice Exception`.

---

## Groups

| Group | Purpose |
|---|---|
| Procurement Team | Request review, purchase orders, supplier resolution, and closure |
| Managers | Approval of requests above 5000 |
| Finance Review Team | Budget review of requests above 50000 |
| Executive Sponsors | Final approval of requests above 50000 |
| Receiving Team | Goods receipt and delivery checks |
| Accounts Payable Team | Invoice matching and mismatch handling |

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the six procurement groups, or replace group names in the XML with your own groups.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the groups with default OLA targets.
5. Submit a purchase request from the portal and work through the tasks. Configure SMTP to deliver notifications.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Amount <= 5000, Procurement proceeds | Manager approval is skipped → Purchase Order → date targets → Goods Receipt → Invoice Matching → Closure → closure email |
| Amount between 5000 and 50000, Manager approves | Manager approval → Purchase Order → closure path |
| Amount > 50000, all approvals approve | Manager → Finance Review → Executive Sponsors → Purchase Order → closure path |
| Procurement selects Return twice, then Proceed | Revise Request → Procurement Review cycle twice, then continues |
| Procurement selects Return after loop limit | Rejection email is sent |
| Procurement selects Reject | Rejection email is sent with review notes |
| Manager, Finance, or Executive rejects | Rejection email is sent |
| Goods Receipt selects Damaged or Missing | Supplier Resolution → Goods Receipt re-check, up to two cycles |
| Repeated damaged or missing delivery | Receipt exception email is sent |
| Invoice selects Mismatch | Resolve Invoice Mismatch → Invoice Matching re-check, up to two cycles |
| Repeated invoice mismatch | Invoice exception email is sent |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to the procurement groups, or confirm imported group names match production groups. |
| Request above 5000 skips Manager approval | Confirm the amount is a number and is greater than 5000. |
| Request above 50000 skips Finance or Executive approval | Confirm the amount is greater than 50000 and Manager approval is `approved`. |
| Date target is missing | Confirm `required_by_date` and `expected_delivery_date` are valid. Both are required in the workflow forms. |
| Return loop stops | The bounded revision route allows two return cycles; a third revision sends the rejection email. |
| Notification not received | Check SMTP settings, requester and manager email values, and spam filters. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [ITSM Workflow Package](itsm-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
