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
