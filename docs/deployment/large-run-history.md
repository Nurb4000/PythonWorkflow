# Large Run History: Retention, Archive and Partitioning

**Last Updated:** 2027-01-02

**Status:** Design only. No archive job or partitioning migration is included
yet. The current supported control is retention (`RUN_HISTORY_RETENTION_DAYS`).

---

## Current behavior

- `workflow_runs` and `step_instances` keep all run history until the daily
  retention job (`run_history_retention`, 02:00 in `SCHEDULER_TIMEZONE`).
- `RUN_HISTORY_RETENTION_DAYS` (default 90) prunes old runs and their steps,
  tasks, email-trigger logs and form submissions (`app/services/run_retention_service.py`).
  Deletion is row by row through the ORM/service, which is simple and safe for
  small and medium installs.
- Indexes exist for common filters: `(tenant_id, status)`, `(tenant_id, created_at)`,
  `workflow_id`, and the queue index `(status, created_at)` on `workflow_runs`.
- For very large history, row-by-row DELETE and a single large table become slow
  and cause vacuum work. Two options fit different needs.

## Option A: Archive old rows (recommended first step)

Keep the live tables small for the UI and queue, and keep old runs in separate
archive tables for audit or reporting.

Design:

1. Add migrations for `workflow_runs_archive` and `step_instances_archive` with
   the same columns as the live tables (no foreign keys, so inserts are cheap).
   Add `archived_at TIMESTAMPTZ DEFAULT now()`.
2. A scheduled job (for example after the daily retention job) moves terminal
   runs older than `RUN_ARCHIVE_AFTER_DAYS` in batches (for example 1,000 rows):

   ```sql
   WITH moved AS (
       DELETE FROM workflow_runs
       WHERE id IN (
           SELECT id FROM workflow_runs
           WHERE status IN ('completed', 'failed', 'cancelled', 'timeout')
             AND completed_at < now() - make_interval(days => :archive_days)
           ORDER BY id
           LIMIT :batch_size
       )
       RETURNING *
   )
   INSERT INTO workflow_runs_archive SELECT * FROM moved;
   ```

   Move matching `step_instances` first or in the same transaction by
   `workflow_run_id`, before deleting the run rows. Related rows (tasks, form
   submissions) must either move too or be deleted by retention.
3. Do not let the archive job touch `pending`, `running` or `waiting` runs.
4. Archive rows are not shown in the normal UI. Add an admin export/read path
   only if needed. The existing retention job can still prune the archive after
   a longer period (for example 2 years).
5. Run the job as a single owner (scheduler role) and batch commits to avoid
   long locks and large transactions.

Cost: two new tables, one service/job, tests, and a documented admin query or
export. Low risk to existing UI and foreign keys.

## Option B: PostgreSQL declarative partitioning

Split `workflow_runs` (and `step_instances`) into monthly range partitions by
`created_at`. Retention then becomes `DETACH` + `DROP TABLE` of old partitions,
which is fast and avoids row-by-row DELETE.

This is a larger change and has schema blockers to solve first:

- A partitioned table needs the partition key (`created_at`) in its primary
  key and every unique constraint: `PRIMARY KEY (id, created_at)`.
- Foreign keys from other tables to `workflow_runs(id)` (for example
  `step_instances`, `tasks`, `form_submissions`, `email_trigger_logs`) need
  `created_at` in the referenced key or must be dropped and enforced in the
  application. PostgreSQL 15 does not let a child reference only `id` on a
  table partitioned by `created_at`.
- `step_instances` has no `created_at` column today; add one (default `now()`)
  or partition it by `workflow_run_id` hash/range instead, which does not give
  date-based partition drops.
- Queries that filter by `id` only (`GET /runs/{id}`) scan fewer partitions when
  `created_at` is included, or need per-partition indexes. The app must be
  checked for every run/step query.
- Sequence-generated `id` values stay globally unique if all partitions share
  one sequence, but the composite primary key changes ORM assumptions and
  `ON CONFLICT (id)` usage.
- Alembic must create the partitioned parent and initial partitions, create
  new partitions ahead of time (a scheduled job), and attach a default
  partition or fail inserts when a partition is missing.

Recommended partition plan if Option B is chosen:

1. Add `created_at` to `step_instances` (if missing) and audit all foreign keys
   to `workflow_runs` and `step_instances`.
2. Create new partitioned tables and copy existing rows with the schema-change
   migration done in a maintenance window; or do a blue/green table swap.
3. Create monthly partitions for the retention window plus two months ahead.
4. Replace the daily row-delete retention job with a partition maintenance job
   that creates future partitions and drops partitions older than
   `RUN_HISTORY_RETENTION_DAYS`.
5. Keep an archive table for partitions dropped early if audit needs them.

Cost: migration and query audit across the engine, API, reports and tests.
Do this only when measurements show the live tables are too large for retention
and indexes.

## Decision guide

| Situation | Action |
|-----------|--------|
| History fits in a few million rows, retention delete finishes quickly | Keep current retention; tune `RUN_HISTORY_RETENTION_DAYS` |
| History grows fast, audit needs old runs, live queries slow | Implement Option A (archive tables + batch job) |
| Very high daily run volume (millions/day) or DELETE/vacuum is the bottleneck | Plan Option B (native partitions) with the schema work above |

Measure first: table and index sizes (`pg_total_relation_size`), retention job
duration from logs, and slow query logs. Load test results are in
[Load Testing and Sizing](load-testing.md).
