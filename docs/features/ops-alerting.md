# Operational Alerting

Admins get an alert when an outgoing webhook reaches dead-letter or when a
scheduled job fails before it can start a run.

## What triggers an alert

- **Dead-letter webhook**: an outgoing delivery attempt fails with
  `will_retry = false`, and no earlier final failure exists for the same
  idempotency key. Interim retryable attempts and successful retries do not
  alert. A later failure for the same idempotency key (for example a failed
  manual replay) does not alert again.
- **Failed scheduled job**: the scheduler cannot find the schedule, the
  workflow is missing or inactive, or triggering the scheduled run raises an
  error. A workflow run that starts and fails later is covered by the normal
  `workflow_failed` alert.

## Where alerts go

Each alert does two things:

1. Creates an in-app notification for every active admin of the tenant
   (`type = webhook_dead_letter` or `schedule_failed`).
2. Sends an external notification through configured channels (email, Slack,
   Teams, signed webhook), using the notification routing for those types.

Both types route to email, Slack, Teams and webhook by default. You can change
this in Admin → Notifications → routing.

## Loop protection

External alert deliveries carry `_skip_dead_letter_alert = true` in their
context, so a failed alert webhook does not trigger another dead-letter alert.
Slack and Teams delivery logs are skipped for dead-letter alerts for the same
reason.

## Code

- `app/services/ops_alert_service.py`: `alert_webhook_dead_letter` and
  `alert_schedule_failed`.
- `app/services/webhook_log_service.py`: triggers the alert after a final
  failed outgoing log row is stored.
- `app/services/scheduler.py`: alerts from `_run_scheduled_workflow` on missing
  schedule, missing/inactive workflow and trigger exceptions.
