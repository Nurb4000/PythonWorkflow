# Privacy Request Handling Package

**Package file:** `backend/app/data/demo-workflows/privacy-request-dsar.xml`  
**Workflow:** Privacy Request Handling  
**Steps:** 15 · **Forms:** 8 · **Groups:** 4  
**Category:** Business Operations / Privacy

---

## Purpose

The Privacy Request Handling package is a production-ready workflow for data subject privacy requests. It covers the full lifecycle:

- portal request intake with request type, jurisdiction, dates, and special category data;
- Privacy Office identity verification before any data is searched;
- legal response deadline date targets;
- data search and collection across systems and processors;
- legal and privacy review with a denial path;
- response preparation, source-system data action, and response delivery;
- closure, archive reference, retention period, and requester notifications.

The workflow imports unpublished in `test` environment. Package forms are marked published so the workflow can run after you publish it.

---

## Step map

```text
[1] Submit Privacy Request (form)
        │
        ▼
[2] Privacy Intake Verification (human task — Privacy Office)
        │
        ▼
[3] Verification Decision (condition)
   ├─ Unable to Verify / Rejected ──▶ [13] Notify Privacy Request Verification Issue (email)
   └─ default (Verified) ───────────▶ [4] Set Privacy Response Deadline (calculation)
                                             │
                                             ▼
                                      [5] Data Search and Collection (Data Search Team)
                                             │
                                             ▼
                                      [6] Legal and Privacy Review (Legal Review Team)
                                             │
                                             ▼
                                      [7] Legal Decision (condition)
                                         ├─ Rejected ──▶ [14] Notify Privacy Request Denied (email)
                                         └─ default ───▶ [8] Prepare Privacy Response (Privacy Office)
                                                              │
                                                              ▼
                                                       [9] Apply Data Action (IT Records Team)
                                                              │
                                                              ▼
                                                       [10] Send Privacy Response (Privacy Office)
                                                              │
                                                              ▼
                                                       [11] Notify Privacy Response Sent (email)
                                                              │
                                                              ▼
                                                       [12] Close and Archive Privacy Request (Privacy Office)
                                                              │
                                                              ▼
                                                       [15] Notify Privacy Request Closed (email)
```

| Step | Type | Assigned group / target | Form | Outcome |
|---:|---|---|---|---|
| 1 | form | — | Privacy Request Form | Captures the request, jurisdiction, dates, and type |
| 2 | human_task | Privacy Office | Privacy Identity Verification Form | Verifies identity and routes the request |
| 3 | condition | — | — | Sends unverified or rejected requests to the verification issue email |
| 4 | calculation | — | — | Creates `privacy_request_due` and `privacy_response_target` date targets |
| 5 | human_task | Data Search Team | Privacy Data Search Form | Records systems searched, data found, and findings |
| 6 | human_task | Legal Review Team | Privacy Legal Review Form | Approves or rejects the request after legal review |
| 7 | condition | — | — | Sends rejected requests to the denial email |
| 8 | human_task | Privacy Office | Privacy Response Preparation Form | Prepares the response package and redactions |
| 9 | human_task | IT Records Team | Privacy Data Action Form | Applies correction, deletion, export, portability, or objection action |
| 10 | human_task | Privacy Office | Privacy Response Send Form | Records response channel and delivery confirmation |
| 11 | email | `$input.requester_email` | — | Confirms the response was sent |
| 12 | human_task | Privacy Office | Privacy Request Closure Form | Records final outcome, archive reference, and retention |
| 13 | email | `$input.requester_email` | — | Tells the requester that verification failed or was rejected |
| 14 | email | `$input.requester_email` | — | Tells the requester that legal review denied the request |
| 15 | email | `$input.requester_email` | — | Sends the closure confirmation |

---

## Forms and fields

All forms use a two-column layout. Context fields reuse the same names as earlier forms, so the platform prefills them automatically. Context fields are not required on later forms.

### Privacy Request Form (`form-intake`)

Entry form shown on the portal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `requester_name` | string | Yes | Full name |
| `requester_email` | email | Yes | All notifications go here |
| `requester_phone` | string | No | Contact number |
| `request_type` | select | Yes | Access, Correction, Deletion, Portability, Objection |
| `identity_verified` | select | Yes | Yes or No; confirmed again by the Privacy Office |
| `jurisdiction` | select | Yes | EU/EEA (GDPR), UK (UK GDPR), California (CCPA/CPRA), Canada (PIPEDA), Other |
| `request_description` | textarea | Yes | Data or action requested |
| `deletion_scope` | select | Conditional | Visible and required only when `request_type` is `Deletion` |
| `received_date` | date-time | Yes | Date the request was received |
| `response_due_date` | date-time | Yes | Creates the privacy date targets |
| `sensitive_data` | select | Yes | Yes or No |
| `previous_request_reference` | string | No | Earlier related request |
| `contact_preference` | select | No | Email, Secure portal, Phone, Postal mail |

### Privacy Identity Verification Form (`form-verification`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `verification_decision` | select | Yes | `Verified`, `Unable to Verify`, `Rejected` |
| `verification_date` | date-time | Yes | Date of verification |
| `identity_check_notes` | textarea | Yes | What was checked and the decision reason |
| `documents_checked` | textarea | No | Evidence reviewed |

### Privacy Data Search Form (`form-search`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `data_search_scope` | textarea | Yes | Systems, departments, and record types searched |
| `systems_searched` | textarea | Yes | Applications, databases, and archives |
| `data_found` | select | Yes | Yes or No |
| `data_categories_found` | textarea | Yes | Categories of personal data found |
| `records_count` | integer | No | Number of records found |
| `third_party_processors` | textarea | No | Processors that hold relevant data |
| `search_findings` | textarea | Yes | Summary of locations, format, and retention |
| `search_completed_date` | date-time | Yes | Date the search was completed |

### Privacy Legal Review Form (`form-legal-review`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `legal_decision` | select | Yes | `Approved` or `Rejected` |
| `legal_review_date` | date-time | Yes | Date of review |
| `legal_notes` | textarea | Yes | Decision rationale |
| `restrictions_or_redactions` | textarea | No | Required restrictions or redactions |
| `legal_basis_for_denial` | string | No | Legal basis when rejected |

### Privacy Response Preparation Form (`form-response-prep`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `response_summary` | textarea | Yes | What the requester will receive |
| `response_method` | select | Yes | Secure portal download, Encrypted email, Postal mail |
| `response_package_reference` | string | Yes | Package identifier |
| `redactions_applied` | textarea | No | Redactions made |
| `prepared_date` | date-time | Yes | Date response was prepared |
| `response_notes` | textarea | No | Additional notes |

### Privacy Data Action Form (`form-data-action`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `action_type` | select | Yes | Access export, Correction applied, Deletion completed, Portability export, Objection recorded, No action required |
| `action_status` | select | Yes | Completed, Partially Completed, Not Applicable |
| `records_affected` | integer | No | Number of records changed |
| `completed_date` | date-time | Yes | Date the action completed |
| `action_notes` | textarea | Yes | Systems updated and exceptions |
| `retention_exception` | textarea | No | Records kept for a legal retention duty |

### Privacy Response Send Form (`form-response-send`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `response_channel` | select | Yes | Secure portal, Encrypted email, Postal mail |
| `response_sent_date` | date-time | Yes | Date sent |
| `delivery_confirmation` | string | Yes | Delivery proof or confirmation reference |
| `send_notes` | textarea | No | Additional notes |

### Privacy Request Closure Form (`form-closure`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `closure_summary` | textarea | Yes | Final summary |
| `final_outcome` | select | Yes | Response sent, Denied, Unable to verify, or Withdrawn closed outcomes |
| `closed_date` | date-time | Yes | Date closed |
| `archive_reference` | string | Yes | Archive identifier |
| `records_retention_until` | date-time | No | Retention end date |
| `lessons_learned` | textarea | No | Process lessons |
| `follow_up_actions` | textarea | No | Remaining actions |

---

## Routing logic

### Step 3 — Verification Decision

```json
{
  "routes": [
    {"expression": "data['verification_decision'] == 'Unable to Verify'", "target_step_id": "step-13"},
    {"expression": "data['verification_decision'] == 'Rejected'", "target_step_id": "step-13"}
  ],
  "default_target_step_id": "step-4"
}
```

### Step 4 — Privacy Date Targets

```json
{
  "expression": "data['response_due_date']",
  "date_target_key": "privacy_request_due",
  "date_targets": [
    {"key": "privacy_response_target", "expression": "data['response_due_date']"}
  ],
  "next_step_ids": ["step-5"]
}
```

### Step 7 — Legal Decision

```json
{
  "routes": [
    {"expression": "data['legal_decision'] == 'Rejected'", "target_step_id": "step-14"}
  ],
  "default_target_step_id": "step-8"
}
```

The default route fails closed to the next expected step. Unexpected legal values still continue to response preparation, so restrict the form options or add a review task if you need stricter handling.

---

## Install and run

1. Import the package from **Marketplace** or through **Workflows → Import**.
2. Add users to the four privacy groups, or replace the XML group names with your own groups.
3. Publish the workflow in **Production** and enable **Show in Portal**.
4. Optionally run **Admin → Seed demo data** to create the groups with default OLA targets.
5. Submit a privacy request from the portal and work through the tasks.

The package uses `environment="test"` and `isPublished="false"` on the workflow. Forms use `isPublished="true"`.

### Test scenarios to run

| Test | Expected result |
|---|---|
| Verified request, legal approved | Date targets created → data search → legal review → response prep → data action → response sent → closure → closure email |
| Unable to Verify | No data search; verification issue email is sent |
| Verification Rejected | No data search; verification issue email is sent |
| Legal review Rejected | No response preparation; denial email is sent |
| Request type Deletion | `deletion_scope` is visible and required on the intake form |
| Response due date in the future | Privacy calendar shows `privacy_request_due` and `privacy_response_target` |

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Portal does not show the workflow | Publish it in Production and enable Show in Portal. |
| Task is assigned to nobody | Add users to the privacy groups, or confirm imported group names match your production groups. |
| `deletion_scope` is hidden | Set Request Type to `Deletion`; the field is conditional. |
| Privacy date target is missing | Confirm `response_due_date` is a valid date-time value and step 4 is enabled. |
| Notification not received | Check SMTP settings, `requester_email`, and spam filters. |
| Legal rejection continues to preparation | Confirm the Legal Decision select value is exactly `Rejected`. |

---

## Related documentation

- [Project Intake and Management Package](project-intake-package.md)
- [Workflow Engine and Executors](workflow-engine.md)
- [Task System and Portal](task-system.md)
- [Entry Forms & Tasks](../entry-forms-and-tasks.md)
- [Git Export/Import CLI](workflows/git-export-cli.md)
