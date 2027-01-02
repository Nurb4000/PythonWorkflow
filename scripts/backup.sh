#!/usr/bin/env bash
# N10: Container-native backup helper for PythonWorkflow.
#
# Creates one timestamped directory per run with:
#   database.sql.gz       pg_dump of the application database
#   uploads.tar.gz        /app/uploads (form uploads, task attachments, branding logo)
#   backend_data.tar.gz   /app/backend_data (scheduler job store, scheduled exports,
#                         email attachments)
#   config/.env           environment file, if present (mode 0600)
#   config/docker-compose*.yml  compose files, if present
#   MANIFEST.sha256       SHA-256 checksums of every file above
#
# After a successful backup, old backup_* directories are pruned according to
# BACKUP_RETENTION_DAYS. A failed run removes its incomplete backup directory
# and exits non-zero, so a broken backup is never rotated in as "the latest".
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/backup.sh [--prune-only] [--help]

Options:
  --prune-only   Only apply retention to BACKUP_DIR and exit (no Docker calls).
  --help         Show this help.

Environment:
  COMPOSE_FILES           compose file arguments
                          (default: "-f docker-compose.yml -f docker-compose.prod.yml")
  BACKUP_DIR              directory that holds backup_* directories
                          (default: <repo>/backups)
  BACKUP_RETENTION_DAYS   delete backup_* directories older than this many days
                          after a successful backup (default: 30; 0 disables pruning)
  POSTGRES_SERVICE        compose service name for PostgreSQL (default: postgres)
  BACKEND_SERVICE         compose service name for the backend (default: backend)
  BACKUP_ENCRYPTION       optional archive encryption: none (default), age, or openssl
  BACKUP_AGE_RECIPIENT    age public key/recipient (required when BACKUP_ENCRYPTION=age)
  BACKUP_ENCRYPTION_PASSPHRASE_FILE  passphrase file (required when BACKUP_ENCRYPTION=openssl)
  BACKUP_OFFSITE_TARGET   optional copy destination: rclone remote:path or rsync target
  BACKUP_OFFSITE_TOOL     auto (default), rclone, or rsync
  BACKUP_OFFSITE_ALLOW_UNENCRYPTED  set to 1 to copy without encryption (not recommended)

WARNING: The backup includes config/.env with secrets in plain text. Encrypt
backup copies before you store them off-site, and keep the encryption key apart
from the backup files.

Examples:
  scripts/backup.sh
  BACKUP_DIR=/backups BACKUP_RETENTION_DAYS=14 scripts/backup.sh
  COMPOSE_FILES="-f docker-compose.yml" BACKUP_DIR=./backups scripts/backup.sh
  BACKUP_ENCRYPTION=age BACKUP_AGE_RECIPIENT="age1..." scripts/backup.sh
  BACKUP_ENCRYPTION=age BACKUP_AGE_RECIPIENT="age1..." \
    BACKUP_OFFSITE_TARGET="remote:backups" BACKUP_OFFSITE_TOOL=rclone scripts/backup.sh

Cron (daily at 02:00, see docs/administration/backups.md):
  0 2 * * * cd /opt/pythonworkflow && scripts/backup.sh >> /var/log/pw-backup.log 2>&1
EOF
}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/.." && pwd)

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
read -r -a COMPOSE_ARGS <<< "$COMPOSE_FILES"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"
BACKUP_DIR="${BACKUP_DIR:-$REPO_DIR/backups}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
BACKUP_ENCRYPTION="${BACKUP_ENCRYPTION:-none}"
BACKUP_AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"
BACKUP_ENCRYPTION_PASSPHRASE_FILE="${BACKUP_ENCRYPTION_PASSPHRASE_FILE:-}"
BACKUP_OFFSITE_TARGET="${BACKUP_OFFSITE_TARGET:-}"
BACKUP_OFFSITE_TOOL="${BACKUP_OFFSITE_TOOL:-auto}"
BACKUP_OFFSITE_ALLOW_UNENCRYPTED="${BACKUP_OFFSITE_ALLOW_UNENCRYPTED:-0}"
PRUNE_ONLY=0

for arg in "$@"; do
  case "$arg" in
    --prune-only) PRUNE_ONLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

# Validate optional encryption/off-site settings before any Docker call, so a
# misconfigured job fails fast instead of leaving a new backup on disk.
case "$BACKUP_ENCRYPTION" in
  none|'') ;;
  age)
    [ -n "$BACKUP_AGE_RECIPIENT" ] || { echo "ERROR: BACKUP_ENCRYPTION=age needs BACKUP_AGE_RECIPIENT" >&2; exit 1; }
    command -v age >/dev/null 2>&1 || { echo "ERROR: BACKUP_ENCRYPTION=age needs the 'age' command on PATH" >&2; exit 1; }
    ;;
  openssl)
    [ -n "$BACKUP_ENCRYPTION_PASSPHRASE_FILE" ] && [ -f "$BACKUP_ENCRYPTION_PASSPHRASE_FILE" ] \
      || { echo "ERROR: BACKUP_ENCRYPTION=openssl needs an existing BACKUP_ENCRYPTION_PASSPHRASE_FILE" >&2; exit 1; }
    command -v openssl >/dev/null 2>&1 || { echo "ERROR: BACKUP_ENCRYPTION=openssl needs the 'openssl' command on PATH" >&2; exit 1; }
    ;;
  *)
    echo "ERROR: BACKUP_ENCRYPTION must be none, age or openssl, got '$BACKUP_ENCRYPTION'" >&2
    exit 1
    ;;
esac
if [ -n "$BACKUP_OFFSITE_TARGET" ]; then
  if [ "$BACKUP_ENCRYPTION" = none ] || [ -z "$BACKUP_ENCRYPTION" ]; then
    [ "$BACKUP_OFFSITE_ALLOW_UNENCRYPTED" = "1" ] \
      || { echo "ERROR: off-site copy needs BACKUP_ENCRYPTION=age|openssl (or BACKUP_OFFSITE_ALLOW_UNENCRYPTED=1); the backup contains plain-text secrets" >&2; exit 1; }
  fi
  case "$BACKUP_OFFSITE_TOOL" in
    auto)
      case "$BACKUP_OFFSITE_TARGET" in
        *:*) command -v rclone >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rclone' command on PATH" >&2; exit 1; } ;;
        *) command -v rsync >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rsync' command on PATH" >&2; exit 1; } ;;
      esac
      ;;
    rclone) command -v rclone >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rclone' command on PATH" >&2; exit 1; } ;;
    rsync) command -v rsync >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rsync' command on PATH" >&2; exit 1; } ;;
    *) echo "ERROR: BACKUP_OFFSITE_TOOL must be auto, rclone or rsync, got '$BACKUP_OFFSITE_TOOL'" >&2; exit 1 ;;
  esac
fi

compose() {
  docker compose "${COMPOSE_ARGS[@]}" "$@"
}

prune_old_backups() {
  case "$BACKUP_RETENTION_DAYS" in
    ''|*[!0-9]*)
      echo "ERROR: BACKUP_RETENTION_DAYS must be a whole number, got '$BACKUP_RETENTION_DAYS'" >&2
      return 2
      ;;
  esac
  if [ "$BACKUP_RETENTION_DAYS" -eq 0 ]; then
    echo "Backup retention disabled (BACKUP_RETENTION_DAYS=0); nothing pruned."
    return 0
  fi
  [ -d "$BACKUP_DIR" ] || return 0
  echo "Pruning backup_* directories older than ${BACKUP_RETENTION_DAYS} day(s) in $BACKUP_DIR"
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'backup_*' \
    -mtime +"$BACKUP_RETENTION_DAYS" -print -exec rm -rf {} +
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type f \
    \( -name 'backup_*.tar.gz.age' -o -name 'backup_*.tar.gz.enc' \) \
    -mtime +"$BACKUP_RETENTION_DAYS" -print -delete
}

if [ "$PRUNE_ONLY" -eq 1 ]; then
  prune_old_backups
  exit $?
fi

cd "$REPO_DIR"
mkdir -p "$BACKUP_DIR"
BACKUP_DIR=$(cd "$BACKUP_DIR" && pwd)

STAMP=$(date -u +%Y%m%d_%H%M%S)
DEST="$BACKUP_DIR/backup_$STAMP"
if [ -e "$DEST" ]; then
  echo "ERROR: backup directory already exists: $DEST" >&2
  exit 1
fi
mkdir -p "$DEST/config"
chmod 700 "$DEST"
ARCHIVE_PATH=""

cleanup_on_error() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    echo "Backup FAILED (exit $status). Removing incomplete backup: $DEST" >&2
    rm -rf "$DEST"
    if [ -n "$ARCHIVE_PATH" ]; then
      rm -f "$ARCHIVE_PATH" "$ARCHIVE_PATH.tmp"
    fi
  fi
}
trap cleanup_on_error EXIT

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

echo "Dumping database '$DB_NAME' as '$DB_USER'..."
compose exec -T "$POSTGRES_SERVICE" \
  pg_dump -U "$DB_USER" -d "$DB_NAME" --no-owner --no-privileges \
  | gzip -c > "$DEST/database.sql.gz.tmp"
mv "$DEST/database.sql.gz.tmp" "$DEST/database.sql.gz"

gzip -t "$DEST/database.sql.gz"
DUMP_HEADER=$(set +o pipefail; gzip -dc "$DEST/database.sql.gz" | head -n 5 || true)
case "$DUMP_HEADER" in
  *"PostgreSQL database dump"*) ;;
  *) echo "ERROR: database.sql.gz is not a pg_dump file" >&2; exit 1 ;;
esac

echo "Archiving uploads and backend_data..."
# H7: the backend image creates /app/uploads and /app/backend_data as the
# workflow user, so the volumes inherit that owner. Do not run mkdir as root
# here: it would recreate missing directories owned by root.
compose run --rm --no-deps -T --user 0:0 -v "$DEST:/backup" --entrypoint tar "$BACKEND_SERVICE" \
  -czf /backup/uploads.tar.gz -C /app uploads
compose run --rm --no-deps -T --user 0:0 -v "$DEST:/backup" --entrypoint tar "$BACKEND_SERVICE" \
  -czf /backup/backend_data.tar.gz -C /app backend_data

tar -tzf "$DEST/uploads.tar.gz" >/dev/null
tar -tzf "$DEST/backend_data.tar.gz" >/dev/null

echo "Copying configuration..."
echo "WARNING: the backup contains config/.env with plain-text secrets. Encrypt off-site copies and keep the key separate." >&2
if [ -f "$REPO_DIR/.env" ]; then
  cp "$REPO_DIR/.env" "$DEST/config/.env"
  chmod 600 "$DEST/config/.env"
else
  echo "WARN: $REPO_DIR/.env not found; configuration was not included." >&2
fi
for f in docker-compose.yml docker-compose.prod.yml; do
  if [ -f "$REPO_DIR/$f" ]; then
    cp "$REPO_DIR/$f" "$DEST/config/$f"
  fi
done

echo "Writing checksum manifest..."
(
  cd "$DEST"
  : > MANIFEST.sha256
  for f in database.sql.gz uploads.tar.gz backend_data.tar.gz; do
    sha256sum "$f" >> MANIFEST.sha256
  done
  find config -type f | sort | while IFS= read -r f; do
    sha256sum "$f" >> MANIFEST.sha256
  done
)

case "$BACKUP_ENCRYPTION" in
  none|'') ;;
  age)
    if [ -z "$BACKUP_AGE_RECIPIENT" ]; then
      echo "ERROR: BACKUP_ENCRYPTION=age needs BACKUP_AGE_RECIPIENT" >&2
      exit 1
    fi
    command -v age >/dev/null 2>&1 || { echo "ERROR: BACKUP_ENCRYPTION=age needs the 'age' command on PATH" >&2; exit 1; }
    ARCHIVE_PATH="$BACKUP_DIR/backup_$STAMP.tar.gz.age"
    echo "Encrypting backup with age to $ARCHIVE_PATH ..."
    tar -C "$BACKUP_DIR" -czf - "backup_$STAMP" \
      | age -r "$BACKUP_AGE_RECIPIENT" > "$ARCHIVE_PATH.tmp"
    mv "$ARCHIVE_PATH.tmp" "$ARCHIVE_PATH"
    [ -s "$ARCHIVE_PATH" ] || { echo "ERROR: encrypted backup archive is empty" >&2; exit 1; }
    ;;
  openssl)
    if [ -z "$BACKUP_ENCRYPTION_PASSPHRASE_FILE" ] || [ ! -f "$BACKUP_ENCRYPTION_PASSPHRASE_FILE" ]; then
      echo "ERROR: BACKUP_ENCRYPTION=openssl needs an existing BACKUP_ENCRYPTION_PASSPHRASE_FILE" >&2
      exit 1
    fi
    command -v openssl >/dev/null 2>&1 || { echo "ERROR: BACKUP_ENCRYPTION=openssl needs the 'openssl' command on PATH" >&2; exit 1; }
    ARCHIVE_PATH="$BACKUP_DIR/backup_$STAMP.tar.gz.enc"
    echo "Encrypting backup with openssl AES-256 to $ARCHIVE_PATH ..."
    tar -C "$BACKUP_DIR" -czf - "backup_$STAMP" \
      | openssl enc -aes-256-cbc -salt -pbkdf2 -pass "file:$BACKUP_ENCRYPTION_PASSPHRASE_FILE" -out "$ARCHIVE_PATH.tmp"
    mv "$ARCHIVE_PATH.tmp" "$ARCHIVE_PATH"
    [ -s "$ARCHIVE_PATH" ] || { echo "ERROR: encrypted backup archive is empty" >&2; exit 1; }
    ;;
  *)
    echo "ERROR: BACKUP_ENCRYPTION must be none, age or openssl, got '$BACKUP_ENCRYPTION'" >&2
    exit 1
    ;;
esac

if [ -n "$BACKUP_OFFSITE_TARGET" ]; then
  if [ -n "$ARCHIVE_PATH" ]; then
    OFFSITE_SOURCE="$ARCHIVE_PATH"
  else
    if [ "$BACKUP_OFFSITE_ALLOW_UNENCRYPTED" != "1" ]; then
      echo "ERROR: off-site copy needs BACKUP_ENCRYPTION=age|openssl (or BACKUP_OFFSITE_ALLOW_UNENCRYPTED=1); the backup contains plain-text secrets" >&2
      exit 1
    fi
    OFFSITE_SOURCE="$DEST"
  fi
  OFFSITE_TOOL="$BACKUP_OFFSITE_TOOL"
  if [ "$OFFSITE_TOOL" = "auto" ]; then
    case "$BACKUP_OFFSITE_TARGET" in
      *:*) OFFSITE_TOOL=rclone ;;
      *) OFFSITE_TOOL=rsync ;;
    esac
  fi
  case "$OFFSITE_TOOL" in
    rclone)
      command -v rclone >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rclone' command on PATH" >&2; exit 1; }
      echo "Copying backup off-site with rclone: $OFFSITE_SOURCE -> $BACKUP_OFFSITE_TARGET"
      if [ -d "$OFFSITE_SOURCE" ]; then
        rclone copy "$OFFSITE_SOURCE" "$BACKUP_OFFSITE_TARGET"
      else
        rclone copyto "$OFFSITE_SOURCE" "$BACKUP_OFFSITE_TARGET"
      fi
      ;;
    rsync)
      command -v rsync >/dev/null 2>&1 || { echo "ERROR: off-site copy needs the 'rsync' command on PATH" >&2; exit 1; }
      RSYNC_TARGET="$BACKUP_OFFSITE_TARGET"
      case "$RSYNC_TARGET" in */) ;; *) RSYNC_TARGET="$RSYNC_TARGET/" ;; esac
      echo "Copying backup off-site with rsync: $OFFSITE_SOURCE -> $RSYNC_TARGET"
      rsync -a "$OFFSITE_SOURCE" "$RSYNC_TARGET"
      ;;
    *)
      echo "ERROR: BACKUP_OFFSITE_TOOL must be auto, rclone or rsync, got '$OFFSITE_TOOL'" >&2
      exit 1
      ;;
  esac
fi

prune_old_backups

echo "Backup complete: $DEST"
if [ -n "$ARCHIVE_PATH" ]; then
  echo "Encrypted archive: $ARCHIVE_PATH"
fi
du -sh "$DEST" 2>/dev/null || true
