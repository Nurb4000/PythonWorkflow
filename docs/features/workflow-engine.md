# Workflow Engine and Executors

The workflow engine runs a workflow graph from a start step to an end step. It
supports linear and graph execution, pauses for human tasks, retries, failure
handling, and sub-workflows.

## Core Engine

- **Visual Workflow Designer**: Drag-and-drop interface with graph-mode execution
- **Condition Routing**: Model B condition steps with per-route expressions and default targets
- **Graph Traversal**: Fan-out/fan-in graph execution with a visited set so each step runs at most once per run (DAG semantics). Branches traverse depth-first/sequentially; converging steps wait for all static predecessors before running
- **Workflow Join (M9)**: `join` nodes collect fan-in branch outputs into one aliased object (`$input.joined`) for downstream steps, with deterministic source selection by step id or `$input` key
- **State Machine**: Runs track status (pending/running/completed/failed/waiting/timeout/cancelled)
- **Resume Support**: Human-task pauses allow workflow resumption without re-execution
- **Timeout & Retries**: Configurable run timeouts and per-step retry logic
- **Failure Hooks**: HTTP callbacks on step/run failure
- **Conditional Error Handling (M6)**: `on_failure_target_step_id` routes a failed step to a handler instead of failing the run (optional `on_failure_filter`, e.g. `data['error_type'] == 'ValueError'`), and the `try_catch` node wraps a group of nested steps with a catch subgraph and local compensation
- **Async Sub-Workflow Handoff (G8)**: `sub_workflow` steps support `execution_mode: "async"` for fire-and-forget background jobs; the step returns the child run id immediately and does not wait for — or propagate — the child's outcome (sync remains the default)

## Debugging and Test Cases

Designers can step through a saved workflow with pinned input, breakpoints
before or after steps, and inspect the simulated context at each step. Saved
test cases hold input sets and expected outputs and run as regression checks.
See [workflow-testing.md](workflows/workflow-testing.md).

## Durable Run Queue and Workers

Workflow runs are stored as durable rows in `workflow_runs`. A background
worker in each backend process polls `pending` runs and claims the oldest
eligible one with `SELECT ... FOR UPDATE SKIP LOCKED` (Postgres). The claim
records `claimed_by` and `heartbeat_at` on the run row. The engine's per-run
advisory lock and atomic status claim (`pending`/`waiting` to `running`) still
prevent duplicate execution if two workers race for the same run.

- **Heartbeats**: while a run executes, the owning worker refreshes
  `heartbeat_at` every `RUN_WORKER_HEARTBEAT_SECONDS` (default 15 s). Use
  `heartbeat_at` (older than `RUN_HEARTBEAT_STALE_SECONDS`, default 120 s) to
  find runs whose worker stopped responding.
- **Startup recovery**: at startup the engine sweeps `running` runs whose
  advisory lock is free (the owner died) and marks them failed with at least
  one failed step, so they can be replayed or re-run. `pending` runs older than
  60 s are swept too.
- **Concurrency limits**: `MAX_CONCURRENT_RUNS_PER_WORKFLOW` and
  `MAX_CONCURRENT_RUNS_PER_TENANT` (default 0 = unlimited) make the worker skip
  runs whose workflow or tenant already has that many `running` runs. A
  workflow-level limit is checked per workflow id; a tenant-level limit counts
  runs with the same `tenant_id`. `RUN_WORKER_MAX_CONCURRENT` (default 4) caps
  how many runs one process executes at the same time.
- **Per-tenant run quotas**: admin-only tenant records carry optional quota
  fields (0 = no tenant-specific limit): `max_concurrent_runs` (pending + running
  runs; rejected at trigger with HTTP 429 and also enforced by the worker),
  `max_run_duration_seconds` (caps the run timeout), `max_steps_per_run`
  (rejects workflows with more steps) and `max_run_input_bytes` (rejects larger
  JSON run input). Set them with `POST /tenants` or `PUT /tenants/{id}`; the
  `/tenants` responses include all four values. A tenant
  `max_concurrent_runs` value overrides `MAX_CONCURRENT_RUNS_PER_TENANT` when
  greater than 0.
- **Graceful shutdown**: on SIGTERM or app shutdown the worker stops claiming
  new runs and `WorkflowEngine.drain_running_runs` waits up to
  `SHUTDOWN_DRAIN_TIMEOUT_SECONDS` (default 30 s). Runs still active after the
  timeout are cancelled and marked failed with "Run was interrupted by server
  shutdown", so they can be replayed after restart.
- **Worker tuning**: `RUN_QUEUE_ENABLED` (default true),
  `RUN_WORKER_POLL_SECONDS` (default 2 s).

## Executors (20 types)
| Type | Description |
|------|-------------|
| `api_call` | HTTP requests with SSRF protection |
| `database_query` | Parameterized queries (SELECT/INSERT/UPDATE/DELETE/UPSERT) |
| `email` | SMTP email with `$input.*` interpolation |
| `condition` | Branching logic with Model B routes |
| `delay` | Simple sleep-based delay |
| `form` | Pulls latest form submission data |
| `webhook` | HTTP POST/GET to external endpoints |
| `custom_code` | Sandboxed Python execution in a forked child process (restricted AST, cleared environment, audit hook, CPU/memory limits, hard timeout) |
| `calculation` | Safe expression evaluation (`data['field']`) |
| `ai_condition` | AI-generated conditions with fallback |
| `report` | Renders table/graph reports |
| `readonly_form` | Displays read-only forms |
| `programmable_delay` | SQL WAITFOR/SELECT SLEEP/cron delays |
| `cmdb_lookup` | Look up CMDB configuration items by type and field criteria |
| `cmdb_update` | Update a CMDB configuration item by ID or lookup |
| `sub_workflow` | Sub-workflow invocation — sync (call, wait, merge result) or async (fire-and-forget) |
| `loop` | Iterate a collection over a nested step |
| `transform` | Rename / map / merge / join structured data |
| `try_catch` | Try/catch boundary around nested steps with optional filtering and compensation |
| `join` | Collect and alias workflow-level fan-in branch outputs (M9) |

## Bounded graph loops

A graph route may include `max_traversals` to allow a bounded backward jump.
Use it for a rework cycle instead of duplicating steps for every cycle.

```json
{
  "routes": [
    {
      "expression": "data['acceptance_decision'] == 'Rework Required'",
      "target_step_id": 12,
      "max_traversals": 2
    }
  ],
  "default_target_step_id": 15
}
```

`max_traversals` must be a positive integer. The count is stored per run in
`run.custom_data.loop_traversals` under the source step, target step, and route
index, so it survives pauses and resumes. Each time the route matches and is
taken, the scheduler re-opens the cycle steps and runs another graph pass. When
the route reaches its limit, that route is skipped and normal route/default
evaluation continues. Routes without `max_traversals` keep their normal
behavior.

Bounded rework cycles work with human tasks and approvals: each iteration
creates a new task, the run pauses until the task is completed, and the next
pass resumes from the same route counts. A safety cap of 25 graph passes stops
a malformed workflow from looping forever. Bounded loops run in graph mode
(workflows with explicit connections/routes).

