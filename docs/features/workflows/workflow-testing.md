# Workflow Debug Mode and Test Cases

Designers can debug a saved workflow step by step and save sample-data test
cases as regression checks. Both features use the same simulated step outputs
as the dry run: they never send email, call APIs, write query results or create
tasks or run rows.

## Dry Run and Human Pauses

The dry run (`POST /workflows/{workflow_id}/dry-run`) returns `pause_steps`: the
enabled `human_task` and `approval` steps where the real run would wait for a
person. Each step report has `pauses_for_human` and the response warnings list
the wait steps. Debug sessions also return `pause_steps` and mark each simulated
step with `pauses_for_human`. The workflow detail dry-run table shows the pause
steps above the step list and marks the pause rows.

## Debug Mode

A debug session stores a cursor, pinned input, simulated step reports and the
context after each step in the `workflow_debug_sessions` table. Session state
is in the database, so any API worker can serve the next step.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/workflows/{workflow_id}/debug/sessions` | Start a session |
| `GET` | `/workflows/{workflow_id}/debug/sessions/{session_id}` | Read session state |
| `POST` | `/workflows/{workflow_id}/debug/sessions/{session_id}/step` | Run one step |
| `POST` | `/workflows/{workflow_id}/debug/sessions/{session_id}/continue` | Run until the next breakpoint or the end |
| `POST` | `/workflows/{workflow_id}/debug/sessions/{session_id}/stop` | Stop the session |

Start body fields:

- `input_data`: pinned input object (also the initial context).
- `start_step_id`: optional step id to start from. Linear workflows skip earlier
  steps; graph workflows walk from this step.
- `breakpoints_before`: step ids where `continue` pauses before running the step.
- `breakpoints_after`: step ids where `continue` pauses after running the step.

`step` accepts an optional `context_patch` object. Its keys are merged into the
context before the next step runs (pin or override values while debugging).

The session response includes `status` (`paused`, `completed` or `stopped`),
`context`, `last_step`, `next_step_id`, `next_step_title`, `completed_steps`,
`total_steps`, `steps` (each with simulated output, route taken and a context
snapshot), `errors` and `warnings`. The designer's **Debug & Test** button opens
this panel with input, start step, before/after breakpoint checkboxes and Step,
Continue and Stop controls.

## Test Cases

A test case stores a sample input set and expected output keys for one saved
workflow in the `workflow_test_cases` table.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/workflows/{workflow_id}/test-cases` | List test cases |
| `POST` | `/workflows/{workflow_id}/test-cases` | Create a test case |
| `PUT` | `/workflows/{workflow_id}/test-cases/{case_id}` | Update a test case |
| `DELETE` | `/workflows/{workflow_id}/test-cases/{case_id}` | Delete a test case |
| `POST` | `/workflows/{workflow_id}/test-cases/{case_id}/run` | Run one test case |
| `POST` | `/workflows/{workflow_id}/test-cases/run` | Run all enabled test cases |

Fields: `name` (required), `description`, `input_data`, `expected_output` and
`enabled`. A run is valid (`passed: true`) when the dry-run simulation reports
no errors and every expected output key matches the final context. Object
expectations are matched as a recursive subset, so `{"delivered": true}` passes
when the final context has that key and value in addition to other keys.

Each run stores `last_run_at`, `last_run_passed` and `last_run_result` on the
case. Run-all skips disabled cases and returns `total`, `run`, `passed`,
`failed`, `skipped` and per-case `results` with errors, mismatches, final
context and step summaries. The designer panel shows the pass/fail badge, edits
cases, runs single cases or all cases, and shows mismatch errors.

## Migrations

Migration `b9c0d1e2f3a4` creates `workflow_test_cases` and
`workflow_debug_sessions`. Both tables use `workflow_id` with cascade delete.
