"""
Form management service
"""
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import User
from app.models.forms import Form, FormSubmission, FormTemplate
from app.services.tenant_scoping import resolve_creation_tenant_id, scope_current_tenant

logger = logging.getLogger(__name__)


VALID_FIELD_TYPES = [
    "string", "number", "integer", "boolean", "object", "array",
    "email", "textarea", "select", "info", "currency",
    "date", "date-time", "file",
]

CONDITION_OPERATORS = {
    "equals", "not_equals", "in", "not_in", "contains",
    "gt", "gte", "lt", "lte", "truthy", "falsy",
}


def _values_equal(actual: Any, expected: Any) -> bool:
    """Compare a form value to a condition value, with numeric tolerance."""
    if actual == expected:
        return True
    if isinstance(actual, bool) or isinstance(expected, bool):
        return False
    try:
        return float(actual) == float(expected)
    except (TypeError, ValueError):
        return False


def match_field_condition(condition: Any, data: Dict[str, Any]) -> bool:
    """Evaluate a form field condition safely.

    Condition shape: ``{"field": "tier", "operator": "equals", "value": "Gold"}``.
    Missing fields and malformed conditions return False; they never raise.
    """
    if not isinstance(condition, dict):
        return False
    field = condition.get("field")
    operator = condition.get("operator")
    expected = condition.get("value")
    if not isinstance(field, str) or operator not in CONDITION_OPERATORS:
        return False
    actual = data.get(field, "")
    if actual is None:
        actual = ""
    if operator == "equals":
        return _values_equal(actual, expected)
    if operator == "not_equals":
        return not _values_equal(actual, expected)
    if operator in ("in", "not_in"):
        if not isinstance(expected, (list, tuple, set)):
            return False
        found = any(_values_equal(actual, item) for item in expected)
        return found if operator == "in" else not found
    if operator == "contains":
        if isinstance(actual, str):
            return str(expected) in actual
        if isinstance(actual, (list, tuple, set)):
            return any(_values_equal(item, expected) for item in actual)
        if isinstance(actual, dict):
            return expected in actual
        return False
    if operator in ("gt", "gte", "lt", "lte"):
        try:
            left, right = float(actual), float(expected)
        except (TypeError, ValueError):
            return False
        if operator == "gt":
            return left > right
        if operator == "gte":
            return left >= right
        if operator == "lt":
            return left < right
        return left <= right
    if operator == "truthy":
        return bool(actual)
    if operator == "falsy":
        return not bool(actual)
    return False


def is_field_visible(field_def: Dict[str, Any], data: Dict[str, Any]) -> bool:
    """Return whether a field should be shown for this form data."""
    if not isinstance(field_def, dict) or "visible_if" not in field_def:
        return True
    condition = field_def.get("visible_if")
    if condition in (None, {}):
        return True
    return match_field_condition(condition, data)


def is_field_required(field_def: Dict[str, Any], data: Dict[str, Any]) -> bool:
    """Return whether a visible field is required for this form data."""
    if not isinstance(field_def, dict):
        return False
    if field_def.get("required"):
        return True
    condition = field_def.get("required_if")
    if condition in (None, {}):
        return False
    return match_field_condition(condition, data)

STRING_FIELD_TYPES = {"string", "email", "textarea", "select", "info", "date", "date-time", "file"}


class FormService:
    """Manage forms, submissions, and templates"""

    async def create_form(self, db: AsyncSession, name: str, description: str,
                         schema: Dict[str, Any], user_id: int, environment: str = "test") -> Form:
        """Create a new form"""

        # Validate schema
        self._validate_schema(schema)

        # Multi-tenancy (§3.1): assign the creating user's tenant (or default).
        creator = await db.execute(select(User).where(User.id == user_id))
        tenant_id = await resolve_creation_tenant_id(db, creator.scalar_one_or_none())

        form = Form(
            name=name,
            description=description,
            schema_json=schema,
            version=1,
            created_by=user_id,
            environment=environment,
            tenant_id=tenant_id
        )

        db.add(form)
        await db.commit()
        await db.refresh(form)

        logger.info(f"Created form: {name} (ID: {form.id})")
        return form

    async def update_form(self, db: AsyncSession, form_id: int, **kwargs) -> Form:
        """Update a form"""
        stmt = select(Form).where(Form.id == form_id)
        result = await db.execute(stmt)
        form = result.scalar_one_or_none()

        if not form:
            raise ValueError(f"Form {form_id} not found")

        allowed_fields = ['name', 'description', 'schema_json', 'is_active', 'environment', 'is_published']
        for field in allowed_fields:
            if field in kwargs:
                setattr(form, field, kwargs[field])

        form.version += 1
        await db.commit()
        await db.refresh(form)

        logger.info(f"Updated form: {form.name} (ID: {form.id})")
        return form

    async def delete_form(self, db: AsyncSession, form_id: int) -> bool:
        """Deactivate a form (soft-delete)"""
        stmt = select(Form).where(Form.id == form_id)
        result = await db.execute(stmt)
        form = result.scalar_one_or_none()

        if not form:
            return False

        form.is_active = False
        await db.commit()
        return True

    async def get_form(self, db: AsyncSession, form_id: int) -> Optional[Form]:
        """Get form by ID"""
        stmt = select(Form).where(Form.id == form_id)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_forms(self, db: AsyncSession, user: User, environment: Optional[str] = None, include_inactive: bool = False, page: int = 1, page_size: int = 50) -> dict:
        """List forms accessible to user with pagination"""

        if user.role in ("admin", "developer"):
            stmt = select(Form)
            if not include_inactive:
                stmt = stmt.where(Form.is_active.is_(True))
            if environment:
                stmt = stmt.where(Form.environment == environment)
        else:
            # Non-developer users can only see published forms in production
            stmt = select(Form).where(
                Form.is_published.is_(True),
                Form.environment == "production",
                Form.is_active.is_(True)
            )

        # Tenant isolation (§3.1): never return another tenant's forms.
        stmt = scope_current_tenant(db, stmt, user)

        # A2: pagination
        offset = (page - 1) * page_size
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await db.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.offset(offset).limit(page_size)
        result = await db.execute(stmt)
        forms = result.scalars().all()

        return {
            "items": forms,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size if total else 0
        }

    async def submit_form(self, db: AsyncSession, form_id: int, data: Dict[str, Any],
                         user_id: Optional[int] = None,
                         commit: bool = True,
                         tenant_id: Optional[int] = None) -> FormSubmission:
        """Submit data to a form.

        ``commit=False`` leaves the transaction open so workflow steps can keep
        the submission in the step's own session/transaction (low finding:
        FormExecutor committed on its own session outside the step).
        """

        # Get form and validate data against schema
        stmt = select(Form).where(Form.id == form_id, Form.is_active.is_(True), Form.is_published.is_(True))
        result = await db.execute(stmt)
        form = result.scalar_one_or_none()

        if not form:
            raise ValueError(f"Form {form_id} not found, inactive, or not published")

        # C2: Resolve field library references in schema
        schema = form.schema_json
        properties = schema.get("properties", {})
        ref_keys = []
        for field_name, field_def in properties.items():
            if isinstance(field_def, dict) and "$ref" in field_def:
                ref = field_def["$ref"]
                if ref.startswith("field:"):
                    ref_keys.append(ref[6:])  # Extract key from "field:key"

        if ref_keys:
            from app.services.field_library_service import (
                get_field_definitions_map,
                resolve_schema_refs,
            )
            # Scope field library lookup to the caller's tenant. Fall back to
            # the form's own tenant when the caller did not pass one (for
            # example a run step with no user context).
            field_tenant_id = tenant_id if tenant_id is not None else form.tenant_id
            field_defs = await get_field_definitions_map(
                db, ref_keys, tenant_id=field_tenant_id
            )
            schema = resolve_schema_refs(schema, field_defs)
            form.schema_json = schema  # Update for validation

        # Validate submission data
        self._validate_submission(schema, data)

        # Handle reference fields - save values back to source table
        properties = form.schema_json.get("properties", {})
        for field_name, field_def in properties.items():
            if field_def.get("source") == "reference" and field_name in data:
                ref_table = field_def.get("ref_table")
                ref_column = field_def.get("ref_column")
                # Look for ref_record_id in submission data (prefixed with __ref_)
                ref_key = f"__ref_{field_name}"
                ref_record_id = data.get(ref_key) or field_def.get("ref_record_id")
                if ref_table and ref_column and ref_record_id:
                    from app.services.data_query_service import QUERYABLE_TABLES
                    if ref_table in QUERYABLE_TABLES:
                        model = QUERYABLE_TABLES[ref_table][0]
                        # M5 residual: only write to a column that actually exists on the
                        # target model. `ref_column` is sourced from the (developer-authored)
                        # form schema, so a typo or crafted schema could otherwise point the
                        # writeback at the wrong/nonexistent column (or raise AttributeError).
                        valid_columns = set(model.__table__.columns.keys())
                        if ref_column not in valid_columns:
                            logger.warning(
                                f"Reference field '{field_name}' targets unknown column "
                                f"{ref_table}.{ref_column}; skipping writeback"
                            )
                            continue
                        stmt = select(model).where(model.id == ref_record_id)
                        result = await db.execute(stmt)
                        record = result.scalar_one_or_none()
                        if record:
                            setattr(record, ref_column, data[field_name])
                            logger.info(f"Saved reference field '{field_name}' to {ref_table}.{ref_column} for record {ref_record_id}")

        submission = FormSubmission(
            form_id=form_id,
            submitted_by=user_id,
            data=data,
            status="submitted",
            tenant_id=form.tenant_id
        )

        db.add(submission)
        if commit:
            await db.commit()
            await db.refresh(submission)
        else:
            await db.flush()

        logger.info(f"Form submission: {form.name} (ID: {submission.id})")
        return submission

    async def get_submissions(self, db: AsyncSession, form_id: int,
                            user_id: Optional[int] = None, limit: int = 100,
                            run_id: Optional[int] = None, offset: int = 0) -> List[FormSubmission]:
        """Get form submissions. ``run_id`` keeps only submissions of one workflow run."""

        stmt = select(FormSubmission).where(FormSubmission.form_id == form_id)

        if user_id:
            stmt = stmt.where(FormSubmission.submitted_by == user_id)
        if run_id is not None:
            # Engine item 7: scope to the calling run so a shared form never
            # returns another run's (or another tenant's) submission.
            stmt = stmt.where(FormSubmission.workflow_run_id == run_id)

        stmt = stmt.order_by(FormSubmission.created_at.desc()).offset(offset).limit(limit)

        result = await db.execute(stmt)
        return result.scalars().all()

    async def count_submissions(self, db: AsyncSession, form_id: int,
                                user_id: Optional[int] = None,
                                run_id: Optional[int] = None) -> int:
        """Count form submissions matching the same filters as get_submissions."""
        from sqlalchemy import func as sql_func

        stmt = select(sql_func.count()).select_from(FormSubmission).where(
            FormSubmission.form_id == form_id
        )
        if user_id:
            stmt = stmt.where(FormSubmission.submitted_by == user_id)
        if run_id is not None:
            stmt = stmt.where(FormSubmission.workflow_run_id == run_id)
        result = await db.execute(stmt)
        return result.scalar_one()

    async def update_submission_status(self, db: AsyncSession, submission_id: int, status: str) -> FormSubmission:
        """Update submission status (approved/rejected)"""
        stmt = select(FormSubmission).where(FormSubmission.id == submission_id)
        result = await db.execute(stmt)
        submission = result.scalar_one_or_none()

        if not submission:
            raise ValueError(f"Submission {submission_id} not found")

        if status not in ["submitted", "approved", "rejected"]:
            raise ValueError(f"Invalid status: {status}")

        submission.status = status
        await db.commit()
        await db.refresh(submission)

        return submission

    async def create_template(self, db: AsyncSession, name: str, description: str,
                            schema: Dict[str, Any], category: str = "general") -> FormTemplate:
        """Create a form template"""

        # Templates are reusable across tenants; assign the default tenant.
        tenant_id = await resolve_creation_tenant_id(db, None)
        template = FormTemplate(
            name=name,
            description=description,
            schema_json=schema,
            category=category,
            tenant_id=tenant_id
        )

        db.add(template)
        await db.commit()
        await db.refresh(template)

        logger.info(f"Created form template: {name}")
        return template

    async def list_templates(self, db: AsyncSession, category: Optional[str] = None) -> List[FormTemplate]:
        """List form templates"""
        stmt = select(FormTemplate).where(FormTemplate.is_active.is_(True))

        if category:
            stmt = stmt.where(FormTemplate.category == category)

        result = await db.execute(stmt)
        return result.scalars().all()

    async def save_as_template(self, db: AsyncSession, form_id: int, template_name: str,
                              category: str = "general") -> FormTemplate:
        """Save a form as a template"""
        form = await self.get_form(db, form_id)
        if not form:
            raise ValueError(f"Form {form_id} not found")

        template = await self.create_template(db, template_name, form.description, form.schema_json, category)
        logger.info(f"Saved form {form.name} as template: {template_name}")
        return template

    def _validate_schema(self, schema: Dict[str, Any]) -> None:
        """Validate form schema"""
        if schema.get("type") != "object":
            raise ValueError("Form schema must have type 'object'")

        if "properties" not in schema:
            raise ValueError("Form schema must have 'properties'")

        for field_name, field_def in schema["properties"].items():
            if "type" not in field_def:
                raise ValueError(f"Field '{field_name}' must have a 'type'")
            if field_def["type"] not in VALID_FIELD_TYPES:
                raise ValueError(f"Field '{field_name}' has invalid type: {field_def['type']}")

    def _validate_submission(self, schema: Dict[str, Any], data: Dict[str, Any]) -> None:
        """Validate submission data against schema.

        Hidden fields (``visible_if`` false) are not required and their values
        are not type-checked. Visible fields enforce static ``required`` and
        matching ``required_if`` rules. ``currency`` is validated as a number.
        """
        properties = schema.get("properties", {})
        required_fields = schema.get("required", [])

        def _is_missing(field_name: str) -> bool:
            if field_name not in data:
                return True
            value = data.get(field_name)
            return value is None or (isinstance(value, str) and value.strip() == "")

        # Check required fields only when the field is visible.
        checked: set[str] = set()
        for field_name in required_fields:
            field_def = properties.get(field_name, {})
            if not is_field_visible(field_def, data):
                continue
            checked.add(field_name)
            if _is_missing(field_name):
                raise ValueError(f"Missing required field: {field_name}")

        for field_name, field_def in properties.items():
            if field_name in checked or not isinstance(field_def, dict):
                continue
            if not is_field_visible(field_def, data):
                continue
            if is_field_required(field_def, data) and _is_missing(field_name):
                raise ValueError(f"Missing required field: {field_name}")

        # Validate field types for visible fields only.
        for field_name, value in data.items():
            if field_name not in properties:
                continue
            field_def = properties[field_name]
            if not isinstance(field_def, dict) or not is_field_visible(field_def, data):
                continue
            expected_type = field_def.get("type")
            if expected_type in STRING_FIELD_TYPES and not isinstance(value, str):
                raise ValueError(f"Field '{field_name}' must be a string")
            elif expected_type in ("number", "currency") and (not isinstance(value, (int, float)) or isinstance(value, bool)):
                raise ValueError(f"Field '{field_name}' must be a number")
            elif expected_type == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
                raise ValueError(f"Field '{field_name}' must be an integer")
            elif expected_type == "boolean" and not isinstance(value, bool):
                raise ValueError(f"Field '{field_name}' must be a boolean")


# Singleton instance
form_service = FormService()
