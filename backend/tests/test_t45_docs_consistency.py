"""T4.5: documentation drift regression tests.

Guards the docs against the drift found in the T4.5 audit:

  * Every relative Markdown link in docs/ and README.md resolves to a file
    that exists (no links to removed/never-written guides).
  * Every HTTP endpoint written as ``METHOD /path`` or in an API table
    (``| `GET` | `/path` |``) in docs/ and README.md matches a real FastAPI
    route (method + path, allowing the public ``/api`` prefix used in curl
    examples and normalizing path parameter names/colons).
  * The scheduled-exports and AI-assist docs stay aligned with the code:
    scheduled delivery has no dedicated schedule screen yet, and the KB
    loader gap noted in the audit stays documented.
"""
import os
import re
from pathlib import Path

from app.main import app

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-docs-consistency")

_HTTP_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH")


def _find_docs_dir() -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / "docs" / "administration" / "monitoring.md"
        if candidate.is_file():
            return candidate.parent.parent
    if Path("/docs/administration/monitoring.md").is_file():
        return Path("/docs")
    raise FileNotFoundError("docs/ directory not found")


def _find_readme() -> Path:
    here = Path(__file__).resolve()
    for base in [here] + list(here.parents):
        candidate = base / "README.md"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("README.md not found")


def _markdown_files() -> list[Path]:
    files = sorted(_find_docs_dir().rglob("*.md"))
    files.append(_find_readme())
    return files


def _route_table() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            method_upper = method.upper()
            if method_upper in _HTTP_METHODS:
                routes.add((method_upper, _norm_path(path)))
    return routes


def _norm_path(path: str) -> str:
    path = path.rstrip("/") or "/"
    path = re.sub(r"\{[^}]+\}", "{}", path)
    path = re.sub(r":[A-Za-z_][A-Za-z0-9_]*", "{}", path)
    return path


def _endpoint_refs(text: str) -> list[tuple[str, str]]:
    """Extract (method, path) pairs written as prose/code or API table rows."""
    refs: list[tuple[str, str]] = []
    methods = "|".join(_HTTP_METHODS)
    prose = re.compile(
        rf"\b({methods})\s+`?(/[A-Za-z0-9_{{}}/:\-]+)"
    )
    table = re.compile(
        rf"\|\s*`?({methods})`?\s*\|\s*`?(/[A-Za-z0-9_{{}}/:\-]+)`?\s*\|"
    )
    for match in prose.finditer(text):
        refs.append((match.group(1), match.group(2).rstrip("/")))
    for match in table.finditer(text):
        refs.append((match.group(1), match.group(2).rstrip("/")))
    return refs


def _is_known_route(method: str, path: str, routes: set[tuple[str, str]]) -> bool:
    candidates = {_norm_path(path)}
    # The OpenAPI schema lists only the stable /api/v1 routes. Older docs
    # examples use either the public /api/<path> alias or a direct backend
    # path (<path>); both map to the same /api/v1 route.
    if path.startswith("/api/v1/"):
        pass
    elif path.startswith("/api/"):
        candidates.add(_norm_path("/api/v1" + path[4:]))
    else:
        candidates.add(_norm_path("/api/v1/" + path.lstrip("/")))
    return any((method, candidate) in routes for candidate in candidates)


def test_all_relative_markdown_links_resolve():
    dead: list[str] = []
    link_re = re.compile(r"\[[^\]]*\]\(([^)#]+)(?:#[^)]*)?\)")
    for md in _markdown_files():
        for lineno, line in enumerate(md.read_text(errors="ignore").splitlines(), 1):
            for match in link_re.finditer(line):
                target = match.group(1).strip()
                if not target or re.match(r"^(https?:|mailto:)", target):
                    continue
                if not (md.parent / target).resolve().exists():
                    dead.append(f"{md}:{lineno}: {target}")
    assert dead == [], "Dead documentation links:\n" + "\n".join(dead)


def test_documented_endpoints_exist_in_app_routes():
    routes = _route_table()
    assert len(routes) > 250

    problems: list[str] = []
    seen = set()
    for md in _markdown_files():
        text = md.read_text(errors="ignore")
        for method, path in _endpoint_refs(text):
            if not _is_known_route(method, path, routes):
                key = (str(md), method, path)
                if key not in seen:
                    seen.add(key)
                    problems.append(f"{md}: {method} {path}")

    assert problems == [], (
        "Documentation references endpoints that do not exist:\n" + "\n".join(problems)
    )


def test_documented_endpoints_cover_the_checks():
    # Guard against the regex silently matching nothing (e.g. a doc rewrite in a
    # different format would otherwise make the route check vacuously green).
    total = sum(len(_endpoint_refs(md.read_text(errors="ignore"))) for md in _markdown_files())
    assert total > 150


def test_scheduled_exports_doc_matches_code():
    doc = (_find_docs_dir() / "features" / "reporting" / "scheduled-exports.md").read_text()
    flat = " ".join(doc.split())
    assert "/admin/scheduled-reports" in doc
    assert "no dedicated schedule screen" not in flat
    for endpoint in (
        "/scheduled",
        "/{report_id}/schedule",
        "/{report_id}/run-now",
        "/{report_id}/history",
    ):
        assert endpoint in doc
    # The old doc described a Schedule tab and UI-only retention/alert settings
    # that do not exist in the code.
    assert "Click **Schedule** tab" not in doc
    assert "export-history screen yet" not in flat
    assert "no download endpoint" in flat
    assert "export_failure_alert_email" not in doc
    assert "`export_retention_days`" not in doc
    # Retention helper exists but is not wired to the scheduler yet; the doc must say so.
    assert "not yet wired to a" in flat
    assert "scheduled_export_retention_days" in doc


def test_ai_assist_doc_matches_actual_routes_and_kb_loader():
    doc = (_find_docs_dir() / "development" / "ai-assist-coverage.md").read_text()
    # Endpoints listed in the active table must exist (also covered by the global
    # route test); specifically ensure the old proposed names that never existed
    # do not come back.
    for removed in (
        "/ai/assist-relationship",
        "/ai/assist-bulk-import",
        "/ai/assist-task-assignment",
        "/ai/assist-task-priority",
        "/ai/schedule-conflicts",
        "/ai/assist-ldap-filter",
        "/ai/assist-attribute-map",
        "/ai/assist-report-def",
        "/ai/assist-view-columns",
        "/ai/assist-marketplace-desc",
        "/ai/assist-category",
        "/ai/assist-webhook-config",
    ):
        assert removed not in doc, f"stale nonexistent AI endpoint in doc: {removed}"
    for actual in (
        "/ai/assist-ci-type",
        "/ai/assist-task",
        "/ai/assist-cron",
        "/ai/assist-ldap",
        "/ai/assist-report",
        "/ai/assist-marketplace",
        "/ai/assist-email-template",
        "/ai/assist-webhook",
        "/ai/validate-standards",
    ):
        assert actual in doc
    # The loader now scans the newer KB directories and normalizes domain keys.
    assert "_load_knowledge_base()" in doc
    assert "not in loader" not in doc
    assert "scheduler.cron" in doc
    assert "cmdb.ci_type_schema" in doc


def test_readme_tenant_scope_claim_matches_reality():
    readme = _find_readme().read_text()
    # N1 phase 3 added tenant_id to every remaining content table; README must say
    # the content domains are scoped and must drop the old caveat.
    assert "do not carry `tenant_id` yet" not in readme
    assert "CMDB, KB, services, schedules, fields, reports, SQL views, marketplace" in readme
    assert "GET /search" in readme


def test_visual_builder_doc_has_no_removed_endpoints_or_features():
    doc = (_find_docs_dir() / "features" / "data-explorer" / "visual-builder.md").read_text()
    for removed in (
        "/api/data-query/execute",
        "/api/data-query/saved",
        "/api/data-query/execute-saved",
        "saved_queries table",
    ):
        assert removed not in doc
    for actual in ("/api/data-query/build", "/api/data-query/tables", "/api/data-query/sql"):
        assert actual in doc
