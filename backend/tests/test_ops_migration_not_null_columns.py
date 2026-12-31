"""Ops #11: new NOT NULL columns on existing tables need a default or backfill.

A migration that adds a NOT NULL column to a table with existing rows fails, or
leaves old rows invalid, unless the column has a server default or a backfill.
This test scans the ``upgrade()`` function of every Alembic revision:

- ``op.add_column(..., sa.Column(..., nullable=False))`` must give the column
  a ``server_default`` (PostgreSQL fills existing rows before NOT NULL).
- ``op.alter_column(..., nullable=False)`` must have a ``server_default`` or an
  ``UPDATE`` backfill earlier in the same ``upgrade()`` function.

New tables created with ``op.create_table`` are empty and are not checked.
Downgrade functions are not checked.
"""
import ast
import re
from pathlib import Path

VERSIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _find_upgrade(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            return node
    return None


def _false_keyword(call: ast.Call, name: str) -> bool:
    for kw in call.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant) and kw.value.value is False:
            return True
    return False


def _has_keyword(call: ast.Call, name: str) -> bool:
    return any(kw.arg == name for kw in call.keywords)


def find_not_null_problems(source: str, filename: str = "<string>"):
    """Return a list of problems in one migration source."""
    tree = ast.parse(source)
    upgrade = _find_upgrade(tree)
    if upgrade is None:
        return []
    lines = source.splitlines()
    upgrade_start = upgrade.lineno - 1
    problems = []
    for node in ast.walk(upgrade):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        attr = node.func.attr
        if attr == "add_column":
            column = None
            for arg in node.args:
                if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) \
                        and arg.func.attr == "Column":
                    column = arg
                    break
            if column is None or not _false_keyword(column, "nullable"):
                continue
            if not _has_keyword(column, "server_default"):
                problems.append(
                    f"{filename}:{node.lineno} add_column with nullable=False "
                    "has no server_default"
                )
        elif attr == "alter_column":
            if not _false_keyword(node, "nullable"):
                continue
            if _has_keyword(node, "server_default"):
                continue
            before = "\n".join(lines[upgrade_start:node.lineno - 1])
            if not re.search(r"\bUPDATE\b", before):
                problems.append(
                    f"{filename}:{node.lineno} alter_column to nullable=False "
                    "has no server_default or earlier UPDATE backfill"
                )
    return problems


def _all_migration_sources():
    return {
        path.name: path.read_text()
        for path in sorted(VERSIONS_DIR.glob("*.py"))
    }


def test_existing_migrations_add_not_null_columns_safely():
    sources = _all_migration_sources()
    assert sources, "no migration files found"
    problems = []
    for name, source in sources.items():
        problems.extend(find_not_null_problems(source, name))
    assert problems == [], "unsafe NOT NULL migrations:\n" + "\n".join(problems)


def test_detector_flags_add_column_without_server_default():
    source = """
from alembic import op
import sqlalchemy as sa

def upgrade():
    op.add_column('things', sa.Column('flag', sa.Boolean(), nullable=False))
"""
    problems = find_not_null_problems(source, "m.py")
    assert len(problems) == 1
    assert "server_default" in problems[0]


def test_detector_accepts_add_column_with_server_default():
    source = """
from alembic import op
import sqlalchemy as sa

def upgrade():
    op.add_column('things', sa.Column('flag', sa.Boolean(), server_default=sa.text('false'), nullable=False))
"""
    assert find_not_null_problems(source) == []


def test_detector_flags_alter_without_backfill():
    source = """
from alembic import op
import sqlalchemy as sa

def upgrade():
    op.add_column('things', sa.Column('owner_id', sa.Integer(), nullable=True))
    op.alter_column('things', 'owner_id', nullable=False)
"""
    problems = find_not_null_problems(source, "m.py")
    assert len(problems) == 1
    assert "backfill" in problems[0]


def test_detector_accepts_alter_after_update_backfill():
    source = """
from alembic import op
import sqlalchemy as sa

def upgrade():
    conn = op.get_bind()
    op.add_column('things', sa.Column('owner_id', sa.Integer(), nullable=True))
    conn.execute(sa.text("UPDATE things SET owner_id = 1 WHERE owner_id IS NULL"))
    op.alter_column('things', 'owner_id', nullable=False)
"""
    assert find_not_null_problems(source) == []


def test_detector_ignores_downgrade_not_null():
    source = """
from alembic import op
import sqlalchemy as sa

def upgrade():
    op.add_column('things', sa.Column('owner_id', sa.Integer(), nullable=True))

def downgrade():
    op.alter_column('things', 'owner_id', nullable=False)
    op.drop_column('things', 'owner_id')
"""
    assert find_not_null_problems(source) == []
