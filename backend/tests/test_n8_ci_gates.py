"""N8: CI and test-suite gate regressions.

The project runs its CI gates locally with ``scripts/ci.sh`` (no GitHub
Actions). These tests pin that script and the related build/test files so the
gaps found in N8 cannot silently return:

* frontend tests (``npm test``) and the frontend production build run in the gate;
* both Docker images are built (not only the backend builder stage);
* the Alembic migration chain is applied to an empty database;
* Dockerfiles and docs agree on Python 3.13 and Node 20;
* ``package-lock.json`` is in sync with ``package.json`` and all test-time
  dependencies are declared (``npm ci`` needs both);
* no GitHub Actions workflow is present.
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_SCRIPT = REPO_ROOT / "scripts" / "ci.sh"
FRONTEND = REPO_ROOT / "frontend"


def _read(path: Path) -> str:
    return path.read_text()


def test_no_github_actions_workflow():
    workflows = REPO_ROOT / ".github" / "workflows"
    yml_files = sorted(p.name for p in workflows.glob("*.y*ml")) if workflows.is_dir() else []
    assert yml_files == [], f"unexpected GitHub Actions workflow(s): {yml_files}"


def test_ci_gate_runs_frontend_tests_and_build():
    script = _read(CI_SCRIPT)
    assert "npm ci" in script
    assert "npx tsc --noEmit" in script
    assert "npm test" in script
    assert "npm run build" in script

    pkg = json.loads(_read(FRONTEND / "package.json"))
    assert pkg["scripts"]["test"] == "vitest run"
    assert "vite build" in pkg["scripts"]["build"]


def test_ci_gate_builds_both_docker_images():
    script = _read(CI_SCRIPT)
    assert "docker build -f Dockerfile.backend" in script
    assert "docker build -f Dockerfile.frontend" in script
    # The full backend image must be built, not only the builder stage.
    assert "--target builder" not in script


def test_ci_gate_runs_end_to_end_smoke():
    script = _read(CI_SCRIPT)
    assert "--skip-e2e" in script
    assert "RUN_E2E=1" in script
    assert "scripts/e2e_smoke.sh" in script
    smoke = _read(REPO_ROOT / "scripts" / "e2e_smoke.sh")
    assert "/liveness" in smoke
    assert "/api/v1/auth/login" in smoke
    assert "/api/v1/workflows/" in smoke


def test_pre_push_hook_is_tracked_and_runs_fast_checks():
    hook = REPO_ROOT / ".githooks" / "pre-push"
    assert hook.is_file()
    assert hook.stat().st_mode & 0o111, ".githooks/pre-push must be executable"
    hook_text = _read(hook)
    assert "scripts/pre_push.sh" in hook_text
    pre_push = _read(REPO_ROOT / "scripts" / "pre_push.sh")
    assert "ruff check app/ --select E,F,W,I --ignore E501" in pre_push
    assert "npm run lint" in pre_push and "npx tsc --noEmit" in pre_push
    assert "PRE_PUSH_SKIP_BACKEND" in pre_push and "PRE_PUSH_SKIP_FRONTEND" in pre_push
    makefile = _read(REPO_ROOT / "Makefile")
    assert "core.hooksPath .githooks" in makefile


def test_ci_gate_runs_migrations_on_empty_database():
    script = _read(CI_SCRIPT)
    assert "workflow_db_migrate" in script
    # The check database is dropped and recreated, so each run starts empty.
    assert "dropdb" in script and "createdb" in script
    # app.core.config validates SECRET_KEY at import time (alembic imports app).
    assert "SECRET_KEY" in script
    assert "alembic upgrade head" in script
    assert "alembic heads" in script
    assert 'alembic current | grep -q "(head)"' in script


def test_ci_gate_and_dockerfiles_use_same_python_and_node_versions():
    script = _read(CI_SCRIPT)
    backend_docker = _read(REPO_ROOT / "Dockerfile.backend")
    frontend_docker = _read(REPO_ROOT / "Dockerfile.frontend")

    # Python: the gate runs inside the Dockerfile.backend image (3.13).
    assert "Python 3.13" in script
    assert "FROM python:3.13-slim AS builder" in backend_docker
    assert "FROM python:3.13-slim\n" in backend_docker

    # Node: the gate targets Node 20, same as the Dockerfile.frontend base image.
    assert "Node 20" in script
    assert "FROM node:20-alpine AS builder" in frontend_docker


def test_docs_state_the_supported_python_and_node_versions():
    contributor = _read(REPO_ROOT / "docs" / "development" / "contributor-guide.md")
    assert "Python 3.13+" in contributor
    assert "Node.js 20+" in contributor
    readme = _read(REPO_ROOT / "README.md")
    assert "Python 3.13+" in readme
    assert "Python 3.11+" not in readme
    architecture = _read(REPO_ROOT / "docs" / "development" / "architecture.md")
    assert "Python 3.13" in architecture
    makefile = _read(REPO_ROOT / "Makefile")
    assert "Python 3.11" not in makefile


def test_docs_document_the_local_ci_gate():
    testing = _read(REPO_ROOT / "docs" / "development" / "testing.md")
    assert "scripts/ci.sh" in testing
    assert "github/workflows" not in testing
    assert "ci.yml" not in testing
    assert "make install-hooks" in testing
    assert "scripts/pre_push.sh" in testing
    assert "scripts/e2e_smoke.sh" in testing
    guide = _read(REPO_ROOT / "TESTING_GUIDE.md")
    assert "scripts/ci.sh" in guide
    assert "github/workflows" not in guide
    assert "ci.yml" not in guide
    assert "make install-hooks" in guide
    assert "scripts/e2e_smoke.sh" in guide
    contributor = _read(REPO_ROOT / "docs" / "development" / "contributor-guide.md")
    assert "scripts/ci.sh" in contributor
    readme = _read(REPO_ROOT / "README.md")
    assert "make ci" in readme


def test_package_lock_matches_package_json_and_declares_test_deps():
    pkg = json.loads(_read(FRONTEND / "package.json"))
    lock = json.loads(_read(FRONTEND / "package-lock.json"))
    assert lock.get("lockfileVersion") == 3
    packages = lock["packages"]
    root = packages[""]

    # Root entry mirrors package.json (npm ci fails when these diverge).
    assert root.get("dependencies", {}) == pkg.get("dependencies", {})
    assert root.get("devDependencies", {}) == pkg.get("devDependencies", {})

    # Every declared dependency resolves to a locked package entry.
    for section in ("dependencies", "devDependencies"):
        for name in pkg.get(section, {}):
            entry = packages.get(f"node_modules/{name}")
            assert entry, f"{name} missing from package-lock.json"
            assert entry.get("version"), f"{name} has no locked version"
            assert entry.get("resolved") and entry.get("integrity"), (
                f"{name} has no resolved/integrity in package-lock.json"
            )

    # Test-time deps used by src/**/*.test.tsx must be declared.
    dev = pkg["devDependencies"]
    for name in ("vitest", "jsdom", "@testing-library/react", "@vitejs/plugin-react"):
        assert name in dev, f"{name} missing from devDependencies"


def test_frontend_tests_do_not_need_undeclared_jest_dom():
    pkg = json.loads(_read(FRONTEND / "package.json"))
    dev = pkg["devDependencies"]
    # If any test uses jest-dom matchers, the package must be declared (N8: it
    # was imported by setupTests.ts without being in package.json, so a clean
    # `npm ci` + `npm test` failed).
    uses_jest_dom = False
    for path in (FRONTEND / "src").rglob("*.test.tsx"):
        if "jest-dom" in path.read_text() or "toBeInTheDocument" in path.read_text():
            uses_jest_dom = True
    setup = FRONTEND / "src" / "setupTests.ts"
    if setup.is_file() and "jest-dom" in setup.read_text():
        uses_jest_dom = True
    if uses_jest_dom:
        assert "@testing-library/jest-dom" in dev
