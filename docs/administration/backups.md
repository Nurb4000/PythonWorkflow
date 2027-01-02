# Backup Procedures

**Version:** 1.0+
**Last Updated:** 2026-12-28

---

## Overview

Back up the database, uploaded files and configuration so the platform can be
recovered after data loss, a failed upgrade or a host failure. PostgreSQL and
runtime files live in named Docker volumes.

Two helper scripts implement this procedure:

- `scripts/backup.sh` creates a verified, timestamped backup and prunes old backups (retention).
- `scripts/restore.sh` verifies a backup and restores the database and uploaded files.
- `scripts/restore_drill.sh` proves a backup restores into a scratch database and temporary directory. It does not change live data.
- `scripts/scheduled_restore_drill.sh` runs that drill against the newest backup, so a cron/systemd timer can schedule it.

The scripts need `bash`, Docker Compose, `tar`, `gzip` and `sha256sum` on the host.
They work inside the Docker stack, so no database-client package is needed on the host.

### What to Back Up

| Component | Location | Included by script |
|-----------|----------|--------------------|
| **Database** | PostgreSQL (`postgres_data` volume) | Yes: `database.sql.gz` |
| **Uploads and branding** | `/app/uploads` (`uploads_data` volume): form uploads, task attachments, branding logo | Yes: `uploads.tar.gz` |
| **Scheduler and generated data** | `/app/backend_data` (`backend_data` volume): scheduler job store, scheduled report exports, email attachments | Yes: `backend_data.tar.gz` |
| **Configuration** | `.env` and `docker-compose*.yml` | Yes, copied to `config/` |
| **Knowledge base** | `knowledge-base/` (bundled in the backend image) | No. Back up separately if you edit it on the host |

Frequency: run the backup daily. Run it before every upgrade or migration.

---

## Backup with the Script

### Quick Start

```bash
cd /opt/pythonworkflow
scripts/backup.sh
```

Default output (one directory per run, UTC timestamp):

```text
backups/backup_20261228_020000/
  database.sql.gz       pg_dump of the application database
  uploads.tar.gz        /app/uploads contents
  backend_data.tar.gz   /app/backend_data contents
  config/.env           environment file (mode 0600)
  config/docker-compose.yml
  config/docker-compose.prod.yml
  MANIFEST.sha256       SHA-256 checksums of the files above
```

The backup directory is created with mode `700`. The script verifies the dump
header and the archive contents before it reports success. If any step fails,
the script deletes its incomplete backup directory and exits non-zero. A broken
backup is never kept as "the latest".

> **Secrets warning:** `config/.env` is copied in plain text. The backup
> contains all application secrets, including `SECRET_KEY` and database
> passwords. The backup directory and files are readable only by their owner,
> but that is not encryption. Encrypt every copy before it leaves the host.

### Environment Variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `COMPOSE_FILES` | `-f docker-compose.yml -f docker-compose.prod.yml` | Compose files passed to `docker compose` |
| `BACKUP_DIR` | `<repo>/backups` | Directory that holds `backup_*` directories |
| `BACKUP_RETENTION_DAYS` | `30` | Delete `backup_*` directories older than this many days after a successful backup (`0` disables deletion) |
| `POSTGRES_SERVICE` | `postgres` | Compose service name for PostgreSQL |
| `BACKEND_SERVICE` | `backend` | Compose service name for the backend |
| `FRONTEND_SERVICE` | `frontend` | Compose service name for the frontend; set an empty value to skip it when the API has no bundled frontend |
| `BACKUP_ENCRYPTION` | `none` | Optional archive encryption: `none`, `age` or `openssl` |
| `BACKUP_AGE_RECIPIENT` | empty | age public key/recipient (required for `BACKUP_ENCRYPTION=age`) |
| `BACKUP_ENCRYPTION_PASSPHRASE_FILE` | empty | passphrase file on the host (required for `BACKUP_ENCRYPTION=openssl`) |
| `BACKUP_OFFSITE_TARGET` | empty | Optional off-site copy destination: rclone `remote:path` or rsync directory/`user@host:/path` |
| `BACKUP_OFFSITE_TOOL` | `auto` | `auto` (rclone for `remote:path`, else rsync), `rclone` or `rsync` |
| `BACKUP_OFFSITE_ALLOW_UNENCRYPTED` | `0` | Set to `1` to allow an unencrypted off-site copy (not recommended: `config/.env` is plain text) |

For a local development stack without the production override:

```bash
COMPOSE_FILES="-f docker-compose.yml" BACKUP_DIR=./backups scripts/backup.sh
```

For production storage outside the repository:

```bash
BACKUP_DIR=/backups BACKUP_RETENTION_DAYS=30 scripts/backup.sh
```

### Verify a Backup Without Restoring

```bash
scripts/restore.sh /backups/backup_20261228_020000 --check
```

This checks every checksum in `MANIFEST.sha256`, tests the gzip file, checks
that the dump has the PostgreSQL dump header and lists both tar archives. It
makes no changes and does not call Docker.

---

## Restore Drill with a Scratch Database

Run a restore drill on a schedule (for example monthly) and after every change to
the backup scripts. The drill needs the same host tools as `restore.sh` and the
PostgreSQL service, but it does not stop the application or change live data.

```bash
cd /opt/pythonworkflow
scripts/restore_drill.sh /backups/backup_20261228_020000
```

The drill does these steps:

1. Runs `scripts/restore.sh BACKUP_DIR --check` to verify checksums, the dump header and both archives.
2. Starts PostgreSQL if needed and creates a temporary database named `workflow_db_restore_drill_<pid>`.
3. Loads `database.sql.gz` into the temporary database with `ON_ERROR_STOP=1`.
4. Extracts `uploads.tar.gz` and `backend_data.tar.gz` into a temporary directory and counts the files.
5. Prints the `users`, `workflows` and `alembic_version` values from the restored database.
6. Drops the temporary database and removes the temporary directory, even if a step fails.

A successful drill ends with `Restore drill PASSED`. You can set `DRILL_DB_NAME`
to a different name that starts with `workflow_db_restore_drill_`. The script
does not restore configuration or overwrite `/app/uploads` and `/app/backend_data`.
Use `scripts/restore.sh --yes` for a full restore on a staging host, then complete
the Restore Verification Checklist below.

Record each drill or test restore in the Restore Test Log below.

### Scheduled Restore Drill

Schedule the drill with host cron or a systemd timer. It does not need the app
scheduler and never changes live data.

```bash
# Weekly at 03:00 on Sunday; drills the newest backup_* in /backups
0 3 * * 0 cd /opt/pythonworkflow && BACKUP_DIR=/backups scripts/scheduled_restore_drill.sh >> /var/log/pw-restore-drill.log 2>&1
```

Run it by hand with `make restore-drill-latest` or
`scripts/scheduled_restore_drill.sh BACKUP_DIR` (with `--print-latest`, it only
prints the chosen backup path). The log line `Restore drill PASSED` is the
success signal for monitoring.

---

## Scheduled Backups and Retention

### Cron

Add a daily job that runs the backup script. Retention runs automatically at the
end of each successful backup.

```bash
crontab -e

# Daily at 02:00
0 2 * * * cd /opt/pythonworkflow && BACKUP_DIR=/backups scripts/backup.sh >> /var/log/pw-backup.log 2>&1
```

The backup script and its parent directory must be readable/executable by the
cron user. That user must also be allowed to run `docker`.

### Retention

After a successful backup, `scripts/backup.sh` deletes `backup_*` directories in
`BACKUP_DIR` whose modification time is older than `BACKUP_RETENTION_DAYS`
(default 30). Set `BACKUP_RETENTION_DAYS=0` to keep every backup.

Run only the retention step (for example after changing the policy, or in a
separate cleanup job):

```bash
BACKUP_DIR=/backups BACKUP_RETENTION_DAYS=14 scripts/backup.sh --prune-only
```

Recommended policy:

- Daily backups: keep 7–30 days on the host (`BACKUP_RETENTION_DAYS=30`).
- Encrypt the backup before it leaves the host, because `config/.env` is in plain text. `scripts/backup.sh` can encrypt automatically with `age` or `openssl` and copy the result off-site with `rclone` or `rsync`. Keep the key or passphrase separate from the backup files.

Automatic encryption with `age` (replace the recipient with your public key):

```bash
BACKUP_ENCRYPTION=age BACKUP_AGE_RECIPIENT="age1..." scripts/backup.sh
```

Automatic encryption with `openssl` and a passphrase file kept outside the backup directory:

```bash
BACKUP_ENCRYPTION=openssl BACKUP_ENCRYPTION_PASSPHRASE_FILE=/etc/pw-backup.pass scripts/backup.sh
```

The encrypted archive is written next to the backup directory as
`backup_<timestamp>.tar.gz.age` (or `.enc`) and is pruned by the same retention
rule. To encrypt and copy in one run:

```bash
BACKUP_ENCRYPTION=age BACKUP_AGE_RECIPIENT="age1..." \
  BACKUP_OFFSITE_TARGET="remote:backups" BACKUP_OFFSITE_TOOL=rclone scripts/backup.sh
```

For a local or SSH copy target, use rsync (the target is treated as a directory):

```bash
BACKUP_ENCRYPTION=age BACKUP_AGE_RECIPIENT="age1..." \
  BACKUP_OFFSITE_TARGET="backup@host:/srv/backups" BACKUP_OFFSITE_TOOL=rsync scripts/backup.sh
```

Off-site copy refuses to run without encryption unless you set
`BACKUP_OFFSITE_ALLOW_UNENCRYPTED=1`. The script checks the required tool and
settings before it starts a backup. Without these variables it behaves as
before (local backup only).

Test decryption and restore on a separate host at regular intervals. Never upload an unencrypted backup directory to shared or cloud storage.

- Keep at least one encrypted copy outside the server, so a host loss does not lose every backup.

Check the backup log and exit status in monitoring:

```bash
tail -n 50 /var/log/pw-backup.log
```

---

## Restore with the Script

### Restore Steps

```bash
cd /opt/pythonworkflow

# 1. Verify the backup first (safe, read-only)
scripts/restore.sh /backups/backup_20261228_020000 --check

# 2. Restore (destructive: replaces the current database and uploaded files)
scripts/restore.sh /backups/backup_20261228_020000 --yes
```

Without `--yes`, `scripts/restore.sh` only verifies the backup and exits with
status 2. It never deletes data without the flag.

The restore script does the following, in order:

1. Verifies checksums, the dump header and both tar archives.
2. Starts PostgreSQL and waits until it is ready.
3. Stops the backend and frontend so no request writes during the restore.
4. Terminates open sessions, drops the application database and creates it again.
5. Loads `database.sql.gz` with `psql -v ON_ERROR_STOP=1`.
6. Empties `/app/uploads` and `/app/backend_data`, then extracts `uploads.tar.gz`
   and `backend_data.tar.gz` into `/app`.
7. Starts backend and frontend. The production backend runs `alembic upgrade head`
   on start, so an older backup is migrated to the current schema.
8. Waits for the backend health check and prints `users`, `workflows` and
   `alembic_version` counts.

If the restore stops with an error, fix the cause before you start the stack
manually. The database may be incomplete at that point.

### Configuration and Knowledge Base Restore

The script does not overwrite configuration. After a full host loss, copy the
configuration from the backup by hand:

```bash
cp /backups/backup_20261228_020000/config/.env /opt/pythonworkflow/.env
chmod 600 /opt/pythonworkflow/.env
cp /backups/backup_20261228_020000/config/docker-compose*.yml /opt/pythonworkflow/
```

Restore `knowledge-base/` from its own backup if you changed it on the host.
The backend image already contains the repository copy.

---

## Restore Verification Checklist

Run this checklist after every test restore and after any real recovery. Complete
it on a staging copy when possible. Write the result and the date in the log
table below.

### Before the restore

- [ ] The backup directory is named and dated as expected, and is not empty.
- [ ] `scripts/restore.sh BACKUP_DIR --check` passes without errors.
- [ ] The backup copy is stored off the host (for server-loss recovery).
- [ ] The backup is no older than the allowed recovery point (see RPO below).

### After the restore

- [ ] The restore script finished without errors and the backend is `healthy`.
- [ ] The printed `alembic_version` matches the expected application version.
- [ ] The printed `users` and `workflows` counts are plausible for the backup date.
- [ ] An administrator can log in with an existing account and password.
- [ ] The tenant list, workflows, forms and reports are visible and open correctly.
- [ ] A test workflow run starts and completes.
- [ ] The branding logo shows in the UI (restored from `/app/uploads/branding`).
- [ ] A form submission upload opens and a task attachment downloads.
- [ ] Knowledge base search returns results (or note that the KB comes from the image).
- [ ] Scheduled workflows appear in the scheduler and the job store file exists.
- [ ] A scheduled report export file from the backup is present in `backend_data`.
- [ ] Logs show no unexpected startup errors (`docker compose ... logs backend`).
- [ ] The backup and restore commands are recorded in the log table below.

### Restore Test Log

| Date | Backup used | Restored by | Result (pass/fail) | Notes |
|------|-------------|-------------|--------------------|-------|
| 2026-12-31 | `backup_*` from temporary preview stack | `scripts/restore_drill.sh` | pass | Scratch database restored, archive files extracted, scratch database dropped; live database not changed |

---

## Manual Fallback (Without the Scripts)

Use these commands only when the helper scripts cannot run. Replace the service
names and paths as needed.

### Database Dump and Restore

```bash
# Dump
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U workflow_user -d workflow_db --no-owner --no-privileges | gzip -c > workflow_db.sql.gz

# Restore (stops the app first)
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop backend frontend
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  psql -U workflow_user -d postgres -c 'DROP DATABASE IF EXISTS workflow_db;' \
  -c 'CREATE DATABASE workflow_db OWNER workflow_user;'
gunzip -c workflow_db.sql.gz | docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  psql -U workflow_user -d workflow_db -v ON_ERROR_STOP=1
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

### File Archives

```bash
# Back up /app/uploads and /app/backend_data to the current directory
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps -T --user 0:0 \
  -v "$PWD:/backup" --entrypoint tar backend -czf /backup/uploads.tar.gz -C /app uploads
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps -T --user 0:0 \
  -v "$PWD:/backup" --entrypoint tar backend -czf /backup/backend_data.tar.gz -C /app backend_data

# Restore both archives
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps -T --user 0:0 \
  -v "$PWD:/backup:ro" --entrypoint sh backend -c \
  'find /app/uploads -mindepth 1 -delete; find /app/backend_data -mindepth 1 -delete;
   tar -xzf /backup/uploads.tar.gz -C /app; tar -xzf /backup/backend_data.tar.gz -C /app'
```

---

## Storage, Retention and Disaster Recovery

### Storage

Store backups on a different disk or volume than the database when possible.
Keep at least one copy off the host (S3, Azure Blob, another server). `config/.env`
contains plain-text secrets, so encrypted storage is required for off-site copies.
Keep encryption keys apart from the backup files. An unencrypted backup must stay
on a host and volume that only trusted administrators can access.

### RTO and RPO

- **RTO (Recovery Time Objective):** restore within 4 hours.
- **RPO (Recovery Point Objective):** lose no more than 24 hours of data. This assumes the daily 02:00 backup runs and succeeds.

### Monitoring

Alert on:

- The scheduled restore drill exits non-zero or its log has no new `Restore drill PASSED` line.

- Backup script exit status is non-zero or the log has no new "Backup complete" line.
- Backup directory size is much smaller than usual, or a daily backup is missing.
- Disk usage of `BACKUP_DIR` is above 80% (`df -h /backups`).

---

## Related Documentation

- [Docker Deployment](../docker-deployment.md)
- [Production Setup](../deployment/production.md)
- [Monitoring and Logs](./monitoring.md)

---

*Next: [Monitoring and Logs](./monitoring.md)*
