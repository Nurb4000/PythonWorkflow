# Monitoring and Logs

**Version:** 1.0+  
**Last Updated:** 2026-08-25

---

## Overview

Monitor system health, workflow execution, and application performance. View logs in real-time or export for analysis.

### Access
- **Admin Dashboard:** `/admin` → System Logs card
- **CLI:** `docker compose logs` commands
- **API:** `/admin/logs` endpoint

---

## Log Levels

| Level | Description | Example |
|-------|-------------|---------|
| **DEBUG** | Detailed diagnostic information | SQL queries, variable values |
| **INFO** | General informational messages | Workflow started, user logged in |
| **WARNING** | Potential issues | Slow queries, deprecated features |
| **ERROR** | Error conditions | Failed API calls, exceptions |
| **CRITICAL** | System failures | Database connection lost |

### Configure Logging

Set these environment variables (see `.env.example`):

| Variable | Default | Values |
|----------|---------|--------|
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FORMAT` | `text` | `text`, `json` |

The backend writes log records to **stdout** at `LOG_LEVEL` (JSON lines when
`LOG_FORMAT=json`). Docker and your platform collect stdout, so logs survive a
container restart. Invalid `LOG_LEVEL`/`LOG_FORMAT` values are rejected at startup.

---

## Viewing Logs

### Admin Dashboard

1. Navigate to **Admin Dashboard**
2. Scroll to **System Logs** card
3. Click **View Logs**
4. Filter by:
   - **Level:** Error, Warning, Info, etc.
   - **Search term:** Keyword in log messages
   - **Time range:** Last hour, day, week

### CLI (Docker)

```bash
# All logs
docker compose logs

# Backend only
docker compose logs backend

# Frontend only
docker compose logs frontend

# PostgreSQL only
docker compose logs postgres

# Follow logs in real-time
docker compose logs -f

# Last N lines
docker compose logs --tail 100

# Specific time range
docker compose logs --since "2026-08-25T10:00:00" --until "2026-08-25T12:00:00"
```

### API Endpoint

```http
GET /admin/logs?level=error&search=workflow&limit=100
```

**Response:**
```json
{
  "logs": [
    {
      "timestamp": "2026-08-25T10:30:00Z",
      "level": "ERROR",
      "logger": "app.services.workflow_engine",
      "message": "Workflow execution failed: step 5 timeout"
    }
  ],
  "total": 42,
  "page": 1
}
```

---

## Log Export

### Export to File

```bash
docker compose logs --tail 1000 > logs_$(date +%Y%m%d).txt
```

### Export via API

```http
GET /admin/logs/export?format=csv&level=error&since=2026-08-25
```

**Formats:** `json`, `csv`, `text`

---

## Monitoring Workflow Executions

### Run Inspector

View detailed execution information for any workflow run:

1. Open workflow → **Runs** tab
2. Click run ID
3. See:
   - **Timeline:** Step execution order and duration
   - **Input/Output:** Data at each step
   - **Errors:** Failure details with stack traces
   - **Metadata:** Start/end times, user, tags

### My Failures Run Inbox

Open **My Failures** (`/my-failures`) to review failed runs you can access in
your active tenant. Select one or more rows and click **Retry selected**, or
click **Retry** on a row. Retry starts a new run with the original input; the
original failed run stays in the list. Runs with a missing or inactive workflow
cannot be retried. The result panel shows each new run ID and any runs that
could not be retried.

**API:** `GET /portal/failed-runs` lists accessible failed runs.
`POST /portal/failed-runs/retry` with `{"run_ids": [1, 2]}` retries up to 100
runs and returns `retried` and `failed` results.

Admins can also use **Admin → Runs** (`/admin/runs`) to bulk-cancel active runs
or bulk-retry failed runs in the active tenant. Tick rows (or the header
checkbox for all rows in the current view) and use **Cancel selected** or
**Retry selected**. The page shows partial results and links to new runs. The
admin APIs are `POST /bulk/runs/cancel` and `POST /bulk/runs/retry`, each with
`{"run_ids": [...]}` and at most 100 IDs.

### Run Notifications

Failed and timed-out runs create an unread `workflow_failed` notification in
the navbar bell and the Notifications inbox (`/notifications`). The
notification goes to the user who triggered the run, the workflow owner and
creator, and active admins of the run's tenant. It links to the run through
`related_entity_type = "workflow_run"` and `related_entity_id = run.id`. The
bell polls for unread notifications every 20 seconds and shows a browser
notification when the browser has granted permission. The same bell also shows
task assignment, task reminder and task escalation notifications.

### Partial Replay (Retry Failed Step)

A failed run can be retried from its failed step instead of re-running the whole
workflow from the start:

1. Open the failed run in the **Run Monitor** (`/runs/{id}`).
2. Click **Retry failed step** (or **Retry step** on a failed row in the step
   list).
3. Fix the cause first (for example the step definition or an external system).

Behavior:

- Completed steps keep their state and outputs and are **not executed again**.
  The failed step is reset to pending and the run continues from it with the
  accumulated context (linear and graph workflows).
- Steps that were skipped only because the failure stopped the run are reset
  too. Explicitly skipped steps (disabled steps, on-failure handlers) stay
  skipped.
- The run keeps the same run ID. A fresh timeout clock starts, and each replay
  is recorded under `custom_data.replays` (step, user, time).
- Only runs in status `failed` can be replayed, and only while no step is still
  running. Other statuses return HTTP 400.
- If a completed step's side effect was actually undone by SAGA compensation,
  partial replay is refused: use **Re-run with same input** instead.
- Permission: the caller needs access to the run's workflow.

**API:** `POST /runs/{run_id}/replay` with an optional JSON body
`{"step_id": <workflow step id>}`. Without `step_id`, the first failed step is
used. Returns the updated run (status `pending`, then `running`).

### Manual Intervention (Pause, Skip, Force-Complete)

Administrators and developers can change a run while it is in progress:

- **Pause:** click **Pause Run** on a `pending` or `running` run. The request is
  applied at the next step boundary: a step that is already running finishes
  first, then the run moves to status `paused`. Steps that are not reached stay
  `pending`. Use **Cancel Run** to stop a paused run for good.
- **Resume:** click **Resume Run** on a paused run. The engine continues from the
  first non-completed step. Completed and skipped steps are not run again. Time
  spent paused does not count toward the run timeout.
- **Skip step:** while the run is `paused`, click **Skip step** on a `pending`
  row in the step list. The step is marked `skipped` (skip reason
  `manual_skip`) and is not executed. The jump to the next step happens on
  resume.
- **Force-complete step:** click **Force complete** on a `pending` or `failed`
  row. You can enter optional JSON output data. The step is marked `completed`
  with that output and its output is merged into the run context.
  - On a `paused` run the run stays `paused`; resume it when all changes are done.
  - On a `failed` run the forced step becomes `completed` and the run restarts
    automatically from its remaining failed steps (same state reset and SAGA
    compensation guard as partial replay).

Rules and limits:

- Pause applies only to runs in status `pending` or `running`.
- Skip applies only to `pending` steps of a `paused` run. Completed, failed or
  running steps cannot be skipped.
- Force-complete applies to `pending` or `failed` steps of a `paused` or
  `failed` run. It is refused for runs in another status (pause the run first)
  and for failed runs whose completed steps were undone by SAGA compensation.
- Every action is recorded in `custom_data.interventions` (type, step id, user,
  time; output keys for force-complete) next to the T4.1 replay log.
- Permission: the caller needs access to the run's workflow.

**API:**

- `POST /runs/{run_id}/pause`
- `POST /runs/{run_id}/resume`
- `POST /runs/{run_id}/steps/{step_id}/skip`
- `POST /runs/{run_id}/steps/{step_id}/force-complete` with an optional JSON body
  `{"output_data": {...}}`

Invalid state or target returns HTTP 400; unknown runs return 404; no workflow
access returns 403.

### Run Statistics

Track workflow performance over time:

- **Success rate:** % of runs completing without errors
- **Average duration:** Time from start to finish
- **Failure patterns:** Common error types and frequencies
- **Peak usage:** When workflows run most often

**View:** Admin Dashboard → Workflow Statistics card

---

## Alerting

### Email Alerts

Configure admin notifications for:
- Workflow failures
- Schedule execution errors
- System errors (500s)

**Setup:** Admin → Settings → Email Configuration

In-app failed-run notifications use the navbar bell even when email is not
configured. External email, Slack, Teams and webhook delivery is configured
separately. See [Chat Notifications](chat-notifications.md).

### Webhook Alerts

Send alerts to external systems (Slack, PagerDuty, etc.):

1. Create workflow with webhook step
2. Configure webhook URL
3. Trigger on specific events

**Example:** Slack integration via webhook URL.

---

## Performance Monitoring

### Workflow Run Traces (OpenTelemetry)

Run and step traces are optional. Set `OTEL_TRACING_ENABLED=true` to emit a
`workflow.run` span for each run execution and a `workflow.step` child span for
each step attempt. Spans include the run ID, workflow ID/name, tenant ID, step
ID, step type, title, attempt number and final status. Failed steps record the
exception and an error status.

| Variable | Default | Description |
|----------|---------|-------------|
| `OTEL_TRACING_ENABLED` | `false` | Turn on OpenTelemetry run/step spans |
| `OTEL_SERVICE_NAME` | `instant-workflow` | `service.name` resource attribute |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | OTLP/HTTP trace endpoint, for example `http://otel-collector:4318/v1/traces`. When empty, spans print to stdout |

Per-step metrics are always recorded in `GET /metrics`:

- `workflow_steps_total{step_type,status}`: completed, failed, paused and other
  step outcomes.
- `workflow_step_duration_seconds{step_type,status}`: step duration histogram
  (`_bucket`, `_sum`, `_count`) in seconds.

### Database Queries

Monitor slow queries:

```sql
-- Find queries taking >1 second
SELECT query, calls, mean_exec_time
FROM pg_stat_statements
WHERE mean_exec_time > 1000
ORDER BY mean_exec_time DESC;
```

**View in:** Admin Dashboard → Database Stats (if enabled)

### API Response Times

Track endpoint performance:

```bash
# Measure response time for API endpoint
time curl -s http://localhost:6000/api/workflows
```

**View in:** Admin Dashboard → API Stats (if enabled)

### Resource Usage

Monitor container resource consumption:

```bash
docker stats
```

**Key metrics:**
- CPU usage (%)
- Memory usage (MB)
- Network I/O (KB/s)
- Block I/O (KB/s)

---

## Log Storage and Rotation

- **Production logs:** written to stdout and collected by the Docker log driver (or
  your platform's log collector). Configure rotation on the Docker daemon, e.g. in
  `/etc/docker/daemon.json`:

  ```json
  {
    "log-driver": "json-file",
    "log-opts": { "max-size": "50m", "max-file": "5" }
  }
  ```

- **In-memory viewer (`/admin/logs`, `source=app`):** keeps the last 10,000 log lines
  **per process** for quick troubleshooting. It is lost on restart and is not shared
  between workers; use it for development and short-lived debugging, not as a log
  archive.

---

## Troubleshooting with Logs

### Workflow Fails to Execute

**Check logs for:**
- Step execution errors
- Timeout exceptions
- Permission denied messages

**Example:**
```
ERROR app.services.workflow_engine - Step 5 failed: HTTP 500 from external API
```

### Slow Performance

**Check logs for:**
- Long-running queries
- Timeout warnings
- Resource exhaustion

**Example:**
```
WARNING app.services.database - Query took 5.2s: SELECT * FROM large_table
```

### Authentication Issues

**Check logs for:**
- LDAP bind failures
- Invalid credentials
- Token expiration

**Example:**
```
ERROR app.api.auth - LDAP bind failed: invalid credentials for cn=admin,dc=example,dc=com
```

---

## Related Documentation

- [Backup Procedures](./backups.md)
- [Scheduler Configuration](./scheduler.md)
- [Production Deployment](../deployment/production.md)
- [Webhook Operations](./webhook-operations.md)
