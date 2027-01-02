#!/usr/bin/env bash
# Fast pre-push checks installed by `make install-hooks`.
#
# Runs the checks that catch most mistakes quickly and can run without rebuilding
# images:
#   - shell syntax checks for scripts/
#   - backend ruff gate inside the existing backend container/image
#   - frontend lint + typecheck when frontend/node_modules is present
# Use `bash scripts/ci.sh` for the full gate (migrations, tests, builds, E2E).
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
cd "$REPO_DIR"

echo "==> Pre-push: shell syntax checks"
for f in scripts/*.sh tests/e2e/run-e2e.sh .githooks/pre-push; do
  [ -f "$f" ] || continue
  bash -n "$f"
done

if [ "${PRE_PUSH_SKIP_BACKEND:-0}" != "1" ]; then
  echo "==> Pre-push: backend ruff gate"
  export SECRET_KEY="${SECRET_KEY:-pre-push-check-secret-key}"
  docker compose -f docker-compose.yml run --rm --no-deps backend sh -lc \
    'ruff check app/ --select E,F,W,I --ignore E501'
fi

if [ "${PRE_PUSH_SKIP_FRONTEND:-0}" != "1" ]; then
  if [ -x frontend/node_modules/.bin/eslint ] && [ -x frontend/node_modules/.bin/tsc ]; then
    echo "==> Pre-push: frontend lint and typecheck"
    ( cd frontend && npm run lint >/dev/null && npx tsc --noEmit )
  else
    echo "Pre-push: frontend/node_modules not found; skipping frontend lint/typecheck (run scripts/ci.sh for the full gate)."
  fi
fi

echo "==> Pre-push checks passed"
