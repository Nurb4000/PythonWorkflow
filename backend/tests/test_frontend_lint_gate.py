"""Frontend finding #12: ESLint must run in the local CI gate.

`tsc --noEmit` was the only frontend static check. This pins the ESLint config,
the npm script and the CI step so the lint gate cannot be dropped silently.
"""
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend"
CI_SCRIPT = REPO_ROOT / "scripts" / "ci.sh"


def test_frontend_has_eslint_script_config_and_pinned_dev_deps():
    pkg = json.loads((FRONTEND / "package.json").read_text())
    assert "lint" in pkg["scripts"]
    assert re.search(r"\beslint\b", pkg["scripts"]["lint"])

    for dep in (
        "eslint",
        "@eslint/js",
        "typescript-eslint",
        "eslint-plugin-react-hooks",
        "globals",
    ):
        assert dep in pkg["devDependencies"], f"{dep} missing from devDependencies"

    lock = json.loads((FRONTEND / "package-lock.json").read_text())
    assert lock["packages"][""]["devDependencies"] == pkg["devDependencies"]
    for dep in pkg["devDependencies"]:
        entry = lock["packages"].get(f"node_modules/{dep}")
        assert entry and entry.get("version"), f"{dep} missing from package-lock.json"
        assert entry.get("resolved") and entry.get("integrity")

    config = (FRONTEND / "eslint.config.js").read_text()
    assert "@eslint/js" in config
    assert "typescript-eslint" in config
    assert "eslint-plugin-react-hooks" in config
    assert "react-hooks/rules-of-hooks" in config


def test_ci_gate_runs_frontend_lint_before_tests_and_build():
    script = CI_SCRIPT.read_text()
    assert "npm run lint" in script
    frontend_block = script.split('if [ "$RUN_FRONTEND" = 1 ]; then', 1)[1]
    frontend_block = frontend_block.split('if [ "$RUN_DOCKER" = 1 ]; then', 1)[0]
    assert "npm run lint" in frontend_block
    assert frontend_block.index("npm run lint") < frontend_block.index("npm test")
    assert frontend_block.index("npm run lint") < frontend_block.index("npm run build")
