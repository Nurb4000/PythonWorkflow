# Load Testing and Sizing

**Last Updated:** 2027-01-02

---

## Purpose

Measure real workflow run throughput and database pool use, so you can tune
`RUN_WORKER_MAX_CONCURRENT`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, worker count and
API replicas for your workload.

The script `scripts/load_test.py` uses only the public HTTP API. It logs in,
creates a small 3-step calculation workflow, triggers N runs with bounded
concurrency, waits until every run is terminal, samples `/health` for API DB
pool data, and prints one JSON summary.

## Run the test

On a running deployment:

```bash
python scripts/load_test.py \
  --base-url http://127.0.0.1:9000 \
  --username admin \
  --password '<admin-password>' \
  --runs 500 \
  --concurrency 25 \
  --poll-interval 0.5 \
  --timeout 160
```

Options:

| Option | Default | Meaning |
|--------|---------|---------|
| `--base-url` | `http://127.0.0.1:8000` | API base URL |
| `--runs` | `100` | Number of workflow runs to trigger |
| `--concurrency` | `10` | Parallel trigger requests |
| `--workflow-id` | none | Reuse an existing workflow instead of creating one |
| `--poll-interval` | `0.5` | Seconds between run-status polls |
| `--pool-interval` | `1.0` | Seconds between `/health` pool samples |
| `--timeout` | `300` | Seconds to wait for all runs to finish |

The script exits with code 1 when a trigger fails or a run does not finish in
time. Error logs from a run are visible in the worker process logs.

## Measured example (2027-01-02)

Setup: 1 API process (`PROCESS_ROLE=api`), 2 worker processes
(`PROCESS_ROLE=worker`), PostgreSQL 16 and Redis 7, all on one host, 3-step
calculation workflow. Settings: `RUN_WORKER_MAX_CONCURRENT=4` per worker,
`RUN_WORKER_POLL_SECONDS=0.2`, `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=5`.

| Test | Runs | Trigger concurrency | Result |
|------|------|---------------------|--------|
| Small | 100 | 10 | 100/100 completed, 0 errors |
| Larger | 500 | 25 | 500/500 completed, 0 errors |

Larger test summary:

- Trigger phase: 13.1 s for 500 runs (about 38 trigger requests/s), trigger
  latency p50 587 ms, max 2113 ms.
- Run phase after the last trigger: 500 runs completed in 2.05 s (about 244
  runs/s). This includes the status-poll interval (0.5 s), so the true run
  rate may be higher.
- API `/health` pool samples during the run phase: `checked_out` max 1,
  `pool_size` 10, number of samples 8. Worker pool use was not exposed through
  `/health` (only the API process has an HTTP port); total Postgres connections
  stayed below the combined 15 per-worker and 15 API connection limit.
- No background task errors in the API or either worker.

## Sizing guidance

- `DB_POOL_SIZE + DB_MAX_OVERFLOW` per process must cover the number of
  concurrent requests or runs that process handles. API trigger requests and
  worker steps each hold a database connection for part of their work.
- With separate API and worker processes, the API process only creates pending
  runs; workers claim and execute them. Do not run workflows inside API processes
  (the `PROCESS_ROLE=api` behavior). More worker replicas add run concurrency;
  more API replicas add trigger throughput.
- Put PgBouncer (`--profile pooler`, `DB_HOST=pgbouncer`) in front of PostgreSQL
  when many processes share one server's `max_connections`. Keep PgBouncer in
  session mode for asyncpg.
- Per-tenant limits (`MAX_CONCURRENT_RUNS_PER_TENANT`,
  `MAX_CONCURRENT_RUNS_PER_WORKFLOW`) bound one noisy tenant or workflow. Use
  dedicated tenant workers (`WORKER_TENANT_IDS`) for very large tenants.
- Run the test on hardware and database similar to production. Results depend
  on step type (API/email/external calls are slower than calculations), database
  latency and network.

## Notes

- The test creates a workflow and runs in the target database. Use a staging
  database, or delete the created workflow and runs after the test.
- Do not use a real admin password in shared logs. The script needs only an
  account that can create and run workflows in one tenant.
- A prior version of the load test found two real bugs, both fixed:
  calculation expressions that used a method call returned a sandbox proxy that
  could not be saved to JSON, and `PROCESS_ROLE=api` started runs inside the API
  process instead of leaving them pending for workers.
