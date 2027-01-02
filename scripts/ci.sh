#!/usr/bin/env bash
# Local CI gate for Instant Workflow (N8).
#
# The project does not use GitHub Actions. Run this script before a push to
# check the same gates locally:
#   1. Backend lint and security scan (ruff, bandit, pinned in requirements-dev.txt)
#   2. Alembic migrations from an empty database (real revision chain)
#   3. Full backend test suite against PostgreSQL
#   4. Frontend on Node 20: npm ci, npm audit, tsc --noEmit, ESLint, npm test (Vitest), npm run build
#   5. End-to-end API smoke against the running Docker stack (scripts/e2e_smoke.sh)
#   6. Full Docker image builds for Dockerfile.backend and Dockerfile.frontend
#
# Usage: bash scripts/ci.sh [--skip-backend] [--skip-frontend] [--skip-docker] [--skip-e2e]
set -euo pipefail

cd "$(dirname "$0")/.."

RUN_BACKEND=1
RUN_FRONTEND=1
RUN_DOCKER=1
RUN_E2E=1

for arg in "$@"; do
  case "$arg" in
    --skip-backend) RUN_BACKEND=0 ;;
    --skip-frontend) RUN_FRONTEND=0 ;;
    --skip-docker) RUN_DOCKER=0 ;;
    --skip-e2e) RUN_E2E=0 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [ "$RUN_BACKEND" = 1 ]; then
  echo "==> Starting PostgreSQL and backend (Python 3.13)"
  # The dev compose file requires SECRET_KEY. Use a CI-only value unless set.
  export SECRET_KEY="${SECRET_KEY:-ci-local-dev-secret-key}"
  # --build picks up pinned dev tools (ruff, bandit) from requirements-dev.txt;
  # compose sets INSTALL_DEV=true so the dev image includes them.
  docker compose up -d --build postgres backend

  echo "==> Backend lint, security scan and dependency audit"
  # Ops #7: ruff, bandit and pip-audit are pinned in backend/requirements-dev.txt
  # and baked into the dev image. No unpinned pip install from the network.
  docker compose run --rm --no-deps backend sh -c '
set -e
command -v ruff >/dev/null 2>&1 || { echo "ruff missing from backend image; run: docker compose build backend" >&2; exit 1; }
command -v bandit >/dev/null 2>&1 || { echo "bandit missing from backend image; run: docker compose build backend" >&2; exit 1; }
command -v pip-audit >/dev/null 2>&1 || { echo "pip-audit missing from backend image; run: docker compose build backend" >&2; exit 1; }
ruff check app/ --select E,F,W,I --ignore E501
bandit -r app/ -ll --skip B101,B104
pip-audit -r requirements.txt
'

  echo "==> Migrations from an empty database"
  # Drop and recreate the check database so the real Alembic revisions run from zero.
  # The pytest fixture creates tables with metadata.create_all, so this is the
  # only check that runs the migration chain end to end.
  docker compose exec -T postgres sh -c \
    'dropdb -U "$POSTGRES_USER" --if-exists --force workflow_db_migrate && createdb -U "$POSTGRES_USER" workflow_db_migrate'
  docker compose exec -T backend sh -c '
set -e
export DATABASE_URL="${DATABASE_URL%/*}/workflow_db_migrate"
export SECRET_KEY="${SECRET_KEY:-ci-migration-check-secret-key}"
alembic upgrade head
test "$(alembic heads | wc -l)" -eq 1
alembic current | grep -q "(head)"
# A second run must be a no-op (idempotent head).
alembic upgrade head
'

  echo "==> Backend tests"
  docker compose exec -T backend python -m pytest -v
fi

if [ "$RUN_FRONTEND" = 1 ]; then
  echo "==> Frontend: lint, type check, tests and build (Node 20)"
  (
    cd frontend
    npm ci
    npm audit --omit=dev --audit-level=high
    npx tsc --noEmit
    npm run lint
    npm test
    npm run build
  )
fi

if [ "$RUN_E2E" = 1 ]; then
  echo "==> End-to-end API smoke on the running Docker stack"
  export SECRET_KEY="${SECRET_KEY:-ci-local-dev-secret-key}"
  bash scripts/e2e_smoke.sh
fi

if [ "$RUN_DOCKER" = 1 ]; then
  echo "==> Docker image builds"
  docker build -f Dockerfile.backend -t pythonworkflow-backend:ci .
  docker build -f Dockerfile.frontend -t pythonworkflow-frontend:ci .
fi

echo "==> Local CI gate passed"
