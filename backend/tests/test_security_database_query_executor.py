"""Engine item 6: DatabaseQueryExecutor identifier checks and SELECT rows.

Before:
  * SELECT/UPDATE/DELETE ``conditions`` keys and UPDATE ``data`` keys were
    interpolated into SQL without any validation (INSERT/UPSERT were checked).
  * Any valid identifier was accepted as a table, including sensitive tables
    such as ``api_tokens`` or ``system_settings``.
  * SELECT returned only ``rows_affected``/``sql``, never the rows, so a
    query step could not pass data downstream.
"""
import pytest

from app.models.auth import User
from app.services.step_executors import DatabaseQueryExecutor


def _run(input_data, definition, db=None):
    return DatabaseQueryExecutor().execute(input_data, definition, db=db)


@pytest.mark.asyncio
async def test_select_rejects_injected_condition_key():
    with pytest.raises(ValueError, match="Invalid column name"):
        await _run(
            {"x": 1},
            {
                "type": "select",
                "table": "users",
                "conditions": {"id = 1; DROP TABLE users--": "$input.x"},
            },
        )


@pytest.mark.asyncio
async def test_update_rejects_injected_data_and_condition_keys():
    with pytest.raises(ValueError, match="Invalid column name"):
        await _run(
            {},
            {
                "type": "update",
                "table": "users",
                "data": {"role = 'admin'--": "x"},
                "conditions": {"id": 1},
            },
        )
    with pytest.raises(ValueError, match="Invalid column name"):
        await _run(
            {},
            {
                "type": "update",
                "table": "users",
                "data": {"role": "user"},
                "conditions": {"1=1 OR id": 1},
            },
        )


@pytest.mark.asyncio
async def test_delete_rejects_injected_condition_key():
    with pytest.raises(ValueError, match="Invalid column name"):
        await _run(
            {},
            {"type": "delete", "table": "users", "conditions": {"id OR 1=1": 1}},
        )


@pytest.mark.asyncio
async def test_select_rejects_table_outside_queryable_list():
    with pytest.raises(ValueError, match="Table not allowed"):
        await _run({}, {"type": "select", "table": "api_tokens"})
    with pytest.raises(ValueError, match="Table not allowed"):
        await _run({}, {"type": "select", "table": "system_settings"})


@pytest.mark.asyncio
async def test_select_rejects_leading_digit_identifier():
    with pytest.raises(ValueError, match="Invalid table name"):
        await _run({}, {"type": "select", "table": "1users"})
    with pytest.raises(ValueError, match="Invalid column name"):
        await _run(
            {},
            {"type": "select", "table": "users", "conditions": {"1id": 1}},
        )


@pytest.mark.asyncio
async def test_select_returns_rows_from_real_db(db_session):
    db_session.add(User(username="dq_rows_a", email="dq_rows_a@test.local",
                        password_hash="x", role="user"))
    db_session.add(User(username="dq_rows_b", email="dq_rows_b@test.local",
                        password_hash="x", role="user"))
    await db_session.flush()

    result = await _run(
        {},
        {
            "type": "select",
            "table": "users",
            "columns": "username, role",
            "conditions": {"role": "user"},
        },
        db=db_session,
    )
    assert result["row_count"] >= 2
    assert result["truncated"] is False
    usernames = {r["username"] for r in result["rows"]}
    assert {"dq_rows_a", "dq_rows_b"} <= usernames
    assert all(set(r.keys()) == {"username", "role"} for r in result["rows"])


@pytest.mark.asyncio
async def test_select_without_db_returns_empty_rows():
    result = await _run(
        {"id": 1}, {"type": "select", "table": "users", "conditions": {"id": "$input.id"}}
    )
    assert result["rows"] == []
    assert result["row_count"] == 0
