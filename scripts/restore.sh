#!/usr/bin/env bash
# N10: Restore a backup created by scripts/backup.sh.
#
# Verifies the backup first, then replaces the database and the uploads /
# backend_data directories, restarts the application and waits for the backend
# health check. Without --yes the script only verifies the backup and exits.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/restore.sh BACKUP_DIR [--check] [--yes]

Arguments:
  BACKUP_DIR     path of a backup_* directory created by scripts/backup.sh

Options:
  --check        Only verify the backup (checksums, dump header, archives).
                 Makes no changes and does not call Docker.
  --yes, -y      Confirm the destructive restore. Without it the script
                 verifies the backup and exits with status 2.

Environment:
  COMPOSE_FILES        compose file arguments
                       (default: "-f docker-compose.yml -f docker-compose.prod.yml")
  POSTGRES_SERVICE     compose service name for PostgreSQL (default: postgres)
  BACKEND_SERVICE      compose service name for the backend (default: backend)
  FRONTEND_SERVICE     compose service name for the frontend (default: frontend;
                       set to an empty value to skip when the API is served without
                       the bundled frontend)

Restore deletes the current database and the current uploads / backend_data
contents. Complete the Restore Verification Checklist in
docs/administration/backups.md after the script finishes.
EOF
}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/.." && pwd)

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
read -r -a COMPOSE_ARGS <<< "$COMPOSE_FILES"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"
FRONTEND_SERVICE="${FRONTEND_SERVICE-frontend}"

CHECK_ONLY=0
ASSUME_YES=0
BACKUP_PATH=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --check) CHECK_ONLY=1; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    *)
      if [ -n "$BACKUP_PATH" ]; then
        echo "ERROR: only one BACKUP_DIR is allowed" >&2
        exit 2
      fi
      BACKUP_PATH="$1"
      shift
      ;;
  esac
done

if [ -z "$BACKUP_PATH" ]; then
  usage >&2
  exit 2
fi
if [ ! -d "$BACKUP_PATH" ]; then
  echo "ERROR: backup directory not found: $BACKUP_PATH" >&2
  exit 1
fi
BACKUP_PATH=$(cd "$BACKUP_PATH" && pwd)

compose() {
  docker compose "${COMPOSE_ARGS[@]}" "$@"
}

verify_backup() {
  local dir="$1" f header
  echo "Verifying backup: $dir"
  if [ ! -f "$dir/MANIFEST.sha256" ]; then
    echo "ERROR: MANIFEST.sha256 is missing" >&2
    return 1
  fi
  (cd "$dir" && sha256sum -c --quiet MANIFEST.sha256) \
    || { echo "ERROR: checksum verification failed" >&2; return 1; }
  for f in database.sql.gz uploads.tar.gz backend_data.tar.gz; do
    if [ ! -f "$dir/$f" ]; then
      echo "ERROR: required file is missing: $f" >&2
      return 1
    fi
  done
  gzip -t "$dir/database.sql.gz" \
    || { echo "ERROR: database.sql.gz is corrupt" >&2; return 1; }
  header=$(set +o pipefail; gzip -dc "$dir/database.sql.gz" | head -n 5 || true)
  case "$header" in
    *"PostgreSQL database dump"*) ;;
    *) echo "ERROR: database.sql.gz is not a pg_dump file" >&2; return 1 ;;
  esac
  tar -tzf "$dir/uploads.tar.gz" >/dev/null \
    || { echo "ERROR: uploads.tar.gz is corrupt" >&2; return 1; }
  tar -tzf "$dir/backend_data.tar.gz" >/dev/null \
    || { echo "ERROR: backend_data.tar.gz is corrupt" >&2; return 1; }
  echo "Backup verification passed."
}

verify_backup "$BACKUP_PATH"

if [ "$CHECK_ONLY" -eq 1 ]; then
  echo "Backup OK: $BACKUP_PATH"
  exit 0
fi

if [ "$ASSUME_YES" -ne 1 ]; then
  echo "ERROR: restore replaces the current database and uploaded files." >&2
  echo "Re-run with --yes to confirm." >&2
  exit 2
fi

cd "$REPO_DIR"

echo "Starting PostgreSQL service '$POSTGRES_SERVICE' if needed..."
compose up -d "$POSTGRES_SERVICE" >/dev/null

ready=0
for _ in $(seq 1 30); do
  if compose exec -T "$POSTGRES_SERVICE" sh -c \
      'pg_isready -q -U "${POSTGRES_USER:-workflow_user}" -d "${POSTGRES_DB:-workflow_db}"' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "$ready" -ne 1 ]; then
  echo "ERROR: PostgreSQL did not become ready in time" >&2
  exit 1
fi

DB_NAME=$(compose exec -T "$POSTGRES_SERVICE" sh -c 'printf "%s" "${POSTGRES_DB:-workflow_db}"')
DB_USER=$(compose exec -T "$POSTGRES_SERVICE" sh -c 'printf "%s" "${POSTGRES_USER:-workflow_user}"')
case "$DB_NAME" in ''|*[!A-Za-z0-9_]*) echo "ERROR: unsafe database name: '$DB_NAME'" >&2; exit 1 ;; esac
case "$DB_USER" in ''|*[!A-Za-z0-9_]*) echo "ERROR: unsafe database user: '$DB_USER'" >&2; exit 1 ;; esac

STOP_SERVICES=("$BACKEND_SERVICE")
if [ -n "$FRONTEND_SERVICE" ]; then
  STOP_SERVICES+=("$FRONTEND_SERVICE")
fi

echo "Stopping application services..."
compose stop "${STOP_SERVICES[@]}" >/dev/null 2>&1 || true

echo "Recreating database '$DB_NAME'..."
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d postgres -v ON_ERROR_STOP=1 -q <<SQL
SELECT pg_terminate_backend(pid)
  FROM pg_stat_activity
 WHERE datname = '$DB_NAME' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS "$DB_NAME";
CREATE DATABASE "$DB_NAME" OWNER "$DB_USER";
SQL

echo "Restoring database dump..."
gunzip -c "$BACKUP_PATH/database.sql.gz" \
  | compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -q

echo "Restoring uploads and backend_data..."
compose run --rm --no-deps -T --user 0:0 -v "$BACKUP_PATH:/backup:ro" --entrypoint sh "$BACKEND_SERVICE" \
  -c 'mkdir -p /app/uploads /app/backend_data
      find /app/uploads -mindepth 1 -delete
      find /app/backend_data -mindepth 1 -delete
      tar -xzf /backup/uploads.tar.gz -C /app
      tar -xzf /backup/backend_data.tar.gz -C /app'

echo "Starting application services..."
compose up -d "${STOP_SERVICES[@]}" >/dev/null

cid=$(compose ps -q "$BACKEND_SERVICE" | head -n 1)
status="unknown"
for _ in $(seq 1 60); do
  if [ -n "$cid" ]; then
    status=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo unknown)
  fi
  case "$status" in
    healthy|running) break ;;
  esac
  sleep 2
done
if [ "$status" = "healthy" ] || [ "$status" = "running" ]; then
  echo "Backend is $status."
else
  echo "WARN: backend did not become healthy in time (last status: $status). Check the backend logs." >&2
fi

echo "Post-restore database summary:"
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DB_NAME" -tAc \
  "SELECT 'users=' || count(*) FROM users" || true
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DB_NAME" -tAc \
  "SELECT 'workflows=' || count(*) FROM workflows" || true
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DB_NAME" -tAc \
  "SELECT 'alembic_version=' || version_num FROM alembic_version LIMIT 1" 2>/dev/null || true

echo "Restore complete. Complete the Restore Verification Checklist in docs/administration/backups.md."
