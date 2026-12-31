"""Ops finding #7: the local CI gate must use pinned lint/security tools.

`scripts/ci.sh` used to run `pip install -q ruff bandit` on every run, so the
result depended on whatever upstream released and needed network access.
Now both tools are pinned in requirements-dev.txt, installed in the dev image
(INSTALL_DEV=true), and the script only runs the installed binaries.
"""
import re
from pathlib import Path


def _backend_file(name: str) -> Path:
    return Path(__file__).resolve().parent.parent / name


def _repo_file(relative: str) -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative)


def _pins(text: str) -> dict:
    pins = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)\s*==\s*([^\s;]+)", line)
        if m:
            pins[m.group(1)] = m.group(2)
    return pins


def test_lint_tools_are_pinned_in_dev_requirements():
    pins = _pins(_backend_file("requirements-dev.txt").read_text())
    assert pins["ruff"] == "0.17.8"
    assert pins["bandit"] == "1.9.4"
    assert pins["pip-audit"] == "2.10.1"


def test_ci_script_does_not_install_unpinned_tools():
    script = _repo_file("scripts/ci.sh").read_text()
    assert "pip install -q ruff bandit" not in script
    assert not re.search(r"pip\s+install[^\n]*\bruff\b(?!==)", script)
    assert not re.search(r"pip\s+install[^\n]*\bbandit\b(?!==)", script)


def test_ci_script_builds_dev_image_and_runs_pinned_checks():
    script = _repo_file("scripts/ci.sh").read_text()
    # Dev image (INSTALL_DEV=true) carries the pinned tools; --build refreshes it.
    assert "docker compose up -d --build postgres backend" in script
    assert "ruff check app/ --select E,F,W,I --ignore E501" in script
    assert "bandit -r app/ -ll --skip B101,B104" in script
    assert "command -v ruff" in script and "command -v bandit" in script


def test_ci_script_runs_dependency_audits():
    script = _repo_file("scripts/ci.sh").read_text()
    assert "pip-audit -r requirements.txt" in script
    assert "command -v pip-audit" in script
    assert "npm audit --omit=dev --audit-level=high" in script


def test_frontend_lock_uses_audited_packages():
    import json

    pkg = json.loads(_repo_file("frontend/package.json").read_text())
    lock = json.loads(_repo_file("frontend/package-lock.json").read_text())
    assert pkg["dependencies"]["react-router-dom"].lstrip("^") >= "7.18.8"
    packages = lock["packages"]
    # react-router 6.x has several high advisories; 7.18.8+ is fixed.
    assert packages["node_modules/react-router"]["version"].startswith("7.")
    follow = packages["node_modules/follow-redirects"]["version"]
    assert tuple(int(p) for p in follow.split(".")[:3]) >= (1, 16, 3)


def test_ci_script_has_no_remaining_unpinned_tool_install():
    script = _repo_file("scripts/ci.sh").read_text()
    # Backend lint is the only place ruff/bandit were installed. Any install of
    # them must be pinned with ==.
    for line in script.splitlines():
        if "pip install" in line and ("ruff" in line or "bandit" in line):
            assert "ruff==" in line or "bandit==" in line, line
