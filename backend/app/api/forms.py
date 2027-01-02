"""
Form API endpoints
"""
import os
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi import File as FileParam
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer, get_current_user, has_role
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, page_envelope
from app.models.auth import User
from app.models.forms import FormUpload
from app.models.schemas import Task, WorkflowRun
from app.services.form_service import form_service
from app.services.storage import storage
from app.services.tenant_scoping import current_tenant_id, resolve_creation_tenant_id

router = APIRouter()

UPLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "uploads", "form_uploads"
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def _contains_ref(data, stored_name: str) -> bool:
    """True if stored_name appears anywhere in nested form data (dict/list)."""
    if isinstance(data, dict):
        return any(_contains_ref(v, stored_name) for v in data.values())
    if isinstance(data, list):
        return any(_contains_ref(v, stored_name) for v in data)
    return data == stored_name


async def _file_accessible(db: AsyncSession, user: User, stored_name: str) -> bool:
    """Who may download a file:
    - admins/developers: always
    - the uploader: always
    - staff: if the file is referenced by a task assigned to them (or their group)
      or by the run of a task assigned to them
    """
    if user.role in ("admin", "developer"):
        return True

    result = await db.execute(select(FormUpload).where(FormUpload.stored_name == stored_name))
    upload = result.scalar_one_or_none()
    if not upload:
        return False
    if upload.uploaded_by is not None and upload.uploaded_by == user.id:
        return True

    if user.role != "staff":
        return False

    conditions = [Task.assigned_to_user_id == user.id]
    from app.models.auth import user_groups
    group_result = await db.execute(
        select(user_groups.c.group_id).where(user_groups.c.user_id == user.id)
    )
    group_ids = [row[0] for row in group_result.all()]
    if group_ids:
        conditions.append(Task.assigned_group_id.in_(group_ids))
    tasks_result = await db.execute(select(Task).where(or_(*conditions)))
    tasks = tasks_result.scalars().all()
    for t in tasks:
        if _contains_ref(t.task_data, stored_name) or _contains_ref(t.result_data, stored_name):
            return True
    run_ids = [t.workflow_run_id for t in tasks if t.workflow_run_id]
    if run_ids:
        runs_result = await db.execute(select(WorkflowRun).where(WorkflowRun.id.in_(run_ids)))
        for run in runs_result.scalars().all():
            if _contains_ref(run.input_data, stored_name) or _contains_ref(run.output_data, stored_name):
                return True
    return False


@router.post("/forms/upload")
async def upload_form_file(
    file: UploadFile = FileParam(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Upload an attachment for a form submission (authenticated users)"""
    try:
        content = await file.read()
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit",
            )
        # M1 fix: enforce extension allowlist + magic-byte verification.
        from app.services.upload_validation import (
            UploadValidationError,
            validate_upload,
        )
        try:
            filename = os.path.basename(file.filename or "")
            validate_upload(filename, content)
        except UploadValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))
        original = os.path.basename(file.filename or "file")
        stored = f"{uuid.uuid4().hex}_{original}"
        # Local disk (default) keeps the current path; S3 stores the key.
        await storage.write(
            os.path.join(UPLOAD_DIR, stored),
            f"form_uploads/{stored}",
            content,
            content_type=file.content_type or "application/octet-stream",
        )
        # Multi-tenancy (§3.1): assign the uploading user's tenant (or default).
        tenant_id = await resolve_creation_tenant_id(db, current_user)
        upload = FormUpload(
            original_name=original,
            stored_name=stored,
            content_type=file.content_type or "",
            size_bytes=len(content),
            uploaded_by=current_user.id,
            tenant_id=tenant_id,
        )
        db.add(upload)
        await db.commit()
        return {"filename": stored, "original_name": original}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms/download/{filename}")
async def download_form_file(
    filename: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Download an uploaded form attachment"""
    try:
        safe = os.path.basename(filename)
        if not await _file_accessible(db, current_user, safe):
            raise HTTPException(status_code=403, detail="You do not have access to this file")
        result = await db.execute(select(FormUpload).where(FormUpload.stored_name == safe))
        upload = result.scalar_one_or_none()
        download_name = upload.original_name if upload else safe
        if not storage.is_remote:
            path = os.path.join(UPLOAD_DIR, safe)
            if not os.path.exists(path):
                raise HTTPException(status_code=404, detail="File not found")
            return FileResponse(path, filename=download_name)
        content = await storage.read(safe, f"form_uploads/{safe}")
        if content is None:
            raise HTTPException(status_code=404, detail="File not found")
        media_type = (upload.content_type if upload else "") or "application/octet-stream"
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}"}
        return Response(content=content, media_type=media_type, headers=headers)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/forms")
async def create_form(
    name: str,
    description: str = "",
    schema: str = None,  # JSON string
    environment: str = "test",
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Create a new form (admin/developer only)"""
    try:
        import json
        schema_data = json.loads(schema) if schema else {}

        form = await form_service.create_form(
            db, name, description, schema_data, current_user.id, environment
        )

        return {
            "id": form.id,
            "name": form.name,
            "description": form.description,
            "schema": form.schema_json,
            "version": form.version,
            "environment": form.environment
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms")
async def list_forms(
    environment: Optional[str] = None,
    include_inactive: bool = Query(False),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(50, ge=1, le=200, description="Items per page"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List forms accessible to user with security filtering."""
    try:
        from app.services.query_security_service import query_security_service

        # Check if user has access to forms table
        has_access = await query_security_service.validate_query_access(
            db, current_user, "forms", "view"
        )

        if not has_access:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "pages": 0,
                "_security": {"access_denied": True}
            }

        result = await form_service.list_forms(db, current_user, environment, include_inactive, page, page_size)

        return {
            "items": [
                {
                    "id": f.id,
                    "name": f.name,
                    "description": f.description,
                    "version": f.version,
                    "environment": f.environment,
                    "is_published": f.is_published,
                    "is_active": f.is_active,
                    "created_at": f.created_at
                }
                for f in result["items"]
            ],
            "total": result["total"],
            "page": result["page"],
            "page_size": result["page_size"],
            "pages": result["pages"],
            "_security": {"access_granted": True}
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms/templates")
async def list_templates(
    category: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List form templates"""
    try:
        templates = await form_service.list_templates(db, category)
        from app.core.pagination import paginate_sequence

        return paginate_sequence([
            {
                "id": t.id,
                "name": t.name,
                "description": t.description,
                "category": t.category,
                "schema": t.schema_json
            }
            for t in templates
        ], page, page_size)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms/{form_id}")
async def get_form(
    form_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get form details with security filtering"""
    try:
        from app.services.query_security_service import (
            is_builtin_privileged,
            query_security_service,
        )

        form = await form_service.get_form(db, form_id)
        if not form:
            raise HTTPException(status_code=404, detail="Form not found")

        # Check if user can view this form
        has_access = await query_security_service.validate_query_access(
            db, current_user, "forms", "view"
        )
        if not has_access:
            raise HTTPException(status_code=403, detail="Access denied to this form")

        # Get visible and editable fields for this user.
        # H4 follow-up: built-in admin/developer see/edit every field. Other users
        # fail closed: an empty selection ([] from a permission row) hides every
        # field below instead of revealing the whole schema.
        if is_builtin_privileged(current_user):
            visible_fields = ["*"]
            editable_fields = ["*"]
        else:
            visible_fields = await query_security_service.get_visible_fields(
                db, current_user, "forms"
            )
            editable_fields = await query_security_service.get_editable_fields(
                db, current_user, "forms"
            )

        # Filter schema fields based on permissions
        schema = form.schema_json or {}
        if schema and "properties" in schema:
            properties = schema["properties"]
            filtered_properties = {}

            for field_name, field_def in properties.items():
                # H4 follow-up: fail closed when no fields are visible ([] must
                # not mean "all fields"). ["*"] means all fields.
                if visible_fields != ["*"] and field_name not in visible_fields:
                    continue  # Skip non-visible fields

                # Add security metadata to field definition
                field_copy = dict(field_def) if isinstance(field_def, dict) else {"type": str(field_def)}
                field_copy["_security"] = {
                    "is_visible": visible_fields == ["*"] or field_name in visible_fields,
                    "is_editable": editable_fields == ["*"] or field_name in editable_fields
                }
                filtered_properties[field_name] = field_copy

            schema["properties"] = filtered_properties

        return {
            "id": form.id,
            "name": form.name,
            "description": form.description,
            "schema": schema,
            "version": form.version,
            "environment": form.environment,
            "is_published": form.is_published,
            "_security": {
                "visible_fields": visible_fields,
                "editable_fields": editable_fields
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms/{form_id}/reference-options")
async def get_form_reference_options(
    form_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return distinct values for the 'Reference Existing' fields of a form.

    Fields with ``source == "reference"`` point at a column on another table
    (for example ``configuration_items.name``). The form renderer shows these
    values as dropdown options. Only scalar, non-empty values from the
    referenced column are returned; unknown tables or columns are skipped.
    """
    from sqlalchemy import Integer, String, Text

    from app.models.services import Service
    from app.services.data_query_service import QUERYABLE_TABLES
    from app.services.tenant_scoping import current_tenant_id

    # Services are not in the Data Explorer registry, but demo/entry forms use
    # them as a reference source (Affected Service). Add them for this endpoint.
    reference_tables = dict(QUERYABLE_TABLES)
    reference_tables.setdefault("services", (Service, "Services"))

    blocked_columns = {
        "password", "password_hash", "refresh_token", "token", "api_token",
        "auth_token", "secret", "private_key",
    }

    form = await form_service.get_form(db, form_id)
    if not form:
        raise HTTPException(status_code=404, detail="Form not found")

    properties = (form.schema_json or {}).get("properties", {})
    tenant_id = current_tenant_id(current_user)
    options: Dict[str, List[str]] = {}
    for field_name, field_def in properties.items():
        if not isinstance(field_def, dict) or field_def.get("source") != "reference":
            continue
        ref_table = field_def.get("ref_table")
        ref_column = field_def.get("ref_column")
        if not ref_table or not ref_column or ref_table not in reference_tables:
            continue
        if str(ref_column) in blocked_columns:
            continue
        model = reference_tables[ref_table][0]
        col = model.__table__.columns.get(ref_column)
        if col is None or not isinstance(col.type, (String, Text, Integer)):
            continue
        stmt = select(col).where(col.is_not(None)).distinct().order_by(col).limit(200)
        if hasattr(model, "tenant_id") and tenant_id is not None:
            stmt = stmt.where(model.tenant_id == tenant_id)
        rows = (await db.execute(stmt)).all()
        options[field_name] = [str(r[0]) for r in rows if str(r[0]).strip()]
    return {"options": options}


@router.get("/forms/{form_id}/lookup-options")
async def get_form_lookup_options(
    form_id: int,
    field: str = Query(..., description="Lookup field name in the form schema"),
    q: str = Query("", description="Search text"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Search choices for a lookup field of this form.

    Any signed-in user may call this for a field that the form itself defines as
    ``type: lookup``. That lets portal users pick a record without access to the
    free lookup directory endpoints (which stay limited to admin/developer/staff).
    Each result carries ``label`` (shown in the picker) and ``value`` (the text
    stored in the form, which the submit handler resolves to the record id).
    """
    from app.services.lookup_service import lookup_service

    form = await form_service.get_form(db, form_id)
    if not form:
        raise HTTPException(status_code=404, detail="Form not found")

    properties = (form.schema_json or {}).get("properties", {})
    field_def = properties.get(field)
    if (
        not isinstance(field_def, dict)
        or field_def.get("type") != "lookup"
        or not isinstance(field_def.get("lookup_config"), dict)
    ):
        raise HTTPException(status_code=400, detail="Field is not a lookup field")

    lookup_config = field_def["lookup_config"]
    query = (q or "").strip()
    if not query:
        return {"results": []}

    target_type = lookup_config.get("target_type", "users")
    display_field = lookup_config.get("display_field") or ""
    results: List[Dict[str, Any]] = []

    if target_type == "users":
        search_field = lookup_config.get("search_field") or "username"
        users = await lookup_service.lookup_users(db, search_field, query, 10)
        for row in users:
            label = (
                (row.get(display_field) if display_field else None)
                or row.get("full_name")
                or row.get("username")
                or row.get("email")
                or str(row.get("id"))
            )
            # Username is unique and lookup_users always matches it.
            value = row.get("username") or str(row.get("id"))
            results.append({"id": row.get("id"), "label": str(label), "value": str(value)})
    elif target_type == "ci_items":
        ci_type_key = lookup_config.get("ci_type_key") or ""
        if not ci_type_key:
            return {"results": []}
        search_field = lookup_config.get("search_field") or "name"
        items = await lookup_service.lookup_ci_items(db, ci_type_key, search_field, query, 10)
        for row in items:
            ci_data = row.get("ci_data") or {}
            label = (
                (ci_data.get(display_field) if display_field else None)
                or row.get("name")
                or str(row.get("id"))
            )
            raw = ci_data.get(search_field) if search_field else None
            if raw is None and search_field == "name":
                raw = row.get("name")
            value = str(raw) if raw is not None else (row.get("name") or str(row.get("id")))
            results.append({"id": row.get("id"), "label": str(label), "value": value})

    return {"results": results}


@router.put("/forms/{form_id}")
async def update_form(
    form_id: int,
    name: Optional[str] = None,
    description: Optional[str] = None,
    schema: Optional[str] = None,
    is_published: Optional[bool] = None,
    environment: Optional[str] = None,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Update a form (admin/developer only)"""
    try:
        kwargs = {}
        if name:
            kwargs["name"] = name
        if description:
            kwargs["description"] = description
        if schema:
            import json
            kwargs["schema_json"] = json.loads(schema)
        if is_published is not None:
            kwargs["is_published"] = is_published
        if environment:
            kwargs["environment"] = environment

        form = await form_service.update_form(db, form_id, **kwargs)

        return {
            "id": form.id,
            "name": form.name,
            "version": form.version
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/forms/{form_id}")
async def delete_form(
    form_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Deactivate a form (admin/developer only)"""
    success = await form_service.delete_form(db, form_id)
    if not success:
        raise HTTPException(status_code=404, detail="Form not found")

    return {"message": "Form deactivated successfully"}


@router.post("/forms/{form_id}/submit")
async def submit_form(
    form_id: int,
    data: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Submit data to a form"""
    try:
        # Process lookup fields before submission
        from sqlalchemy import select

        from app.models.forms import Form

        form_stmt = select(Form).where(Form.id == form_id, Form.is_active.is_(True))
        form_result = await db.execute(form_stmt)
        form = form_result.scalar_one_or_none()

        if form and form.schema_json:
            import json
            schema = json.loads(form.schema_json) if isinstance(form.schema_json, str) else form.schema_json
            properties = schema.get("properties", {})

            # Check for lookup fields and resolve them
            from app.services.lookup_service import lookup_service
            for field_name, field_def in properties.items():
                if isinstance(field_def, dict) and field_def.get("type") == "lookup" and field_def.get("lookup_config"):
                    lookup_value = data.get(field_name)
                    if lookup_value:
                        lookup_result = await lookup_service.perform_lookup(
                            db,
                            field_def["lookup_config"],
                            lookup_value
                        )
                        if lookup_result:
                            # Replace lookup field value with selected item ID
                            data[field_name] = str(lookup_result.get('id', lookup_value))

                            # Auto-fill related fields if configured
                            if field_def["lookup_config"].get("auto_fill"):
                                result_fields = field_def["lookup_config"].get("result_fields", [])
                                extracted = await lookup_service.extract_result_fields(lookup_result, result_fields)
                                for rf in result_fields:
                                    # Fill target fields that are missing or left empty
                                    # by the form renderer (all fields start as "").
                                    if rf in extracted and not data.get(rf):
                                        data[rf] = extracted[rf]

        submission = await form_service.submit_form(
            db, form_id, data, current_user.id,
            tenant_id=current_tenant_id(current_user),
        )

        return {
            "id": submission.id,
            "form_id": submission.form_id,
            "status": submission.status,
            "submitted_at": submission.created_at,
            "lookup_resolved": True
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/forms/{form_id}/submissions")
async def get_form_submissions(
    form_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get form submissions"""
    try:
        # Users can only see their own submissions unless admin
        user_id = current_user.id if not has_role(current_user, "admin") else None

        submissions = await form_service.get_submissions(
            db, form_id, user_id, limit=page_size, offset=(page - 1) * page_size
        )
        total = await form_service.count_submissions(db, form_id, user_id)

        return page_envelope(
            [
                {
                    "id": s.id,
                    "form_id": s.form_id,
                    "submitted_by": s.submitted_by,
                    "data": s.data,
                    "status": s.status,
                    "created_at": s.created_at
                }
                for s in submissions
            ],
            total,
            page,
            page_size,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/submissions/{submission_id}/status")
async def update_submission_status(
    submission_id: int,
    status: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Update submission status (admin/staff only)"""
    if current_user.role not in ["admin", "staff"]:
        raise HTTPException(status_code=403, detail="Admin or staff access required")

    try:
        submission = await form_service.update_submission_status(db, submission_id, status)

        return {
            "id": submission.id,
            "status": submission.status
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/forms/{form_id}/save-template")
async def save_as_template(
    form_id: int,
    template_name: str,
    category: str = "general",
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db)
):
    """Save a form as a template (admin/developer only)"""
    try:
        template = await form_service.save_as_template(db, form_id, template_name, category)

        return {
            "id": template.id,
            "name": template.name,
            "category": template.category
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
