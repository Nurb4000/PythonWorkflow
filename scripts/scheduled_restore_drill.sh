#!/usr/bin/env bash
# Ops #9 follow-up: run a restore drill against the newest backup.
#
# Use this from cron/systemd on a schedule so restore verification is not only a
# manual step. It picks the newest backup_* directory in BACKUP_DIR (or the path
# you pass) and runs scripts/restore_drill.sh. The drill restores into a scratch
# database and a temporary directory; it never changes live data.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/scheduled_restore_drill.sh [BACKUP_DIR | --print-latest] [--help]

Without BACKUP_DIR, the newest backup_* directory in BACKUP_DIR is used.
  BACKUP_DIR      directory containing backup_* directories (default: <repo>/backups)
  --print-latest  print the selected backup directory and exit (no Docker call)

Environment:
  BACKUP_DIR          default backup parent directory
  COMPOSE_FILES       forwarded to scripts/restore_drill.sh
  POSTGRES_SERVICE    forwarded to scripts/restore_drill.sh

Cron (weekly Sunday 03:00):
  0 3 * * 0 cd /opt/pythonworkflow && scripts/scheduled_restore_drill.sh >> /var/log/pw-restore-drill.log 2>&1
USAGE
}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BACKUP_DIR="${BACKUP_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)/backups}"
PRINT_ONLY=0
BACKUP_PATH=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --print-latest) PRINT_ONLY=1 ;;
    -*) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    *)
      if [ -n "$BACKUP_PATH" ]; then
        echo "ERROR: only one BACKUP_DIR is allowed" >&2
        exit 2
      fi
      BACKUP_PATH="$1"
      ;;
  esac
  shift
done

if [ -z "$BACKUP_PATH" ]; then
  if [ ! -d "$BACKUP_DIR" ]; then
    echo "ERROR: backup directory not found: $BACKUP_DIR" >&2
    exit 1
  fi
  BACKUP_PATH=$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'backup_*' \
    -printf '%f\n' | sort | tail -n 1)
  if [ -n "$BACKUP_PATH" ]; then
    BACKUP_PATH="$BACKUP_DIR/$BACKUP_PATH"
  fi
fi

if [ -z "$BACKUP_PATH" ] || [ ! -d "$BACKUP_PATH" ]; then
  echo "ERROR: no backup_* directory found to drill" >&2
  exit 1
fi
BACKUP_PATH=$(cd "$BACKUP_PATH" && pwd)

if [ "$PRINT_ONLY" -eq 1 ]; then
  printf '%s\n' "$BACKUP_PATH"
  exit 0
fi

echo "Scheduled restore drill for latest backup: $BACKUP_PATH"
exec bash "$SCRIPT_DIR/restore_drill.sh" "$BACKUP_PATH"
