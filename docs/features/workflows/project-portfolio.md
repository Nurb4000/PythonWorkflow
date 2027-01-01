# Project Portfolio and Calendar

This guide covers two project-facing views built on existing workflow runs and
date targets:

- **Project portfolio** — a rollup of workflow runs that collect a project request.
- **Calendar targets** — date targets filtered by a date range, with due-soon reminders.

---

## Project portfolio API

`GET /api/v1/portfolio/projects`

A workflow run appears in the portfolio when its accumulated `input_data`
contains a non-empty `project_title`. This works for the Project Intake and
Management package and for any custom project workflow that uses the same field.

Query parameters:

| Parameter | Description |
|---|---|
| `workflow_id` | Only include runs for this workflow ID |
| `status` | Only include runs with this workflow status |
| `search` | Case-insensitive search over project title, requester, department, and sponsor |
| `page`, `page_size` | Standard pagination (`page_size` max 200) |

The response uses the standard list envelope: `items`, `total`, `page`,
`page_size`, `pages`, plus a `summary` object.

Each item includes:

- `run_id`, `workflow_id`, `workflow_name`, `project_title`, `status`
- `requester_name`, `department`, `sponsor_name`, `project_type`, `project_tier`,
  `business_priority`
- `estimated_budget`, `approved_budget`, `budget_spent`, `actual_cost`, and
  `currency` (defaults to `USD`; reads `currency`, `estimated_budget_currency`,
  or `budget_currency` from run data)
- `percent_complete`, `target_start_date`, `target_end_date`, `actual_end_date`
- `current_task` — latest open, review, or owned task title for the run
- `date_targets` — active date targets with key, due time, and status
- `created_at`, `completed_at`

The summary contains:

- `project_count`
- `by_status` and `by_tier` counts
- `budgets` grouped by currency with totals for estimated, approved, spent, and
  actual cost, plus `actual_vs_estimated` and `actual_vs_approved` variances

The endpoint is tenant-scoped to the current user. Runs from other tenants are
never returned.

---

## Calendar range and due-soon reminders

`GET /api/v1/date-targets` accepts optional `from_date` and `to_date` ISO 8601
parameters. Both bounds are inclusive on `target_datetime`. A malformed date or
a range where `from_date` is after `to_date` returns HTTP 400. Use this to render
a day, week, or month calendar from date targets.

A scheduler job named `date_target_due_soon_monitor` runs every 15 minutes. It
calls `check_due_soon_date_targets` for all active pending targets due within
the next 24 hours. For each target it:

1. Finds active recipients: the user who triggered the run, the workflow owner
   and creator, and active admins in the run's tenant.
2. Creates an in-app `Notification` with type `date_target_due_soon`,
   `related_entity_type="date_target"`, and `related_entity_id` set to the
   target ID.
3. Stores `custom_data.due_soon_notified_at` on the target so the reminder is
   sent only once.

Breached targets are still handled separately by the existing
`date_target_breach_monitor` job.

---

## Related documentation

- [Project Intake and Management Package](../project-intake-package.md)
- [Task System and Portal](../task-system.md)
- [Workflow Engine and Executors](../workflow-engine.md)
