.PHONY: ci test-backend test-e2e build-backend db-upgrade db-revision install-hooks pre-push backup restore-drill-latest

# Run backend tests inside the app container (Python 3.13, pinned deps).
# Tests run against PostgreSQL (workflow_db_test, auto-created); the
# postgres service must be up: docker compose up -d postgres
test-backend:
	docker compose exec backend python -m pytest -v

# Note: there is no supported host-venv workflow. The project targets
# Python 3.13 via Docker (same as Dockerfile.backend and scripts/ci.sh); always
# use the container command above for backend tests.

# Run the local CI gate: backend lint, migrations from an empty database,
# backend tests, frontend type check/tests/build and both Docker image builds
ci:
	bash scripts/ci.sh

# Run frontend E2E regression (needs Chromium on 127.0.0.1:9222, see tests/e2e/README.md)
test-e2e:
	bash tests/e2e/run-e2e.sh

# Install the tracked git hooks (fast pre-push lint/typecheck gate)
install-hooks:
	git config core.hooksPath .githooks

# Run the fast pre-push checks by hand
pre-push:
	bash scripts/pre_push.sh

# Run a backup using the default compose files
backup:
	bash scripts/backup.sh

# Run a restore drill against the newest backup in BACKUP_DIR
restore-drill-latest:
	bash scripts/scheduled_restore_drill.sh

# Rebuild the backend image (picks up requirements.txt changes)
build-backend:
	docker compose build backend
	docker compose up -d backend

# Apply pending alembic migrations (also runs automatically on container start)
db-upgrade:
	docker compose exec backend alembic upgrade head

# Autogenerate a new migration from model changes (review it before committing!)
db-revision:
	@echo "Usage: make db-revision MSG='description of change'"
	@echo "Hint: set DATABASE_URL to an EMPTY throwaway DB before running,"
	@echo "e.g. DATABASE_URL=postgresql+asyncpg://workflow_user:workflow_password@postgres:5432/workflow_db_empty"
	docker compose exec -e DATABASE_URL="$(DATABASE_URL)" backend alembic revision --autogenerate -m "$(MSG)"
