# Scheduled Exports

**Version:** 1.0+  
**Last Updated:** 2026-12-28

---

## Overview

A **scheduled report delivery** runs a saved report definition on a cron
schedule, writes the result to disk, and emails it to a list of recipients.
Each report definition has at most one schedule (create/update are upsert-style).

Scheduling has an admin API and an admin screen at
`/admin/scheduled-reports` (Admin > Scheduled Reports). The screen lists
schedules, creates or updates and deletes them, runs a schedule now, and shows
run history.

Note: the scheduled-report router is mounted at the API root, so its backend
paths are `/scheduled` and `/{report_id}/...` (public `/api/scheduled`, etc.). All endpoints are admin-only and return 404 when a
report or its schedule does not exist.

---

## Configuration

### Create or Replace a Schedule

```http
POST /api/{report_id}/schedule
Content-Type: application/json

{
  "name": "Weekly server report",
  "cron_expression": "0 9 * * 1",
  "timezone": "UTC",
  "format": "csv",
  "recipients": "ops@example.com, boss@example.com",
  "subject_template": "{report_name} - {date}",
  "body_template": "Please find attached the {report_name} report for {period_start} to {period_end}.",
  "include_attachment": true,
  "enabled": true
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `cron_expression` | yes | 5-field cron `minute hour day-of-month month day-of-week` |
| `recipients` | yes | Comma-separated email addresses (empty is rejected with 400) |
| `format` | no | `csv` (default), `json`, or `excel`. `excel` is accepted but written as CSV because no xlsx library is installed |
| `timezone` | no | Schedule timezone, default `UTC` |
| `subject_template` | no | Default `{report_name} - {date}` |
| `body_template` | no | Plain-text email body; a short default is used when empty |
| `include_attachment` | no | Attach the generated file when rows exist (default `true`) |
| `enabled` | no | Register the cron job (default `true`) |
| `name` | no | Label for the schedule |

Posting again for the same report updates the existing schedule.

### Update a Schedule

```http
PUT /api/{report_id}/schedule
Content-Type: application/json

{"cron_expression": "30 8 * * 1-5", "enabled": false}
```

Only supplied fields change. An invalid cron expression, unsupported format or
empty recipients returns HTTP 400.

### Delete a Schedule

```http
DELETE /api/{report_id}/schedule
```

Removes the schedule and its scheduler job.

---

## Cron Expressions

Standard 5-field cron format:

```
┌───────────── minute (0 - 59)
│ ┌───────────── hour (0 - 23)
│ │ ┌───────────── day of month (1 - 31)
│ │ │ ┌───────────── month (1 - 12)
│ │ │ │ ┌───────────── day of week (0 - 7, Sunday = 0 or 7)
│ │ │ │ │
* * * * *
```

| Expression | Description |
|------------|-------------|
| `0 9 * * *` | Daily at 9:00 AM |
| `0 9 * * 1` | Mondays at 9:00 AM |
| `0 9 1 * *` | First of month at 9:00 AM |
| `*/30 * * * *` | Every 30 minutes |
| `0 0 * * 0` | Sundays at midnight |
| `0 8,17 * * 1-5` | Weekdays at 8 AM and 5 PM |

A value with any field count other than 5 is rejected with HTTP 400.

---

## Delivery

On each run (scheduled or manual) the server:

1. Executes the report definition's SQL VIEW query (`report_definitions`).
2. Writes the result to `exports/reports/` under `DATA_DIR` (default
   `backend_data`) as `<report name>_<UTC timestamp>.csv` or `.json`.
3. Emails the recipients through the configured SMTP settings:
   - With `include_attachment: true` and non-empty rows: attaches the file
     (`text/csv`) and adds a short HTML preview.
   - Otherwise: sends a plain-text email.
4. Stores a run row (`scheduled_report_runs`) with `status`
   (`success`/`failed`), `rows_exported`, `email_sent`, `error`, `output_path`,
   `triggered_by` (`schedule`/`manual`) and timing, and updates the schedule's
   `last_run_at` / `last_status`.

Template variables available in subject/body:
`{report_name}`, `{date}`, `{period_start}`, `{period_end}`, `{record_count}`.
`period_start` and `period_end` currently both resolve to the run date.

### Run Now (test)

```http
POST /api/{report_id}/run-now
```

Runs the schedule's delivery immediately with `triggered_by: "manual"` and
returns the serialized run (including `output_path` and any error).

### Files and Retention

Exported files stay under `<DATA_DIR>/exports/reports/`. The helper
`scheduled_report_service.cleanup_old_exports()` removes files older than
`scheduled_export_retention_days` (default 30), but it is **not yet wired to a
scheduler job** — prune the directory yourself or call the helper from a
maintenance task. There is no download endpoint yet; the run history screen
shows `output_path` of the file on the server.

---

## Monitoring

### Schedule Status

```http
GET /api/scheduled
```

Returns every schedule with `enabled`, `last_run_at`, `last_status` and
`next_run_at` (from the scheduler job, when registered).

### Run History

```http
GET /api/{report_id}/history?page=1&page_size=50
```

Paginated newest-first run rows (`page_size` 1–200, max 200).

### Logs

```bash
docker compose logs backend | grep "Scheduled report"
```

No dedicated failure-alert settings exist; failures are recorded on the run row
(`status: failed`, `error`) and `last_status` of the schedule.

---

## Troubleshooting

### Export Not Running

- Check the schedule is `enabled: true` and the cron has 5 fields.
- Confirm the scheduler registered the job (`next_run_at` is not null after
  create/update; the job id is `scheduled_report_<schedule id>`).
- Use **Run Now** to test immediately.

### Email Not Delivered

- Check SMTP settings in **Admin → Settings → Email**.
- Verify recipient addresses are comma-separated and non-empty.
- Inspect the run row: `email_sent` shows whether the send succeeded.

### Empty Export or Failed Run

- Run the report manually via `POST /api/reports/{report_id}/execute` to verify
  the SQL VIEW and report filters.
- See `error` on the run row (for example an invalid view or column).

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/scheduled` | List scheduled exports |
| `POST` | `/{report_id}/schedule` | Create or replace the report's schedule |
| `PUT` | `/{report_id}/schedule` | Update the schedule |
| `DELETE` | `/{report_id}/schedule` | Delete the schedule |
| `POST` | `/{report_id}/run-now` | Run the schedule immediately |
| `GET` | `/{report_id}/history` | View paginated run history |

---

## Related Documentation

- [Reporting Overview](./overview.md)
- [Backup Procedures](../../administration/backups.md)
- [Monitoring and Logs](../../administration/monitoring.md)
