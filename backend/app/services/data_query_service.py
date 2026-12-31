import csv
import io
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import and_
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func, select

from app.models.auth import AuditLog, Group, User
from app.models.cmdb import CIHistory, CIRelationship, CIType, ConfigurationItem
from app.models.custom_fields import CustomFieldDefinition
from app.models.email_trigger import EmailProcessingLog
from app.models.forms import Form, FormSubmission, FormTemplate
from app.models.marketplace import MarketplaceItem, SavedNodeTemplate
from app.models.schemas import (
    Schedule,
    StepInstance,
    Task,
    Workflow,
    WorkflowRun,
    WorkflowStep,
)

logger = logging.getLogger(__name__)

# Columns that must NEVER leave the server through an export path, regardless of
# whether a caller explicitly requests them or has table view access. This is a
# hard denylist (defense in depth) on top of the per-user field-level RBAC applied
# by ``filter_query_results``. See findings #26.
_SECRET_EXPORT_COLUMNS: frozenset = frozenset(
    {
        "password_hash",
        "ldap_dn",
        "custom_data",
        "refresh_token",
        "api_token",
        "token",
        "secret",
        "private_key",
        "auth_token",
    }
)


def tenant_condition(model: Any, tenant_id: Optional[int]):
    """Return a SQLAlchemy tenant-scope condition for ``model``, or ``None``.

    Second review H3: Data Explorer queries had no tenant filter. Most queryable
    models carry ``tenant_id`` directly. ``audit_logs`` has no tenant column, so
    it is scoped through the owning user's tenant.
    """
    if tenant_id is None:
        return None
    if hasattr(model, "tenant_id"):
        return model.tenant_id == tenant_id
    if hasattr(model, "user_id"):
        return model.user_id.in_(select(User.id).where(User.tenant_id == tenant_id))
    return None


def strip_secret_export_columns(columns: List[str]) -> List[str]:
    """Return ``columns`` with any secret/sensitive column removed.

    Pure helper so the denylist can be unit-tested without a database and reused
    by every CSV export path. Order is preserved.
    """
    return [c for c in columns if c not in _SECRET_EXPORT_COLUMNS]


# Registry of queryable tables: table_name -> (ORM model, display name)
QUERYABLE_TABLES: Dict[str, tuple] = {
    "tasks": (Task, "Tasks"),
    "workflow_runs": (WorkflowRun, "Workflow Runs"),
    "step_instances": (StepInstance, "Step Instances"),
    "users": (User, "Users"),
    "groups": (Group, "Groups"),
    "form_submissions": (FormSubmission, "Form Submissions"),
    "workflows": (Workflow, "Workflows"),
    "workflow_steps": (WorkflowStep, "Workflow Steps"),
    "forms": (Form, "Forms"),
    "schedules": (Schedule, "Schedules"),
    "ci_types": (CIType, "CI Types"),
    "configuration_items": (ConfigurationItem, "Configuration Items"),
    "ci_relationships": (CIRelationship, "CI Relationships"),
    "ci_history": (CIHistory, "CI History"),
    "audit_logs": (AuditLog, "Audit Logs"),
    "form_templates": (FormTemplate, "Form Templates"),
    "custom_field_definitions": (CustomFieldDefinition, "Custom Field Definitions"),
    "email_processing_log": (EmailProcessingLog, "Email Processing Log"),
    "marketplace_items": (MarketplaceItem, "Marketplace Items"),
    "saved_node_templates": (SavedNodeTemplate, "Saved Node Templates"),
}

# FK relationship map for chaining: (source_table, fk_column) -> (target_table, target_pk_column)
FK_MAP: List[tuple] = [
    ("tasks", "workflow_run_id", "workflow_runs", "id"),
    ("tasks", "step_id", "workflow_steps", "id"),
    ("tasks", "assigned_to_user_id", "users", "id"),
    ("tasks", "assigned_group_id", "groups", "id"),
    ("tasks", "form_id", "forms", "id"),
    ("workflow_runs", "workflow_id", "workflows", "id"),
    ("step_instances", "workflow_run_id", "workflow_runs", "id"),
    ("step_instances", "step_id", "workflow_steps", "id"),
    ("workflow_steps", "workflow_id", "workflows", "id"),
    ("form_submissions", "form_id", "forms", "id"),
    ("form_submissions", "submitted_by", "users", "id"),
    ("form_submissions", "workflow_run_id", "workflow_runs", "id"),
    ("schedules", "workflow_id", "workflows", "id"),
    ("configuration_items", "type_id", "ci_types", "id"),
    ("configuration_items", "created_by", "users", "id"),
    ("configuration_items", "updated_by", "users", "id"),
    ("ci_relationships", "source_ci_id", "configuration_items", "id"),
    ("ci_relationships", "target_ci_id", "configuration_items", "id"),
    ("ci_history", "ci_id", "configuration_items", "id"),
    ("ci_history", "changed_by", "users", "id"),
    ("audit_logs", "user_id", "users", "id"),
    ("custom_field_definitions", "created_by", "users", "id"),
    ("email_processing_log", "workflow_id", "workflows", "id"),
    ("email_processing_log", "run_id", "workflow_runs", "id"),
    ("marketplace_items", "author_id", "users", "id"),
    ("saved_node_templates", "user_id", "users", "id"),
    ("saved_node_templates", "source_marketplace_item_id", "marketplace_items", "id"),
]

# Build a lookup: (source_table, fk_column) -> (target_table, target_pk)
FK_LOOKUP: Dict[tuple, tuple] = {
    (src, fk): (tgt, tgt_pk) for src, fk, tgt, tgt_pk in FK_MAP
}

# Reverse lookup: (target_table, target_pk) -> list of (source_table, fk_column)
REVERSE_FK: Dict[tuple, List[tuple]] = {}
for src, fk, tgt, tgt_pk in FK_MAP:
    REVERSE_FK.setdefault((tgt, tgt_pk), []).append((src, fk))

ALLOWED_FIELD_TYPES = [
    "string", "number", "boolean", "date", "datetime", "text",
    "select", "email", "url", "currency", "relationship"
]


def get_native_columns(model: Any) -> List[Dict[str, str]]:
    """Return list of {name, type} for native columns on a model."""
    cols = []
    pk_cols = set(c.name for c in model.__table__.primary_key.columns)
    for col in model.__table__.columns:
        cols.append({
            "name": col.name,
            "type": str(col.type),
            "is_pk": col.primary_key or col.name in pk_cols,
        })
    return cols


def get_relationship_columns(table_name: str) -> List[Dict[str, Any]]:
    """Get available relationship columns for chaining from a given table."""
    rel_cols = []
    for (src, fk), (tgt, tgt_pk) in FK_LOOKUP.items():
        if src == table_name:
            target_model = QUERYABLE_TABLES.get(tgt, (None, None))[0]
            if target_model:
                target_native = get_native_columns(target_model)
                rel_cols.append({
                    "fk_column": fk,
                    "target_table": tgt,
                    "target_display": QUERYABLE_TABLES[tgt][1],
                    "available_columns": target_native,
                })
    return rel_cols


async def list_tables_with_fields(db: AsyncSession) -> List[Dict[str, Any]]:
    """List all queryable tables with their native columns and custom field definitions."""
    result = []
    for table_name, (model, display_name) in QUERYABLE_TABLES.items():
        errors = []
        try:
            native_cols = get_native_columns(model)
        except Exception as e:
            logger.error(f"Failed to get native columns for {table_name}: {e}")
            native_cols = []
            errors.append(f"native_columns: {e}")

        try:
            rel_cols = get_relationship_columns(table_name)
        except Exception as e:
            logger.error(f"Failed to get relationship columns for {table_name}: {e}")
            rel_cols = []
            errors.append(f"relationship_columns: {e}")

        # Get active custom fields for this table
        try:
            stmt = select(CustomFieldDefinition).where(
                CustomFieldDefinition.target_table == table_name,
                CustomFieldDefinition.is_active.is_(True)
            )
            cf_result = await db.execute(stmt)
            custom_fields = cf_result.scalars().all()
            cf_list = [
                {
                    "id": cf.id,
                    "field_key": cf.field_key,
                    "label": cf.label,
                    "field_type": cf.field_type,
                    "scope": cf.scope,
                    "scope_id": cf.scope_id,
                    "config": cf.config or {},
                }
                for cf in custom_fields
            ]
        except Exception as e:
            logger.error(f"Failed to get custom fields for {table_name}: {e}")
            cf_list = []
            errors.append(f"custom_fields: {e}")

        entry: Dict[str, Any] = {
            "table": table_name,
            "display_name": display_name,
            "native_columns": native_cols,
            "relationship_columns": rel_cols,
            "custom_fields": cf_list,
        }
        if errors:
            entry["error"] = "; ".join(errors)
        result.append(entry)
    return result


async def execute_visual_query(
    db: AsyncSession,
    table_name: str,
    filters: Optional[List[Dict[str, Any]]] = None,
    logic: str = "AND",
    sort_by: Optional[str] = None,
    sort_order: str = "asc",
    limit: int = 100,
    offset: int = 0,
    custom_field_scope_id: Optional[int] = None,
    tenant_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a visual filter query against a table.

    filters: list of {field, operator, value, is_custom, relationship_chain}
      - field: column name or custom field_key
      - operator: =, !=, >, <, >=, <=, contains, starts_with, ends_with, is_null, in
      - value: the filter value
      - is_custom: bool, True if filtering on a custom_data field
      - relationship_chain: list of {target_table, column} for chained lookups

    When ``tenant_id`` is given, rows are limited to that tenant (second review
    H3). The tenant filter is ANDed with the caller's filters and is never part
    of the user-supplied OR block.
    """
    if table_name not in QUERYABLE_TABLES:
        raise ValueError(f"Unknown table: {table_name}")

    model = QUERYABLE_TABLES[table_name][0]
    stmt = select(model)

    # Build filter conditions.
    # NOTE: values are bound via SQLAlchemy column operators (_apply_operator /
    # the _jsonb_* helpers), so there is no separate ``params`` dict here — do
    # not reintroduce a ``params``/``param_idx`` pair; it is dead code.
    conditions = []

    for f in (filters or []):
        field = f.get("field", "")
        operator = f.get("operator", "=")
        value = f.get("value")
        is_custom = f.get("is_custom", False)
        rel_chain = f.get("relationship_chain", [])

        if is_custom:
            # Filter on custom_data JSONB
            if operator == "is_null":
                conditions.append(_jsonb_key_is_null(model, field))
            elif operator == "=":
                conditions.append(_jsonb_eq(model, field, value))
            elif operator == "!=":
                conditions.append(_jsonb_neq(model, field, value))
            elif operator == "contains":
                conditions.append(_jsonb_contains(model, field, value))
            elif operator == "in":
                conditions.append(_jsonb_in(model, field, value if isinstance(value, list) else [value]))
            else:
                # For numeric operators on custom fields, cast to text comparison
                conditions.append(_jsonb_eq(model, field, value))
        elif rel_chain:
            # Relationship chain filter. ``_build_relationship_filter`` returns
            # None when the chain can't be resolved (unknown table/FK), so guard
            # with ``is not None`` — a SQLAlchemy clause can't be coerced to bool.
            cond = _build_relationship_filter(
                model, table_name, rel_chain, field, operator, value, tenant_id=tenant_id
            )
            if cond is not None:
                conditions.append(cond)
        else:
            # Native column filter
            col = getattr(model, field, None)
            if col is None:
                continue
            conditions.append(_apply_operator(col, operator, value))

    if conditions:
        if logic.upper() == "OR":
            stmt = stmt.where(sa_text(" OR ".join([str(c) for c in conditions])))
        else:
            stmt = stmt.where(*conditions)

    # Tenant isolation (second review H3), always ANDed, never part of the OR block.
    t_cond = tenant_condition(model, tenant_id)
    if t_cond is not None:
        stmt = stmt.where(t_cond)

    # Scope filter: if custom_field_scope_id is set, only include records where
    # the workflow-scoped custom fields match. This is handled at the field definition level.

    # Sorting
    if sort_by:
        col = getattr(model, sort_by, None)
        if col:
            stmt = stmt.order_by(col.desc() if sort_order == "desc" else col.asc())

    # Count total
    count_stmt = select(func.count()).select_from(stmt.subquery())
    count_result = await db.execute(count_stmt)
    total = count_result.scalar() or 0

    # Paginate
    stmt = stmt.limit(limit).offset(offset)
    result = await db.execute(stmt)
    rows = result.scalars().all()

    # Serialize rows
    items = []
    for row in rows:
        item = {}
        for col in model.__table__.columns:
            val = getattr(row, col.name, None)
            if hasattr(val, 'isoformat'):
                val = val.isoformat()
            item[col.name] = val
        items.append(item)

    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def _jsonb_key_is_null(model: Any, key: str):
    """Check if a JSONB key is null or missing."""
    data_col = model.custom_data
    return (data_col.is_(None)) | (sa_text(f"NOT {model.__tablename__}.custom_data ? :key").params(key=key))


def _jsonb_eq(model: Any, key: str, value: Any):
    """JSONB equality check."""
    if isinstance(value, bool):
        return model.custom_data[key].as_boolean() == value
    elif isinstance(value, (int, float)):
        return model.custom_data[key].as_float() == value
    else:
        return model.custom_data[key].as_string() == str(value)


def _jsonb_neq(model: Any, key: str, value: Any):
    if isinstance(value, bool):
        return model.custom_data[key].as_boolean() != value
    elif isinstance(value, (int, float)):
        return model.custom_data[key].as_float() != value
    else:
        return model.custom_data[key].as_string() != str(value)


def _jsonb_contains(model: Any, key: str, value: str):
    return model.custom_data[key].as_string().ilike(f"%{value}%")


def _jsonb_in(model: Any, key: str, values: list):
    return model.custom_data[key].as_string().in_([str(v) for v in values])


def _build_relationship_filter(
    base_model: Any, base_table: str, rel_chain: List[Dict[str, str]], field: str, operator: str, value: Any,
    tenant_id: Optional[int] = None,
):
    """Build a subquery filter for relationship chain lookups."""
    if not rel_chain:
        return None

    current_table = base_table
    current_model = base_model

    for rel in rel_chain[:-1]:
        fk_key = (current_table, rel.get("fk_column"))
        if fk_key not in FK_LOOKUP:
            return None
        tgt_table, tgt_pk = FK_LOOKUP[fk_key]
        tgt_model = QUERYABLE_TABLES.get(tgt_table, (None, None))[0]
        if not tgt_model:
            return None
        current_table = tgt_table
        current_model = tgt_model

    # Last hop
    last_rel = rel_chain[-1]
    fk_key = (current_table, last_rel.get("fk_column"))
    if fk_key not in FK_LOOKUP:
        return None
    tgt_table, tgt_pk = FK_LOOKUP[fk_key]
    tgt_model = QUERYABLE_TABLES.get(tgt_table, (None, None))[0]
    if not tgt_model:
        return None

    target_col = getattr(tgt_model, field, None)
    if not target_col:
        return None

    # Build subquery: SELECT id FROM target WHERE column operator value
    pk_col = getattr(base_model, "id", None)
    if not pk_col:
        return None

    # Walk the chain to build the join path
    sub_stmt = select(getattr(current_model, "id"))

    # Build joins from base to current
    walk_table = base_table
    walk_model = base_model
    for rel in rel_chain:
        fk_key = (walk_table, rel.get("fk_column"))
        if fk_key not in FK_LOOKUP:
            return None
        tgt_t, tgt_p = FK_LOOKUP[fk_key]
        tgt_m = QUERYABLE_TABLES.get(tgt_t, (None, None))[0]
        if not tgt_m:
            return None
        join_cond = getattr(walk_model, rel["fk_column"]) == tgt_m.id
        tc = tenant_condition(tgt_m, tenant_id)
        if tc is not None:
            join_cond = and_(join_cond, tc)
        sub_stmt = sub_stmt.join(tgt_m, join_cond)
        walk_table = tgt_t
        walk_model = tgt_m

    # Now join to the final target for the filter
    final_fk_key = (walk_table, last_rel.get("fk_column"))
    if final_fk_key in FK_LOOKUP:
        final_tgt_t, _ = FK_LOOKUP[final_fk_key]
        final_tgt_m = QUERYABLE_TABLES.get(final_tgt_t, (None, None))[0]
        if final_tgt_m:
            final_join = getattr(walk_model, last_rel["fk_column"]) == final_tgt_m.id
            tc = tenant_condition(final_tgt_m, tenant_id)
            if tc is not None:
                final_join = and_(final_join, tc)
            sub_stmt = sub_stmt.join(final_tgt_m, final_join)
            filter_col = getattr(final_tgt_m, field, target_col)
        else:
            filter_col = target_col
    else:
        filter_col = target_col

    filter_cond = _apply_operator(filter_col, operator, value)
    sub_stmt = sub_stmt.where(filter_cond)

    return pk_col.in_(sub_stmt)


def _apply_operator(col, operator: str, value: Any):
    """Apply a comparison operator to a SQLAlchemy column."""
    if operator == "=":
        return col == value
    elif operator == "!=":
        return col != value
    elif operator == ">":
        return col > value
    elif operator == "<":
        return col < value
    elif operator == ">=":
        return col >= value
    elif operator == "<=":
        return col <= value
    elif operator == "contains":
        return col.ilike(f"%{value}%")
    elif operator == "starts_with":
        return col.ilike(f"{value}%")
    elif operator == "ends_with":
        return col.ilike(f"%{value}")
    elif operator == "is_null":
        if value:
            return col.isnot(None)
        else:
            return col.is_(None)
    elif operator == "in":
        vals = value if isinstance(value, list) else [value]
        return col.in_(vals)
    else:
        return col == value


class QueryTimeoutError(Exception):
    """Raised when a raw SQL query exceeds the server-side statement timeout.

    Surfaced to callers so the endpoint returns HTTP 408 instead of a generic
    500 (findings #12 — raw-SQL DoS via e.g. ``SELECT pg_sleep(30)`` or an
    unbounded join that a client-side ``wait_for`` alone does not bound).
    """


def _is_statement_timeout(exc: BaseException) -> bool:
    """Return True if ``exc`` is a PostgreSQL ``statement_timeout`` cancellation.

    asyncpg raises ``QueryCanceled`` with SQLSTATE ``57014`` when
    ``statement_timeout`` fires; SQLAlchemy wraps it, so we inspect ``.orig``.
    """
    orig = getattr(exc, "orig", None)
    if getattr(orig, "sqlstate", None) == "57014":
        return True
    # Some asyncpg versions expose error_code instead of sqlstate.
    return getattr(orig, "error_code", None) == "57014"


def _extract_primary_table(sql: str) -> Optional[str]:
    """Best-effort primary-table extraction for a simple single-table SELECT.

    Returns None for joins/subqueries/complex queries, which are intentionally
    left unfiltered — field-level RBAC on arbitrary multi-column output is not
    reliably derivable. See findings #12.
    """
    m = re.search(r"\bFROM\s+([a-zA-Z_][a-zA-Z0-9_]*)", sql, re.IGNORECASE)
    if not m:
        return None
    table = m.group(1)
    if table.upper() in (
        "JOIN", "WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "AS", "ON", "SET",
    ):
        return None
    # Multi-table (JOIN) or subquery results mix columns from several tables, so
    # mapping output back to one permissioned table's visible set is ambiguous —
    # leave them unfiltered.
    if re.search(r"\bJOIN\b", sql, re.IGNORECASE) or re.search(r"\(\s*SELECT", sql, re.IGNORECASE):
        return None
    return table


def extract_raw_sql_tables(sql: str) -> List[str]:
    """Return table names referenced after FROM/JOIN in a raw SQL string.

    Second review H3: the raw SQL path only blocked keywords and had no table
    permission check. Names are returned de-quoted; schema-qualified names keep
    their dot (``public.users``) so callers can reject them.
    """
    ident = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*)'
    pattern = re.compile(rf'\b(?:FROM|JOIN)\s+({ident}(?:\s*\.\s*{ident})?)', re.IGNORECASE)
    tables: List[str] = []
    for match in pattern.finditer(sql):
        name = re.sub(r"\s+", "", match.group(1)).replace('"', "")
        if name and name not in tables:
            tables.append(name)
    return tables


async def _install_tenant_views(db: AsyncSession, tenant_id: int) -> None:
    """Create session temp views that hide other tenants' rows for raw SQL.

    Second review H3: arbitrary SELECT text cannot be rewritten safely, so each
    tenant-scoped queryable table is shadowed by a temp view of the same name in
    ``pg_temp`` and ``search_path`` is set to ``pg_temp, public``. Unqualified
    references in the caller's SQL then read only the active tenant's rows.
    Schema-qualified names are rejected by the endpoint before this runs.
    """
    tid = int(tenant_id)
    for table_name, (model, _display) in QUERYABLE_TABLES.items():
        if hasattr(model, "tenant_id"):
            body = f'SELECT * FROM public."{table_name}" WHERE tenant_id = {tid}'  # nosec B608 - static table list and int tenant id
        elif hasattr(model, "user_id"):
            # audit_logs: scope through the owning user's tenant.
            body = (
                f'SELECT a.* FROM public."{table_name}" a WHERE a.user_id IN '  # nosec B608 - static table list and int tenant id
                f'(SELECT id FROM public."users" WHERE tenant_id = {tid})'
            )
        else:
            continue
        await db.execute(sa_text(f'DROP VIEW IF EXISTS pg_temp."{table_name}"'))
        await db.execute(sa_text(
            f'CREATE TEMP VIEW "{table_name}" AS {body}'
        ))
    await db.execute(sa_text("SET LOCAL search_path = pg_temp, public"))


async def execute_sql_query(
    db: AsyncSession,
    sql: str,
    max_rows: int = 10000,
    user: Any = None,
    statement_timeout_ms: Optional[int] = None,
    tenant_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a read-only SQL query with safety checks.

    Safety (findings #12):
      * Only ``SELECT`` is allowed; dangerous DML/DDL keywords, comments and
        semicolons are blocked.
      * A server-side ``statement_timeout`` bounds DB CPU work (not just the
        client-side ``wait_for`` in the endpoint), so ``pg_sleep`` / unbounded
        joins are cancelled by Postgres itself rather than holding a pool slot.
      * For a simple single-table query, results are trimmed to the caller's
        visible fields via ``filter_query_results`` (field-level RBAC).
    """
    from app.core.database import QUERY_TIMEOUT

    timeout_ms = (
        statement_timeout_ms
        if statement_timeout_ms is not None
        else int(QUERY_TIMEOUT * 1000)
    )

    sql_stripped = sql.strip()

    # Safety: only allow SELECT statements
    upper = sql_stripped.upper().lstrip()
    if not upper.startswith("SELECT"):
        raise ValueError("Only SELECT queries are allowed")

    # Safety: reject dangerous patterns.
    # SQL keywords use word-boundary regex (so column names like "deletion" don't
    # trip it); comment/statement markers are matched as literal substrings. The
    # previous single-loop check treated "/*" as the regex r"\b/\*\b" — an unescaped
    # "*" quantifies the "/", matching any word-boundary adjacency, so *every*
    # query (e.g. "SELECT * FROM users") was wrongly rejected. See findings #12.
    dangerous_keywords = ["DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "CREATE", "TRUNCATE"]
    for word in dangerous_keywords:
        pattern = r'\b' + word + r'\b'
        if re.search(pattern, sql_stripped, re.IGNORECASE):
            raise ValueError(f"Query contains disallowed keyword: {word}")

    for marker in [";", "--", "/*", "*/"]:
        if marker == ";":
            if ";" in sql_stripped:
                raise ValueError("Semicolons are not allowed in queries")
        elif marker in sql_stripped:
            raise ValueError(f"Comment marker '{marker}' is not allowed")

    # Second review H3: when a tenant is given, shadow every tenant-scoped table
    # with a filtered temp view before running the caller's SQL.
    if tenant_id is not None:
        await _install_tenant_views(db, tenant_id)

    # Server-side statement timeout: bound DB CPU work regardless of client wait.
    # SET LOCAL scopes it to this transaction/connection so Postgres cancels a
    # heavy query (pg_sleep, unbounded join) itself. Non-Postgres backends that
    # don't support it simply continue without the guard.
    # SET LOCAL is a utility statement and does not accept a bound parameter:
    # ``SET LOCAL statement_timeout = $1`` fails with a syntax error and leaves
    # the transaction aborted. Inline the validated integer instead. The old
    # parameterised form was swallowed by the except below, which made every
    # raw SQL query fail on PostgreSQL with "current transaction is aborted".
    try:
        timeout_literal = int(timeout_ms)
        await db.execute(sa_text(f"SET LOCAL statement_timeout = {timeout_literal}"))
    except Exception:  # pragma: no cover - backend-dependent
        logger.debug(
            "SET LOCAL statement_timeout not supported; continuing without server-side timeout"
        )

    async def _run_limited() -> Any:
        try:
            # TextClause has no .limit(); fetch at most max_rows client-side.
            return await db.execute(sa_text(sql_stripped))
        except Exception as e:
            if _is_statement_timeout(e):
                raise QueryTimeoutError(
                    f"Query exceeded {timeout_ms}ms server-side statement timeout"
                ) from e
            raise

    result = await _run_limited()

    rows = []
    if result.returns_rows:
        columns = list(result.keys())
        fetchmany = getattr(result, "fetchmany", None)
        raw_rows = fetchmany(max_rows) if fetchmany is not None else result.fetchall()[:max_rows]
        for row in raw_rows:
            rows.append(dict(zip(columns, row)))

    # Field-level RBAC for simple single-table raw queries (findings #12).
    # Multi-table / complex queries are intentionally left unfiltered — the
    # output columns cannot be reliably mapped back to a single permissioned table.
    if user is not None:
        table = _extract_primary_table(sql_stripped)
        if table is not None:
            from app.services.query_security_service import query_security_service
            rows = await query_security_service.filter_query_results(
                db, user, table, rows, action="view"
            )

    return {
        "columns": list(result.keys()) if result.returns_rows else [],
        "items": rows,
        "total": len(rows),
    }


async def export_table_to_csv(
    db: AsyncSession,
    table_name: str,
    columns: Optional[List[str]] = None,
    limit: int = 10000,
    current_user: Any = None,
    stats: Optional[Dict[str, Any]] = None,
    tenant_id: Optional[int] = None,
) -> str:
    """Export a table to CSV string.

    Secret columns (``password_hash``, ``ldap_dn``, ``custom_data``, tokens, …)
    are always stripped even when explicitly requested (findings #26). When
    ``current_user`` is provided, field-level RBAC further trims the columns to
    those the user is allowed to see.

    G7: when *stats* is provided, the exported row count is recorded there so
    callers can alert when the hard 100k-row cap is reached. The parameter is
    optional so existing callers/tests keep their current signature.
    """
    if table_name not in QUERYABLE_TABLES:
        raise ValueError(f"Unknown table: {table_name}")

    model = QUERYABLE_TABLES[table_name][0]
    all_cols = [c.name for c in model.__table__.columns]
    export_cols = columns or all_cols
    export_cols = [c for c in export_cols if c in all_cols]
    # Hard denylist: never export sensitive columns, even if explicitly requested.
    export_cols = strip_secret_export_columns(export_cols)

    stmt = select(model)
    t_cond = tenant_condition(model, tenant_id)
    if t_cond is not None:
        stmt = stmt.where(t_cond)
    stmt = stmt.limit(limit)
    result = await db.execute(stmt)
    rows = result.scalars().all()
    if stats is not None:
        stats["row_count"] = len(rows)

    def _serialize(value: Any) -> Any:
        return value.isoformat() if hasattr(value, "isoformat") else value

    # Build dict rows so field-level RBAC can trim columns consistently with the
    # query export path.
    row_dicts = [{c: _serialize(row.__getattribute__(c)) for c in export_cols} for row in rows]

    if current_user is not None:
        from app.services.query_security_service import query_security_service
        row_dicts = await query_security_service.filter_query_results(
            db, current_user, table_name, row_dicts, "view"
        )

    # Header must match whatever columns survived filtering.
    written_cols = list(row_dicts[0].keys()) if row_dicts else export_cols

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(written_cols)
    for d in row_dicts:
        writer.writerow([d.get(c) for c in written_cols])

    return output.getvalue()


async def export_query_to_csv(
    db: AsyncSession,
    table_name: str,
    filters: Optional[List[Dict[str, Any]]] = None,
    logic: str = "AND",
    sort_by: Optional[str] = None,
    sort_order: str = "asc",
    limit: int = 10000,
    current_user: Any = None,
    stats: Optional[Dict[str, Any]] = None,
    tenant_id: Optional[int] = None,
) -> str:
    """Execute a visual query and export results to CSV.

    ``execute_visual_query`` returns every column (field-level RBAC is normally
    applied by the endpoint), so here we (1) trim to the caller's visible fields
    when ``current_user`` is given and (2) strip secret columns unconditionally
    (findings #26).
    """
    result = await execute_visual_query(
        db, table_name, filters, logic, sort_by, sort_order, limit, 0, tenant_id=tenant_id
    )

    if stats is not None:
        stats["row_count"] = len(result["items"])
    if not result["items"]:
        return ""

    items = result["items"]
    if current_user is not None:
        from app.services.query_security_service import query_security_service
        items = await query_security_service.filter_query_results(
            db, current_user, table_name, items, "view"
        )

    # Hard denylist: drop sensitive keys from every row.
    items = [
        {k: v for k, v in item.items() if k not in _SECRET_EXPORT_COLUMNS}
        for item in items
    ]

    columns = list(items[0].keys())
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(columns)

    for item in items:
        writer.writerow([
            val.isoformat() if hasattr(val, 'isoformat') else val
            for val in item.values()
        ])

    return output.getvalue()


async def update_custom_data(
    db: AsyncSession,
    table_name: str,
    record_id: int,
    field_key: str,
    value: Any,
    tenant_id: Optional[int] = None,
) -> bool:
    """Update a custom_data field on a specific record (tenant scoped when given)."""
    if table_name not in QUERYABLE_TABLES:
        raise ValueError(f"Unknown table: {table_name}")

    model = QUERYABLE_TABLES[table_name][0]
    stmt = select(model).where(model.id == record_id)
    t_cond = tenant_condition(model, tenant_id)
    if t_cond is not None:
        stmt = stmt.where(t_cond)
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()

    if not record:
        return False

    current = record.custom_data or {}
    current[field_key] = value
    record.custom_data = current

    await db.commit()
    await db.refresh(record)
    return True


async def bulk_update_custom_data(
    db: AsyncSession,
    table_name: str,
    record_ids: List[int],
    field_key: str,
    value: Any,
    tenant_id: Optional[int] = None,
) -> int:
    """Bulk update a custom_data field on multiple records (tenant scoped when given)."""
    if table_name not in QUERYABLE_TABLES:
        raise ValueError(f"Unknown table: {table_name}")

    model = QUERYABLE_TABLES[table_name][0]
    stmt = select(model).where(model.id.in_(record_ids))
    t_cond = tenant_condition(model, tenant_id)
    if t_cond is not None:
        stmt = stmt.where(t_cond)
    result = await db.execute(stmt)
    records = result.scalars().all()

    count = 0
    for record in records:
        current = record.custom_data or {}
        current[field_key] = value
        record.custom_data = current
        count += 1

    if count > 0:
        await db.commit()

    return count


async def log_custom_field_audit(
    db: AsyncSession,
    user_id: int,
    action: str,
    resource_type: str,
    resource_id: Optional[int],
    details: str,
):
    """Log a custom field change to the audit log."""
    from app.models.auth import AuditLog
    entry = AuditLog(
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    )
    db.add(entry)
    await db.commit()
