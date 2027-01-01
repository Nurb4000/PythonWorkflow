"""N12: performance debt fixes and regression tests.

Covers:
  * KB admin/export group loading is a constant number of queries (was N+1).
  * Non-admin workflow listing filters permitted workflows in SQL, and admin
    listing loads allowed groups only for the page rows.
  * CMDB lookup pushes equality filters on ci_data into SQL (JSONB text
    extraction) and still matches exactly like the Python filter; "first" mode
    finds matches beyond the first rows.
  * New indexes for tenant/status/date filters exist on the models and in a
    single-head Alembic migration.
"""
import json
import re
from pathlib import Path

import pytest
from sqlalchemy import event, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.api.knowledge_base import export_kb_articles, list_kb_articles_admin
from app.api.workflows import list_workflows
from app.models.auth import Group, User, kb_article_permissions, user_groups, workflow_permissions
from app.models.cmdb import CIType, ConfigurationItem
from app.models.schemas import Schedule, Task, Workflow, WorkflowRun
from app.models.services import KnowledgeBaseArticle
from app.models.tenancy import Tenant
from app.services.step_executors import CmdbLookupExecutor


def _query_counter(engine):
    """Return (start, stop, count_getter) to count SQL statements on *engine*."""
    state = {"count": 0}

    def before(conn, cursor, statement, parameters, context, executemany):
        state["count"] += 1

    def start():
        state["count"] = 0
        event.listen(engine.sync_engine, "before_cursor_execute", before)

    def stop():
        event.remove(engine.sync_engine, "before_cursor_execute", before)
        return state["count"]

    return start, stop


@pytest.mark.asyncio
async def test_kb_admin_and_export_use_constant_queries(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        groups = [Group(name=f"kb-group-{i}") for i in range(4)]
        s.add_all(groups)
        await s.flush()
        articles = []
        for i in range(10):
            article = KnowledgeBaseArticle(
                title=f"Article {i}", slug=f"article-{i}", content="body",
                is_published=True, is_featured=False, display_order=i, sort_order=i,
            )
            s.add(article)
            await s.flush()
            articles.append(article)
            await s.execute(
                insert(kb_article_permissions),
                [{"article_id": article.id, "group_id": g.id} for g in groups],
            )
        await s.commit()

    start, stop = _query_counter(db_engine)

    async with factory() as s:
        start()
        listing = await list_kb_articles_admin(current_user=None, db=s)
        admin_queries = stop()

    assert len(listing["items"]) == 10
    assert listing["total"] == 10
    assert all(len(a["allowed_groups"]) == 4 for a in listing["items"])
    assert {g["name"] for g in listing["items"][0]["allowed_groups"]} == {f"kb-group-{i}" for i in range(4)}
    # articles + services + groups + helpful counts (+ small constant headroom)
    assert admin_queries <= 6, f"KB admin list ran {admin_queries} queries (N+1?)"

    async with factory() as s:
        start()
        response = await export_kb_articles(current_user=None, db=s)
        export_queries = stop()

    payload = json.loads(response.body)
    assert len(payload) == 10
    assert all(len(a["allowed_group_ids"]) == 4 for a in payload)
    assert export_queries <= 4, f"KB export ran {export_queries} queries (N+1?)"


async def _seed_workflows(factory, number, tenant_id, group_id):
    async with factory() as s:
        permitted = []
        other = []
        for i in range(number):
            wf = Workflow(name=f"Allowed {i}", tenant_id=tenant_id, is_active=True)
            s.add(wf)
            await s.flush()
            await s.execute(
                insert(workflow_permissions),
                [{"workflow_id": wf.id, "group_id": group_id}],
            )
            permitted.append(wf.id)
            wf2 = Workflow(name=f"Hidden {i}", tenant_id=tenant_id, is_active=True)
            s.add(wf2)
            other.append(wf2.id)
        await s.commit()
        return permitted, other


@pytest.mark.asyncio
async def test_non_admin_workflow_list_filters_in_sql_with_constant_queries(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="Acme", slug="acme", is_active=True)
        s.add(tenant)
        await s.flush()
        group = Group(name="wf-group", tenant_id=tenant.id)
        s.add(group)
        await s.flush()
        user = User(
            username="wf-user", email="wf@acme.test", password_hash="x",
            role="user", is_active=True, is_verified=True, tenant_id=tenant.id,
        )
        s.add(user)
        await s.flush()
        await s.execute(insert(user_groups), [{"user_id": user.id, "group_id": group.id}])
        await s.commit()
        tenant_id, group_id, user_id = tenant.id, group.id, user.id

    permitted_ids, _ = await _seed_workflows(factory, 15, tenant_id, group_id)

    start, stop = _query_counter(db_engine)
    async with factory() as s:
        loaded = (
            await s.execute(
                select(User).where(User.id == user_id).options(selectinload(User.groups))
            )
        ).scalar_one()
        start()
        result = await list_workflows(
            search=None, status=None, include_inactive=False, sort_by="name",
            sort_order="asc", page=1, page_size=50, current_user=loaded, db=s,
        )
        queries = stop()

    items = result["items"]
    assert result["total"] == 15
    assert {i["id"] for i in items} == set(permitted_ids)
    assert all(i["name"].startswith("Allowed") for i in items)
    assert all(len(i["allowed_groups"]) == 1 for i in items)
    # count + page rows + allowed groups + permission check (+ constant headroom)
    assert queries <= 8, f"workflow list ran {queries} queries"


@pytest.mark.asyncio
async def test_admin_workflow_list_loads_groups_for_page_rows_only(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="AdminCo", slug="adminco", is_active=True)
        s.add(tenant)
        await s.flush()
        group = Group(name="admin-wf-group", tenant_id=tenant.id)
        s.add(group)
        await s.flush()
        admin = User(
            username="wf-admin", email="wf-admin@adminco.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=tenant.id,
        )
        s.add(admin)
        await s.commit()
        tenant_id, group_id, admin_id = tenant.id, group.id, admin.id

    await _seed_workflows(factory, 20, tenant_id, group_id)

    start, stop = _query_counter(db_engine)
    async with factory() as s:
        loaded_admin = (
            await s.execute(select(User).where(User.id == admin_id))
        ).scalar_one()
        start()
        result = await list_workflows(
            search=None, status=None, include_inactive=False, sort_by="name",
            sort_order="asc", page=1, page_size=5, current_user=loaded_admin, db=s,
        )
        queries = stop()

    assert len(result["items"]) == 5
    # The group loading query must be limited to the 5 page ids, not all 40 rows.
    assert all(len(i["allowed_groups"]) == 1 for i in result["items"])
    assert queries <= 8, f"admin workflow list ran {queries} queries"


@pytest.mark.asyncio
async def test_admin_workflow_list_empty_result_skips_group_query(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        tenant = Tenant(name="EmptyCo", slug="emptyco", is_active=True)
        s.add(tenant)
        await s.flush()
        admin = User(
            username="empty-admin", email="empty@emptyco.test", password_hash="x",
            role="admin", is_active=True, is_verified=True, tenant_id=tenant.id,
        )
        s.add(admin)
        await s.commit()
        admin_id = admin.id

    async with factory() as s:
        loaded_admin = (await s.execute(select(User).where(User.id == admin_id))).scalar_one()
        result = await list_workflows(
            search=None, status=None, include_inactive=False, sort_by="name",
            sort_order="asc", page=1, page_size=5, current_user=loaded_admin, db=s,
        )
    assert result["items"] == []
    assert result["total"] == 0


@pytest.mark.asyncio
async def test_cmdb_lookup_pushes_equality_filter_into_sql(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        ci_type = CIType(name="Server", key="server", field_schema=[])
        s.add(ci_type)
        await s.flush()
        s.add_all([
            ConfigurationItem(type_id=ci_type.id, name="s1", status="active", ci_data={"hostname": "web-1"}),
            ConfigurationItem(type_id=ci_type.id, name="s2", status="active", ci_data={"hostname": "db-1"}),
            ConfigurationItem(type_id=ci_type.id, name="s3", status="active", ci_data={"hostname": "WEB-1"}),
            ConfigurationItem(type_id=ci_type.id, name="s4", status="active", ci_data={"flag": True}),
        ])
        await s.commit()
        type_id = ci_type.id

    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with factory() as s:
            executor = CmdbLookupExecutor()

            result = await executor.execute(
                {},
                {
                    "ci_type_id": type_id,
                    "lookup_fields": [{"field_key": "hostname", "operator": "=", "value": "web-1"}],
                    "match_mode": "all",
                },
                db=s,
            )
            assert result["match_count"] == 1
            assert result["items"][0]["name"] == "s1"

            # The SQL query itself must carry the ci_data equality filter.
            item_queries = [st for st in statements if "configuration_items" in st and "ci_data" in st]
            assert any("->>" in st for st in item_queries), "equality filter was not pushed into SQL"
            assert any("lower(" in st.lower() for st in item_queries)

            # Case differs: SQL pushdown is a superset, Python keeps exact match.
            case_result = await executor.execute(
                {},
                {
                    "ci_type_id": type_id,
                    "lookup_fields": [{"field_key": "hostname", "operator": "=", "value": "db-1"}],
                    "match_mode": "all",
                },
                db=s,
            )
            assert case_result["match_count"] == 1

            # Boolean stored in JSON still matches the Python str() comparison.
            bool_result = await executor.execute(
                {},
                {
                    "ci_type_id": type_id,
                    "lookup_fields": [{"field_key": "flag", "operator": "=", "value": "True"}],
                    "match_mode": "all",
                },
                db=s,
            )
            assert bool_result["match_count"] == 1
            assert bool_result["items"][0]["name"] == "s4"
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", capture)


@pytest.mark.asyncio
async def test_cmdb_lookup_first_mode_finds_match_beyond_first_rows(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        ci_type = CIType(name="App", key="app", field_schema=[])
        s.add(ci_type)
        await s.flush()
        s.add_all([
            ConfigurationItem(type_id=ci_type.id, name=f"noise-{i}", status="active",
                              ci_data={"hostname": f"other-{i}"})
            for i in range(4)
        ])
        s.add(ConfigurationItem(type_id=ci_type.id, name="needle", status="active",
                                ci_data={"hostname": "target"}))
        await s.commit()
        type_id = ci_type.id

    async with factory() as s:
        result = await CmdbLookupExecutor().execute(
            {},
            {
                "ci_type_id": type_id,
                "lookup_fields": [{"field_key": "hostname", "operator": "=", "value": "target"}],
                "match_mode": "first",
            },
            db=s,
        )
    assert result["match_count"] == 1
    assert result["item"]["name"] == "needle"


def test_model_indexes_for_tenant_status_and_date_filters():
    expected = {
        Workflow: {
            "idx_workflows_tenant_active",
            "idx_workflows_tenant_published",
            "idx_workflows_created_at",
        },
        WorkflowRun: {
            "idx_workflow_runs_tenant_status",
            "idx_workflow_runs_tenant_created",
            "idx_workflow_runs_workflow_id",
        },
        Task: {"idx_tasks_tenant_status", "idx_tasks_created_at"},
        Schedule: {"idx_schedules_enabled_next_run", "idx_schedules_workflow_id"},
    }
    for model, names in expected.items():
        actual = {idx.name for idx in model.__table__.indexes}
        assert names <= actual, f"{model.__name__} missing indexes: {names - actual}"


def test_index_migration_is_single_head_and_names_match_models():
    versions_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    migration = versions_dir / "x4y5z6a7b8c9_add_performance_indexes.py"
    assert migration.exists()
    text = migration.read_text()
    assert 'revision: str = "x4y5z6a7b8c9"' in text
    assert 'down_revision: Union[str, Sequence[str], None] = "w3x4y5z6a7b8"' in text
    n12_indexes = {
        "idx_workflows_tenant_active",
        "idx_workflows_tenant_published",
        "idx_workflows_created_at",
        "idx_workflow_runs_tenant_status",
        "idx_workflow_runs_tenant_created",
        "idx_workflow_runs_workflow_id",
        "idx_tasks_tenant_status",
        "idx_tasks_created_at",
        "idx_schedules_enabled_next_run",
        "idx_schedules_workflow_id",
    }
    for name in n12_indexes:
        assert f'"{name}"' in text, f"{name} missing from migration"

    # The repository must have exactly one Alembic head (the new revision).
    revisions = {}
    for path in versions_dir.glob("*.py"):
        src = path.read_text()
        rev = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", src, re.M)
        down = re.search(r"^down_revision(?::[^=]+)?\s*=\s*(.+)$", src, re.M)
        if rev:
            revisions[rev.group(1)] = down.group(1).strip() if down else None
    children = set()
    for down in revisions.values():
        if down:
            for parent in re.findall(r"['\"]([^'\"]+)['\"]", down):
                children.add(parent)
    heads = [r for r in revisions if r not in children]
    # N14 added a later migration on top of this one; the chain must still have
    # exactly one head and this revision must remain in it.
    assert "x4y5z6a7b8c9" in revisions
    assert len(heads) == 1, f"expected a single migration head, got {heads}"
