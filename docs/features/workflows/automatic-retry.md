# Automatic Run Retry

A workflow can automatically start a new run when a run fails or times out.
Each retry uses the original input of the first run in the retry chain.
Step outputs merged into the failed run's input are not copied into the retry.

## Configure

Open the workflow detail page. Developer and admin users see the **Automatic
retry** card with:

- **Max automatic retries**: number of retries after the first failed run
  (0 disables it, maximum 10);
- **Delay before retry (seconds)**: base delay (0 to 86400);
- **Backoff multiplier**: multiplier for each later retry (1 to 10, default 1).

The policy is saved in `workflow.config.retry_policy`. Existing runs keep the
policy that was active when they were created, so changing the setting does not
affect runs that already started.

## How it works

- A failed or timed-out run schedules one new `pending` run with
  `triggered_by = auto_retry:<attempt>`.
- The new run has `available_at = now + delay`. The run queue worker skips
  pending runs until that time. With a backoff multiplier above 1, each retry
  waits longer: `delay * multiplier^(attempt - 1)`.
- The retry budget stops when `max_retries` retries were scheduled. A failed
  retry also schedules the next retry until the budget is used up.
- The original input is saved in `custom_data.original_input_data` when a run
  starts. Each retry copies that input and keeps the same snapshot, so later
  retries also start from the first run's input.
- Retry metadata is stored in the failed run's `custom_data`: `retry_policy`,
  `auto_retry_attempt`, `retry_of_run_id`, `original_run_id`,
  `original_input_data` and `retry_scheduled_run_id`.
- Steps with their own `on_failure_target_step_id` handle the failure and do not
  fail the run, so they do not schedule a run retry.
- Retries of deleted or inactive workflows are skipped.

## Per-run override

`POST /workflows/{workflow_id}/run` accepts an optional `retry_policy` object
with the same fields (`max_retries`, `delay_seconds`, `backoff_multiplier`,
optional `enabled`). It overrides the workflow policy for that run.

## Queue behavior

The worker only claims pending runs where `available_at` is empty or in the
past. The startup orphan sweep also leaves delayed retry runs alone until their
`available_at` time.
