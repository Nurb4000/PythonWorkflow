# Service Request Fulfilment Workflow

**Package file:** `backend/app/data/demo-workflows/service-request-fulfilment.xml`  
**Workflow:** Service Request Fulfilment  
**Steps:** 12 · **Forms:** 5 · **Groups:** 5

---

## Purpose

Service Request Fulfilment handles standard, planned requests such as access, hardware, software, and new-user onboarding. Unlike an incident, a request is not a break/fix event: it moves through review, optional approval, fulfilment, and delivery confirmation.

The workflow shows three useful patterns:

1. **Conditional approval** — the Service Desk decides whether manager approval is needed.
2. **Shared fulfilment form** — one form serves several fulfilment teams.
3. **Confirmation loop** — if the requester did not receive the service, the request returns to review.

---

## Step map

```text
[1] Submit Service Request (form)
        │
        ▼
[2] Service Desk Review (human task — IT Triage Team)
        │
        ▼
[3] Manager Approval Required? (condition)
   ├─ Yes ──▶ [4] Manager Approval (Managers)
   │              ├─ approved ─────────────▶ [5]
   │              └─ rejected / default ───▶ [12] Notify Request Rejected
   └─ No / default ───────────────────────▶ [5]

[5] Route to Fulfilment Team (condition)
   ├─ Network Team ─────▶ [6] Network Team Fulfilment ──────┐
   ├─ Server Team ──────▶ [7] Server Team Fulfilment ───────┤
   ├─ Application Team ─▶ [8] Application Team Fulfilment ──┤
   └─ default ──────────▶ [9] Service Desk Fulfilment ──────┤
                                                            ▼
[10] Delivery Confirmation (human task — IT Triage Team)
   ├─ No — Not Delivered ──▶ back to [2] Service Desk Review
   └─ default ─────────────▶ [11] Notify Request Fulfilled
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Service Request Form | Starts the run |
| 2 | human_task | IT Triage Team | Service Request Review Form | Sets priority, approval flag, fulfilment team |
| 3 | condition | — | — | Branches on manager approval |
| 4 | approval | Managers | Service Request Approval Form | Approves or rejects |
| 5 | condition | — | — | Routes to the fulfilment team |
| 6 | human_task | Network Team | Service Request Fulfilment Form | Network fulfilment |
| 7 | human_task | Server Team | Service Request Fulfilment Form | Server fulfilment |
| 8 | human_task | Application Team | Service Request Fulfilment Form | Application fulfilment |
| 9 | human_task | IT Triage Team | Service Request Fulfilment Form | Fallback fulfilment |
| 10 | human_task | IT Triage Team | Service Request Confirmation Form | Confirms delivery or loops to review |
| 11 | email | `$input.requester_email` | — | Fulfilment notification |
| 12 | email | `$input.requester_email` | — | Rejection notification |

---

## Forms and fields

### Service Request Form (`form-entry`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `request_title` | string | Yes | Used in notifications |
| `requester_name` | string | Yes | Prefills task forms |
| `requester_email` | email | Yes | Notification recipient |
| `department` | select | Yes | Localize options |
| `service_requested` | select | Yes | Access, Hardware, Software, Onboarding, Other |
| `urgency` | select | Yes | `1-Critical` … `4-Low` |
| `needed_by_date` | date | No | Requested delivery date |
| `request_details` | textarea | Yes | Exact access, item, or quantity |
| `business_justification` | textarea | Yes | Supports manager approval |

### Service Request Review Form (`form-review`)

Context fields (`request_title`, `requester_name`, `service_requested`, `urgency`, `needed_by_date`, `request_details`, `business_justification`) are prefilled.

| Field | Type | Required | Notes |
|---|---|---|---|
| `review_priority` | select | Yes | Assessed priority |
| `approval_required` | select | Yes | `Yes` enters the approval path |
| `fulfilment_team` | select | Yes | Controls step 5 routing |
| `review_notes` | textarea | No | Review notes |

### Service Request Approval Form (`form-approval`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `approval_decision` | select | Yes | `approved` or `rejected` |
| `decision_reason` | textarea | Yes | Shown in the rejection email |

Context fields are prefilled from the request and review.

### Service Request Fulfilment Form (`form-fulfilment`)

Used by all four fulfilment tasks.

| Field | Type | Required | Notes |
|---|---|---|---|
| `fulfilment_notes` | textarea | Yes | What was done |
| `fulfilment_status` | select | Yes | Completed / Partially Completed / Blocked |
| `assets_or_access_provided` | textarea | Yes | What the requester received |
| `next_steps` | textarea | No | Follow-up instructions |

Request context is prefilled.

### Service Request Confirmation Form (`form-confirmation`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `delivery_confirmed` | select | Yes | `Yes — Delivered` or `No — Not Delivered` |
| `confirmation_notes` | textarea | No | Notes from the confirmation |

Fulfilment details (`request_title`, `requester_name`, `service_requested`, `fulfilment_status`, `assets_or_access_provided`) are prefilled.

---

## Routing logic

### Step 3 — Manager Approval Required?

```json
{
  "routes": [
    {"expression": "data['approval_required'] == 'Yes'", "target_step_id": "step-4"}
  ],
  "default_target_step_id": "step-5"
}
```

The Service Desk can route low-risk requests directly to fulfilment. Use this control carefully: define a policy for which request types always need approval, and train the desk to follow it. A common improvement is to replace the manual choice with a condition on `service_requested` or cost.

### Step 4 — Approval outcomes

```json
{
  "routes": [
    {"expression": "data['approval_decision'] == 'approved'", "target_step_id": "step-5"},
    {"expression": "data['approval_decision'] == 'rejected'", "target_step_id": "step-12"}
  ],
  "default_target_step_id": "step-12"
}
```

The default also routes to rejection. That is deliberate: an unexpected or missing decision must never release a request to fulfilment.

### Step 5 — Route to Fulfilment Team

Routes to Network Team, Server Team, or Application Team; default goes to **Service Desk Fulfilment** (IT Triage Team). The default is a safe fallback when the selected team is missing or unknown.

### Step 10 — Confirmation loop

```json
{
  "routes": [
    {"expression": "data['delivery_confirmed'] == 'No — Not Delivered'", "target_step_id": "step-2"}
  ],
  "default_target_step_id": "step-11"
}
```

If delivery fails, the request returns to **Service Desk Review**. The review can re-check the request, approve it again if required, and route it to a different fulfilment team. The loop exits when delivery is confirmed.

---

## How to learn from this workflow

1. Submit a request with **Manager Approval Required = No** and complete a simple fulfilment. This shows the shortest path.
2. Submit a request with **Yes** for approval and reject it. Inspect the rejection email and run history.
3. Submit a request with approval and choose an unexpected fulfilment team or default. See the fallback route.
4. Complete a fulfilment and select **No — Not Delivered**; confirm the run returns to review.

### Customization exercises

- **Automatic approval rule:** remove or ignore the manual `approval_required` choice and add a condition on `service_requested` or on a cost field.
- **Add a cost field:** add `estimated_cost` number field and route requests above a threshold to manager approval.
- **Add catalogue-specific fields:** create separate entry forms per service request type, or use conditional form logic if your form schema supports it.
- **Close the loop with the requester:** add a survey email after step 11.
- **Add SLA measurement:** attach the IT Service Desk service to runs and review SLA targets for fulfilment.

---

## Operations notes

- **Approval policy:** review who may choose `approval_required = No`. Use role/group permissions and audit logs if needed.
- **Fulfilment forms:** the same form is shared by all teams to keep reporting simple. Add team-specific fields only if they have generic names, or create team-specific forms.
- **Delivery confirmation:** assign confirmation to the Service Desk so it is independent of the fulfilment team when possible.
- **Blocked or partially completed requests:** the confirmation loop lets the desk reassess. Managers should review blocked requests for alternate options or cancellation.
- **Email:** configure SMTP and test both fulfilled and rejected messages before publishing.
