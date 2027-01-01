"""Conditional field rules and currency validation for workflow forms."""
import pytest

from app.services.form_service import (
    FormService,
    is_field_required,
    is_field_visible,
    match_field_condition,
)


def _schema():
    return {
        "type": "object",
        "properties": {
            "tier": {"name": "tier", "type": "select", "title": "Tier", "required": True},
            "budget": {"name": "budget", "type": "currency", "title": "Budget", "currency": "USD", "required": True},
            "finance_note": {
                "name": "finance_note", "type": "string", "title": "Finance Note",
                "required": False,
                "visible_if": {"field": "tier", "operator": "equals", "value": "Strategic"},
                "required_if": {"field": "tier", "operator": "equals", "value": "Strategic"},
            },
            "approval_code": {
                "name": "approval_code", "type": "integer", "title": "Approval Code",
                "visible_if": {"field": "budget", "operator": "gte", "value": 50000},
            },
        },
        "required": ["tier", "budget"],
    }


def test_condition_operators_and_missing_values():
    data = {"tier": "Strategic", "budget": 75000, "tags": ["finance", "board"], "empty": ""}
    assert match_field_condition({"field": "tier", "operator": "equals", "value": "Strategic"}, data)
    assert match_field_condition({"field": "tier", "operator": "not_equals", "value": "Small"}, data)
    assert match_field_condition({"field": "tier", "operator": "in", "value": ["Strategic", "Core"]}, data)
    assert match_field_condition({"field": "tier", "operator": "not_in", "value": ["Small"]}, data)
    assert match_field_condition({"field": "tags", "operator": "contains", "value": "board"}, data)
    assert match_field_condition({"field": "tier", "operator": "contains", "value": "teg"}, data)
    assert match_field_condition({"field": "budget", "operator": "gt", "value": 50000}, data)
    assert match_field_condition({"field": "budget", "operator": "gte", "value": 75000}, data)
    assert match_field_condition({"field": "budget", "operator": "lt", "value": 100000}, data)
    assert match_field_condition({"field": "budget", "operator": "lte", "value": 75000}, data)
    assert match_field_condition({"field": "tier", "operator": "truthy"}, data)
    assert match_field_condition({"field": "empty", "operator": "falsy"}, data)
    # Missing/malformed conditions are false, not errors.
    assert not match_field_condition({"field": "missing", "operator": "truthy"}, data)
    assert not match_field_condition({"field": "missing", "operator": "equals", "value": "x"}, data)
    assert not match_field_condition({"field": "budget", "operator": "unknown", "value": 1}, data)
    assert not match_field_condition(None, data)
    assert not match_field_condition({"operator": "truthy"}, data)
    # Invalid numeric comparison safely returns false.
    assert not match_field_condition({"field": "tier", "operator": "gt", "value": 5}, data)


def test_visibility_and_required_helpers():
    schema = _schema()
    strategic = {"tier": "Strategic", "budget": 75000}
    small = {"tier": "Small", "budget": 1000}
    assert is_field_visible(schema["properties"]["finance_note"], strategic)
    assert not is_field_visible(schema["properties"]["finance_note"], small)
    assert is_field_required(schema["properties"]["finance_note"], strategic)
    assert not is_field_required(schema["properties"]["finance_note"], small)
    assert is_field_visible(schema["properties"]["approval_code"], strategic)
    assert not is_field_visible(schema["properties"]["approval_code"], small)


def test_submit_validation_skips_hidden_required_and_type_checks():
    service = FormService()
    schema = _schema()
    # finance_note is hidden for Small even though its required_if would fail if evaluated.
    service._validate_submission(schema, {"tier": "Small", "budget": 1000})
    # approval_code is hidden when budget < 50000, so its bad type is ignored.
    service._validate_submission(schema, {"tier": "Small", "budget": 1000, "approval_code": "not-an-int"})


def test_submit_validation_enforces_conditional_required_when_visible():
    service = FormService()
    schema = _schema()
    with pytest.raises(ValueError, match="Missing required field: finance_note"):
        service._validate_submission(schema, {"tier": "Strategic", "budget": 75000})
    service._validate_submission(
        schema, {"tier": "Strategic", "budget": 75000, "finance_note": "Board approved"}
    )


def test_submit_validation_currency_is_number():
    service = FormService()
    schema = _schema()
    service._validate_submission(schema, {"tier": "Small", "budget": 1234.56})
    service._validate_submission(schema, {"tier": "Small", "budget": 1234})
    with pytest.raises(ValueError, match="must be a number"):
        service._validate_submission(schema, {"tier": "Small", "budget": "1000"})
    with pytest.raises(ValueError, match="must be a number"):
        service._validate_submission(schema, {"tier": "Small", "budget": True})


def test_schema_accepts_currency_and_static_required_still_honored():
    service = FormService()
    service._validate_schema(_schema())
    with pytest.raises(ValueError, match="Missing required field: tier"):
        service._validate_submission(_schema(), {"budget": 100})
    with pytest.raises(ValueError, match="Missing required field: budget"):
        service._validate_submission(_schema(), {"tier": "Small"})
