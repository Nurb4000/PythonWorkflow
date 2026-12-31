#!/usr/bin/env bash
# Ops #9: prove that a backup can be restored without touching live data.
#
# The drill verifies the backup, restores the database dump into a temporary
# scratch database, extracts both file archives into a temporary directory,
# prints row counts, and drops the scratch database. The live application
# database, uploads and backend_data are not changed.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/restore_drill.sh BACKUP_DIR [--help]

Arguments:
  BACKUP_DIR     path of a backup_* directory created by scripts/backup.sh

Environment:
  COMPOSE_FILES        compose file arguments
                       (default: "-f docker-compose.yml -f docker-compose.prod.yml")
  POSTGRES_SERVICE     compose service name for PostgreSQL (default: postgres)
  DRILL_DB_NAME        scratch database name (default: workflow_db_restore_drill_<pid>)

The script starts the PostgreSQL service if needed. It never stops the backend
or frontend and never writes to the live application database or volumes.
USAGE
}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/.." && pwd)

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
read -r -a COMPOSE_ARGS <<< "$COMPOSE_FILES"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
DRILL_DB="${DRILL_DB_NAME:-workflow_db_restore_drill_$$}"

BACKUP_PATH=""
while [ "$#" -gt 0 ]; do
  case "$1" in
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
case "$DRILL_DB" in
  workflow_db_restore_drill_*) ;;
  *) echo "ERROR: DRILL_DB_NAME must start with workflow_db_restore_drill_" >&2; exit 2 ;;
esac
case "$DRILL_DB" in
  *[!A-Za-z0-9_]*) echo "ERROR: unsafe scratch database name: '$DRILL_DB'" >&2; exit 2 ;;
esac

compose() {
  docker compose "${COMPOSE_ARGS[@]}" "$@"
}

# Verify checksums, dump header and archives before any Docker call.
bash "$SCRIPT_DIR/restore.sh" "$BACKUP_PATH" --check

TMP_DIR=$(mktemp -d)
SCRATCH_CREATED=0
cleanup() {
  local status=$?
  if [ "$SCRATCH_CREATED" -eq 1 ]; then
    compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d postgres \
      -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS \"$DRILL_DB\" WITH (FORCE);" \
      >/dev/null 2>&1 || echo "WARN: could not drop scratch database $DRILL_DB" >&2
  fi
  rm -rf "$TMP_DIR"
  exit "$status"
}
trap cleanup EXIT

cd "$REPO_DIR"

echo "Starting PostgreSQL service '$POSTGRES_SERVICE' if needed..."
compose up -d "$POSTGRES_SERVICE" >/dev/null

ready=0
for _ in $(seq 1 30); do
  if compose exec -T "$POSTGRES_SERVICE" sh -c \
      'pg_isready -q -U "${POSTGRES_USER:-workflow_user}" -d postgres' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "$ready" -ne 1 ]; then
  echo "ERROR: PostgreSQL did not become ready in time" >&2
  exit 1
fi

DB_USER=$(compose exec -T "$POSTGRES_SERVICE" sh -c 'printf "%s" "${POSTGRES_USER:-workflow_user}"')
case "$DB_USER" in ''|*[!A-Za-z0-9_]*) echo "ERROR: unsafe database user: '$DB_USER'" >&2; exit 1 ;; esac

echo "Creating scratch database '$DRILL_DB'..."
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d postgres \
  -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE \"$DRILL_DB\";"
SCRATCH_CREATED=1

echo "Restoring database dump into scratch database..."
gunzip -c "$BACKUP_PATH/database.sql.gz" \
  | compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DRILL_DB" \
      -v ON_ERROR_STOP=1 -q

echo "Extracting file archives into a temporary directory..."
tar -xzf "$BACKUP_PATH/uploads.tar.gz" -C "$TMP_DIR"
tar -xzf "$BACKUP_PATH/backend_data.tar.gz" -C "$TMP_DIR"
FILE_COUNT=$(find "$TMP_DIR" -type f | wc -l | tr -d ' ')

echo "Scratch database summary:"
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DRILL_DB" -v ON_ERROR_STOP=1 -tAc \
  "SELECT 'users=' || count(*) FROM users"
compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DRILL_DB" -v ON_ERROR_STOP=1 -tAc \
  "SELECT 'workflows=' || count(*) FROM workflows"
ALEMBIC_VERSION=$(compose exec -T "$POSTGRES_SERVICE" psql -U "$DB_USER" -d "$DRILL_DB" -v ON_ERROR_STOP=1 -tAc \
  "SELECT version_num FROM alembic_version LIMIT 1")
if [ -z "$ALEMBIC_VERSION" ]; then
  echo "ERROR: restored database has no alembic_version row" >&2
  exit 1
fi
echo "alembic_version=$ALEMBIC_VERSION"
echo "archived_files=$FILE_COUNT"

echo "Restore drill PASSED. The live database and volumes were not changed."
