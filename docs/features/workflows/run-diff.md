# Run Diff

Compare two runs of the same workflow to see what changed between them. Use it
to debug a failing rerun against a successful run, or to check a replay.

## Where to find it

Open a run in the run monitor. The **Compare with another run** card is below
the action bar and shortcuts hint.

1. Enter the ID of the other run.
2. Click **Compare**.

The panel shows the difference for:

- run status, duration and error message;
- run input data and output data, by key and nested path;
- each step instance: status, duration, route taken and error message;
- step input and output data, with added, removed and changed keys;
- steps that exist only in one of the two runs.

Steps are paired by their step ID, or by position when the step ID is missing.
The summary line says how many steps changed, or that no differences were
found.

## API

`GET /runs/{run_id}/diff/{other_run_id}`

Both runs must belong to the current tenant, the same workflow, and a workflow
the user can access.

- `404` if one run does not exist or is outside the current tenant.
- `403` if the user cannot access the run's workflow.
- `400` if the runs belong to different workflows or to deleted workflows.

The response contains:

- `run_a` and `run_b`: run summary data (`run_a` is `run_id`, `run_b` is
  `other_run_id`);
- `input_changes` and `output_changes`: lists of `{path, kind, before, after}`;
- `steps`: per-step comparison rows with `status_a`/`status_b`,
  `duration_a`/`duration_b`, `route_a`/`route_b`, `error_a`/`error_b`,
  `input_changes`, `output_changes`, `changed` and `only_in` (`"a"`, `"b"` or
  `null`);
- `summary`: flags such as `identical`, `status_changed`, `steps_changed`,
  `steps_only_a` and `steps_only_b`.
