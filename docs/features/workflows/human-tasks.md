# Human Tasks

**Version:** 1.0+  
**Last Updated:** 2026-08-25

---

## Overview

**Human tasks** pause workflow execution until a user completes an action (approve, reject, provide data, etc.). They enable **human-in-the-loop** automation for:

- Approval workflows (expense requests, change management)
- Data collection (intake forms, surveys)
- Review processes (code review, content moderation)
- Exception handling (error recovery, manual intervention)

### Task Lifecycle

```
Open → Owned → Completed → Closed
  ↓        ↓
Review   (optional)
```

---

## Creating a Human Task Step

In the Workflow Designer, add a **Human Task** step:

**Configuration:**
```json
{
  "step_type": "human_task",
  "title": "Manager Approval",
  "description": "Approve or reject the request",
  "assigned_to_user_id": "$input.manager_id",
  "form_id": 12,
  "timeout_hours": 48,
  "priority": 1
}
```

**Fields:**
- **Title:** Display name for the task
- **Description:** Instructions for the assignee
- **Assigned To:** User ID or expression (e.g., `$input.manager_id`)
- **Form ID:** Optional form for data collection
- **Timeout:** Hours before escalation (optional)
- **Priority:** Task priority (1=highest, 5=lowest)

---

## Task Assignment

### Direct Assignment
Assign to a specific user:
```json
"assigned_to_user_id": 42
```

### Dynamic Assignment
Use workflow data or expressions:
```json
"assigned_to_user_id": "$input.manager_id"
```

### Group Assignment
Assign to a group (any member can take the task):
```json
"assigned_group_id": 5
```

### Self-Service
Leave unassigned — users claim tasks from their queue.

### Rule-Based Assignment

Use `assignment_rules` on a `human_task` or `approval` step to choose the
assignee from workflow data. Rules run in order. The first rule whose `when`
expression is true wins. The expression uses the same `data[...]` syntax as a
condition step and reads the run input data.

Each rule can set `assigned_to_user_id`, `assigned_group_id`, or both. A rule
that omits one field leaves the step's static value unchanged. A rule with no
`when` (or an empty `when`) is an unconditional fallback. If no rule matches,
the static `assigned_to_user_id` / `assigned_group_id` values are used. An
invalid expression fails the step with a clear error.

```json
{
  "assigned_group_id": 5,
  "assignment_rules": [
    {
      "when": "data['estimated_budget'] >= 100000",
      "assigned_group_id": 7
    },
    {
      "when": "data['department'] == 'Finance'",
      "assigned_to_user_id": 42
    },
    {
      "assigned_group_id": 9
    }
  ]
}
```

In this example, a project with a budget of 100000 or more goes to group 7.
Otherwise, a Finance request goes to user 42. All other requests fall back to
group 9. Rule-based assignment runs before OLA target lookup, so the task uses
the OLA targets of the group selected by the rule.

### Multi-Approver Approval Policy

Use `approval_policy` on an `approval` or `human_task` step to create one approval
task per approver and advance only when the policy is satisfied:

```json
{
  "title": "Portfolio Board Approval",
  "step_type": "approval",
  "definition": {
    "approval_policy": {
      "mode": "quorum",
      "required_approvals": 2,
      "approver_user_ids": [12, 15, 18]
    }
  }
}
```

- `mode: "all"` requires every approver task to approve.
- `mode: "any"` requires one approval; remaining tasks are closed when the decision is reached.
- `mode: "quorum"` requires `required_approvals` approvals (must be between 1 and the number of approvers).
- Use `approver_user_ids` and/or `approver_group_ids`. One task is created for each entry.
- When no approver lists are given, the step's static `assigned_to_user_id` or `assigned_group_id` is used as a single approver.
- Decisions come from task result data: `approval_decision: "approved"` or `"rejected"`. A rejection closes the decision early once the remaining tasks cannot reach the required approval count.
- The aggregated step result contains `approval_decision`, `approval_notes`, `approvals`, `rejections`, `required_approvals`, `total_approvals`, and `approval_results`.
- While the policy is still pending, the run stays in `waiting`. Open tasks are closed with `custom_data.reason = "approval_policy_decided"` after the decision.
- Steps without `approval_policy` keep the legacy single-task behavior.

---

## Task Views

### Admin Tasks (`/admin/tasks`)
- View all tasks across the system
- Filter by status, assignee, workflow
- Reassign or close tasks
- View task history

### My Tasks (`/tasks` or `/my-tasks`)
- **Staff/User:** Tasks assigned to me or my group
- **Developer/Admin:** All tasks + own tasks

### Task Detail (`/tasks/{id}`)
- Full task information
- Associated form (if any)
- History and audit log
- Actions: Take, Complete, Reject, Close

---

## Task Actions

### Open → Owned
User "takes" the task, marking it as in progress.

**API:** `POST /tasks/{id}/take`

### Owned → Completed
User finishes the work and submits results.

**With form:** Fill out associated form and submit.  
**Without form:** Click "Complete" and optionally add comments.

**API:** `POST /tasks/{id}/complete` with `result_data`

### Owned → Review
Task sent back for review (optional step).

**API:** `POST /tasks/{id}/review`

### Review → Completed
Reviewer approves the task.

**API:** `POST /tasks/{id}/complete`

### Completed → Closed
Finalize the task (admin/developer only).

**API:** `POST /tasks/{id}/close`

### Rejection
Reject the task with reason (returns to previous step or cancels).

**API:** `POST /tasks/{id}/reject` with `reason`

---

## SLA/OLA Pause States

Tasks can be paused to halt SLA/OLA timers:

| State | Description | SLA Impact |
|-------|-------------|------------|
| `in_process` | Active, working on task | Timer running |
| `pending_customer_feedback` | Waiting on customer | **Paused** |
| `scheduled_with_customer` | Appointment set | **Paused** |
| `pending_vendor` | Waiting on vendor | **Paused** |
| `pending_internal_team` | Waiting on internal team | **Paused** |
| `scheduled` | Future scheduled work | **Paused** |

**Set pause state:** Task detail → dropdown → select state → "Set Pause"

**Resume:** Click "Resume" to return to `in_process`.

---

## Escalation

The scheduler checks active human tasks and applies the configured escalation
rules. Two mechanisms work together:

- **OLA breach notification (legacy):** If a task passes its OLA closure target,
  the scheduler notifies an admin. The task status stays unchanged.
- **Escalation rules (admin-managed):** Rules run in addition to the OLA check
  and can remind, reassign, escalate, or auto-decide a task.

### Escalation Rules

Admins manage rules under **Admin → Escalation Rules** (`/admin/escalation-rules`).
Each rule has a name, optional description, optional workflow scope, trigger,
action, optional message, and an enabled flag.

| Field | Values |
|-------|--------|
| `trigger_type` | `before_due`, `on_due`, `after_due` |
| `offset_minutes` | Minutes before/after the deadline (0 or more) |
| `fallback_hours` | Optional deadline used when a task has no OLA closure target and no `expires_at` |
| `action` | `remind`, `reassign`, `escalate_manager`, `auto_approve`, `auto_deny` |
| `target_user_id` / `target_group_id` | Target for `reassign`; `escalate_manager` can use a target user |

**Deadline priority:** task OLA closure target (`created_at + ola_closure_target_hours`),
then `custom_data.expires_at` / `custom_data.due_at` (ISO datetime), then the
rule's `fallback_hours` from `created_at`. If no deadline exists, the rule does
not fire.

**Actions:**

- **remind:** Sends a `task_reminder` notification with the rule message to the
  assignee (or group members).
- **reassign:** Moves the task to the target user or group, increases
  `escalation_level`, sets `escalated_at`, records the change in
  `custom_data.reassignments`, and sends a `task_assigned` notification.
- **escalate_manager:** Sends a `task_escalated` notification to the rule's
  target user, otherwise the assignee's `custom_data.manager_id`, otherwise the
  group's `custom_data.manager_user_id`, otherwise active admins. Increases
  `escalation_level`.
- **auto_approve / auto_deny:** Marks the task `completed`, sets `result_data`
  with `approved` (`true`/`false`), `decision`, `auto_action`, `rule_id`, and
  `rule_name`, and resumes the workflow run after commit.

**Fire once:** Each rule fires at most once per task. The scheduler stores the
first-fire timestamp in `custom_data.escalation_rule_runs` keyed by rule ID.
The rules are evaluated by `process_escalation_rules` inside the scheduler's
SLA breach check.

**API:** `GET /escalation-rules`, `POST /escalation-rules`,
`PUT /escalation-rules/{rule_id}`, `DELETE /escalation-rules/{rule_id}`.
Creating, updating, or deleting a rule requires an admin or developer account;
rules are scoped to the caller's tenant.

---

## Task Data

### Input Data (`task_data`)
Data passed to the task from upstream steps or entry form.

**Example:**
```json
{
  "request_id": "REQ-001",
  "amount": 5000,
  "requester_email": "john@example.com"
}
```

### Result Data (`result_data`)
Data submitted by the user upon completion.

**Example (with form):**
```json
{
  "approved": true,
  "comments": "Looks good, proceed",
  "risk_level": "low"
}
```

**Access in downstream steps:** `$input.result_data.approved`

---

## Notifications

Tasks trigger notifications:

- **Assignment:** When task is assigned to a user/group
- **Update:** When task status changes
- **Completion:** When task is completed
- **Timeout:** When task approaches deadline

**Configure:** Admin → Settings → Email (SMTP setup required)

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/tasks` | List tasks (paginated, filterable) |
| `GET` | `/tasks/{id}` | Get task details |
| `POST` | `/tasks/{id}/open` | Reopen a closed task |
| `POST` | `/tasks/{id}/take` | Take ownership of task |
| `POST` | `/tasks/{id}/review` | Send to review |
| `POST` | `/tasks/{id}/complete` | Complete task |
| `POST` | `/tasks/{id}/close` | Close task |
| `POST` | `/tasks/{id}/reject` | Reject task with reason |
| `PUT` | `/tasks/{id}` | Update task (admin) |
| `DELETE` | `/tasks/{id}` | Delete task (admin) |
| `GET` | `/portal/my-tasks` | Get my tasks (portal users) |
| `GET` | `/escalation-rules` | List task escalation rules |
| `POST` | `/escalation-rules` | Create an escalation rule |
| `PUT` | `/escalation-rules/{rule_id}` | Update an escalation rule |
| `DELETE` | `/escalation-rules/{rule_id}` | Delete an escalation rule |

---

## Best Practices

1. **Clear titles:** Describe what the user needs to do
2. **Detailed descriptions:** Include context and instructions
3. **Set priorities:** Use priority field for urgency
4. **Add forms:** Collect structured data instead of free text
5. **Configure timeouts:** Prevent tasks from being forgotten
6. **Use pause states:** Track why a task is stalled
7. **Review regularly:** Admin should audit open tasks weekly

---

## Related Documentation

- [Workflow Designer](./designer.md)
- [Form Designer](../forms/designer.md)
- [Workflow Designer](./designer.md)
- Email settings: Admin → Settings → Email

---

*Next: [Condition](./designer.md#condition)*
