"""Ops finding #6: stale/vulnerable Python pins and test deps in production.

- python-multipart < 0.0.9 had a DoS (CVE fixed in 0.0.9+); now pinned to 0.0.37.
- python-jose had unfixed advisories (PYSEC-2026-4298) and ecdsa had an
  unfixed timing advisory (PYSEC-2026-1325); replaced with pinned PyJWT.
- ldap3 was the only unpinned runtime dependency; now pinned to 2.9.1.
- pytest/pytest-asyncio/aiosqlite were installed into the production image; now
  they live in backend/requirements-dev.txt, installed only when the image is
  built with INSTALL_DEV=true (the dev compose service, not production).
"""
import re
from pathlib import Path

import pytest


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
        m = re.match(r"^([A-Za-z0-9_.-]+(?:\[[^\]]+\])?)\s*(==|>=|<=|~=|>|<)?\s*([^\s;]*)", line)
        if m:
            pins[m.group(1)] = (m.group(2), m.group(3))
    return pins


def test_runtime_requirements_have_fixed_security_pins():
    pins = _pins(_backend_file("requirements.txt").read_text())
    assert pins["python-multipart"] == ("==", "0.0.37")
    assert pins["PyJWT"] == ("==", "2.15.1")
    assert "python-jose" not in pins
    assert "python-jose[cryptography]" not in pins
    assert pins["ldap3"] == ("==", "2.9.1")
    assert pins["defusedxml"] == ("==", "0.7.1")
    assert pins["redis"] == ("==", "5.3.1")


def test_runtime_requirements_exclude_test_only_packages():
    text = _backend_file("requirements.txt").read_text()
    lines = [ln.split("#", 1)[0].strip().lower() for ln in text.splitlines()]
    for forbidden in ("pytest", "pytest-asyncio", "aiosqlite"):
        assert not any(ln.startswith(forbidden) for ln in lines), forbidden


def test_dev_requirements_include_runtime_and_test_packages():
    text = _backend_file("requirements-dev.txt").read_text()
    assert "-r requirements.txt" in text
    pins = _pins(text)
    assert pins["pytest"] == ("==", "9.2.0")
    assert pins["pytest-asyncio"] == ("==", "1.5.0")
    assert pins["aiosqlite"] == ("==", "0.20.0")


def test_production_image_builds_without_dev_requirements():
    dockerfile = _repo_file("Dockerfile.backend").read_text()
    assert "ARG INSTALL_DEV=false" in dockerfile
    # Dev requirements are only installed inside the INSTALL_DEV=true branch.
    true_branch = dockerfile.index('"$INSTALL_DEV" = "true"')
    dev_install = dockerfile.index("requirements-dev.txt", true_branch)
    else_branch = dockerfile.index("else", dev_install)
    assert "requirements.txt" in dockerfile[else_branch:dev_install + 400]
    assert "pytest" not in dockerfile


def test_dev_and_prod_compose_choose_the_right_installed_deps():
    dev_compose = _repo_file("docker-compose.yml").read_text()
    prod_compose = _repo_file("docker-compose.prod.yml").read_text()
    assert 'INSTALL_DEV: "true"' in dev_compose
    assert 'INSTALL_DEV: "false"' in prod_compose
