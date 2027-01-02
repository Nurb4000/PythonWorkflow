"""Regression checks for T4.6: building a database from an empty state.

The full ``alembic upgrade head`` run needs PostgreSQL, so these tests pin the
migration source: the two model tables that no revision created
(``notifications`` and ``workflow_versions``) must be created by migrations, the
notifications migration must keep its ``has_table`` guard for existing
databases, and the chain must stay a single head.
"""
import re
from pathlib import Path

VERSIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _read(name: str) -> str:
    return (VERSIONS_DIR / name).read_text()


def test_notifications_migration_creates_missing_table_with_guard():
    text = _read("m9n0o1p2q3r4_add_tenant_id_to_notifications.py")
    assert "if not insp.has_table('notifications'):" in text
    assert "op.create_table(\n            'notifications'," in text
    assert "sa.ForeignKey('users.id')" in text
    assert "'is_active'" not in text  # notifications has no is_active column
    # Column add and index stay guarded so repeated/foreign runs do not fail.
    assert "if 'tenant_id' not in [c['name']" in text
    assert "if 'ix_notifications_tenant_id' not in" in text


def test_workflow_versions_migration_chains_on_head():
    text = _read("a9b8c7d6e5f4_create_workflow_versions_table.py")
    assert re.search(r"^revision: str = 'a9b8c7d6e5f4'", text, re.MULTILINE)
    assert re.search(r"^down_revision: [^=]+= 'z6a7b8c9d0e1'", text, re.MULTILINE)
    assert "if insp.has_table('workflow_versions'):" in text
    assert "op.create_table(\n        'workflow_versions'," in text
    assert "ondelete='CASCADE'" in text
    assert "idx_workflow_versions_workflow" in text


def test_every_model_table_is_created_by_a_migration():
    created = set()
    for path in VERSIONS_DIR.glob("*.py"):
        src = path.read_text()
        created |= set(re.findall(
            r"op\.create_table\(\s*['\"]([a-zA-Z0-9_]+)['\"]", src
        ))
    models = set()
    for path in (VERSIONS_DIR.parents[1] / "app" / "models").glob("*.py"):
        models |= set(re.findall(r"__tablename__\s*=\s*['\"]([a-zA-Z0-9_]+)['\"]", path.read_text()))
    assert models <= created, f"tables missing from migrations: {sorted(models - created)}"


def test_chain_has_single_head():
    revisions = {}
    for path in VERSIONS_DIR.glob("*.py"):
        src = path.read_text()
        rev = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", src, re.MULTILINE)
        down = re.search(r"^down_revision(?::[^=]+)?\s*=\s*(.+)$", src, re.MULTILINE)
        if rev:
            revisions[rev.group(1)] = down.group(1).strip() if down else None
    children = set()
    for down in revisions.values():
        if down:
            children |= set(re.findall(r"['\"]([^'\"]+)['\"]", down))
    heads = [r for r in revisions if r not in children]
    assert heads == ["et1mpl2grp3x4"], f"expected one head et1mpl2grp3x4, got {heads}"
