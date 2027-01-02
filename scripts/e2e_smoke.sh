#!/usr/bin/env bash
# End-to-end smoke against a real running stack (CI gate).
#
# Starts PostgreSQL and the backend with Docker Compose, waits for the API to
# answer, then runs a short API flow inside the backend container:
#   health + version -> create a temporary developer account -> login ->
#   list workflows -> create/read/delete a disposable workflow.
# No browser/Chromium is needed. The temporary account and workflow are removed.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd "$SCRIPT_DIR/.." && pwd)
cd "$REPO_DIR"

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml}"
read -r -a COMPOSE_ARGS <<< "$COMPOSE_FILES"
BACKEND_SERVICE="${BACKEND_SERVICE:-backend}"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
E2E_SMOKE_TIMEOUT="${E2E_SMOKE_TIMEOUT:-90}"

compose() {
  docker compose "${COMPOSE_ARGS[@]}" "$@"
}

echo "Starting PostgreSQL and backend for the E2E smoke..."
compose up -d "$POSTGRES_SERVICE" "$BACKEND_SERVICE" >/dev/null

ready=0
for _ in $(seq 1 "$E2E_SMOKE_TIMEOUT"); do
  if compose exec -T "$BACKEND_SERVICE" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/liveness', timeout=2)" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then
  echo "ERROR: backend did not answer /liveness within ${E2E_SMOKE_TIMEOUT}s" >&2
  compose logs --tail=50 "$BACKEND_SERVICE" >&2 || true
  exit 1
fi

compose exec -T "$BACKEND_SERVICE" python - <<'PY'
import asyncio
import uuid

import httpx

from sqlalchemy import delete

from app.core.database import async_session_factory
from app.models.auth import User
from app.models.schemas import Workflow
from app.services.auth_service import auth_service


async def main() -> None:
    suffix = uuid.uuid4().hex[:10]
    username = f"ci_smoke_{suffix}"
    password = f"CiSmoke-{suffix}-Pass1"
    name = f"CI Smoke {suffix}"
    base_url = "http://127.0.0.1:8000"
    user_id = None

    async with async_session_factory() as db:
        user = await auth_service.create_user(
            db=db,
            username=username,
            email=f"{username}@example.test",
            password=password,
            role="developer",
            full_name="CI Smoke",
            is_verified=True,
        )
        await db.commit()
        user_id = user.id

    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            r = await client.get("/liveness")
            r.raise_for_status()
            assert r.json().get("status") == "ok", r.text

            r = await client.get("/api/v1/version")
            r.raise_for_status()

            r = await client.post(
                "/api/v1/auth/login",
                data={"username": username, "password": password},
            )
            r.raise_for_status()
            token = r.json().get("access_token")
            assert token, r.text
            headers = {"Authorization": f"Bearer {token}"}

            r = await client.get("/api/v1/workflows/", headers=headers)
            r.raise_for_status()

            r = await client.post(
                "/api/v1/workflows/",
                headers=headers,
                json={"name": name, "description": "CI E2E smoke workflow", "steps": []},
            )
            r.raise_for_status()
            workflow_id = r.json()["id"]

            r = await client.get(f"/api/v1/workflows/{workflow_id}", headers=headers)
            r.raise_for_status()
            assert r.json()["name"] == name

            r = await client.delete(f"/api/v1/workflows/{workflow_id}", headers=headers)
            assert r.status_code in (200, 204), r.text

        print("E2E smoke passed: health, version, login, workflow list/create/read/delete")
    finally:
        if user_id is not None:
            async with async_session_factory() as db:
                # Remove any disposable workflow rows that still reference the
                # temporary user (API delete may soft-delete or keep history).
                await db.execute(delete(Workflow).where(Workflow.created_by == user_id))
                user = await db.get(User, user_id)
                if user is not None:
                    await db.delete(user)
                await db.commit()


asyncio.run(main())
PY

echo "E2E smoke passed on the running Docker stack."
