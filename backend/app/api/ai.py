"""
API endpoints for AI-powered generation and assistance
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from app.api.auth import get_current_developer
from app.core.config import settings as app_settings
from app.models.auth import User
from app.services.ai_service import (
    ai_provider_chain,
    ai_service,
    get_current_ai_provider,
    reset_current_ai_provider,
)
from app.services.ai_usage_service import AIUsageLimitError, ai_usage


class AIRoute(APIRoute):
    """Attach the provider that served each AI request (M8), additively.

    A response header keeps every existing response body/field unchanged while
    making fallback attribution visible to clients and support staff.
    """

    def get_route_handler(self):
        original = super().get_route_handler()

        async def with_provider(request):
            reset_current_ai_provider()
            response = await original(request)
            provider = get_current_ai_provider()
            if provider:
                response.headers["X-AI-Provider"] = provider
            return response

        return with_provider


router = APIRouter(route_class=AIRoute)


# M7 fix: enforce the per-user AI usage throttle on every paid-LLM endpoint.
# FastAPI resolves `get_current_developer` once per request and shares the same
# user object with the endpoint, so this adds no extra database lookups.
async def require_ai_quota(
    user: User = Depends(get_current_developer),
) -> User:
    """Reject the request with 429 when *user* has hit their AI quota."""
    try:
        ai_usage.enforce(user.id)
    except AIUsageLimitError as e:
        window = int(e.window_seconds)
        remaining = int(ai_usage.remaining(user.id))
        raise HTTPException(
            status_code=429,
            detail=(
                "AI usage limit exceeded. Try again in ~{}s ({} requests "
                "remaining in the next window)."
            ).format(window, remaining),
            headers={"Retry-After": str(window)},
        )
    return user


# ---------------------------------------------------------------------------
# Request/Response schemas
# ---------------------------------------------------------------------------

class AssistNodeRequest(BaseModel):
    action: str = Field(..., description="generate, explain, fix, or optimize")
    step_type: str = Field(..., description="Workflow step type")
    description: Optional[str] = None
    current_config: Optional[Dict[str, Any]] = None
    upstream_data_shapes: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None


class AssistQueryRequest(BaseModel):
    action: str = Field(..., description="generate, explain, or fix")
    description: Optional[str] = None
    table: Optional[str] = None
    sql: Optional[str] = None
    error_message: Optional[str] = None
    available_columns: Optional[List[Dict[str, Any]]] = None


class AssistFormRequest(BaseModel):
    action: str = Field(..., description="suggest_fields or improve_schema")
    description: Optional[str] = None
    current_schema: Optional[Dict[str, Any]] = None


class ExplainErrorRequest(BaseModel):
    step_type: str
    step_config: Dict[str, Any]
    error_message: str
    input_data_sample: Optional[Dict[str, Any]] = None


class AssistReportRequest(BaseModel):
    action: str = Field(..., description="generate or improve")
    description: Optional[str] = None
    current_report: Optional[Dict[str, Any]] = None


class AssistCronRequest(BaseModel):
    description: str = Field(..., description="Natural language description of schedule")


class AssistWebhookRequest(BaseModel):
    action: str = Field(..., description="generate or validate")
    description: Optional[str] = None
    current_config: Optional[Dict[str, Any]] = None


class AssistCITypeRequest(BaseModel):
    action: str = Field(..., description="generate or validate")
    description: Optional[str] = None
    current_schema: Optional[Dict[str, Any]] = None


# Defined before its route (assist_task, /ai/assist-task) is registered so
# FastAPI can resolve the request-body model at import time.
class AssistTaskRequest(BaseModel):
    action: str = Field(..., description="suggest or improve")
    description: Optional[str] = None
    current_config: Optional[Dict[str, Any]] = None

class AssistLdapRequest(BaseModel):
    action: str = Field(..., description="generate or validate")
    description: Optional[str] = None
    current_filter: Optional[str] = None


class AssistMarketplaceRequest(BaseModel):
    action: str = Field(..., description="generate or improve")
    description: Optional[str] = None
    current_item: Optional[Dict[str, Any]] = None


class AssistEmailTemplateRequest(BaseModel):
    action: str = Field(..., description="generate or improve")
    description: Optional[str] = None
    current_template: Optional[Dict[str, Any]] = None
class ValidateStandardsRequest(BaseModel):
    content_type: str = Field(..., description="name, field_key, or step_config")
    content: Any = Field(..., description="Content to validate")







# ---------------------------------------------------------------------------
# Existing endpoints (preserved)
# ---------------------------------------------------------------------------

@router.post("/ai/generate-step")
async def generate_step(
    description: str = Query(..., description="Natural language description of the step"),
    context: Optional[dict] = None,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate a workflow step from natural language description"""
    try:
        step = await ai_service.generate_step(description, context)
        return {
            "success": True,
            "step": step,
            "message": "Step generated successfully"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI generation failed: {str(e)}")


@router.post("/ai/generate-workflow")
async def generate_workflow(
    description: str = Query(..., description="Natural language description of the workflow"),
    template_name: Optional[str] = None,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate a complete workflow from natural language description"""
    try:
        steps = await ai_service.generate_workflow(description, template_name)
        return {
            "success": True,
            "steps": steps,
            "message": f"Generated {len(steps)} steps"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI generation failed: {str(e)}")


@router.post("/ai/generate-form")
async def generate_form(
    description: str = Query(..., description="Natural language description of the form"),
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate a form schema from natural language description"""
    try:
        schema = await ai_service.generate_form_schema(description)
        return {
            "success": True,
            "schema": schema,
            "message": "Form schema generated successfully"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI generation failed: {str(e)}")


@router.get("/ai/knowledge-base")
async def get_knowledge_base(user: User = Depends(get_current_developer)):
    """Get available knowledge base domains"""
    return {
        "domains": list(ai_service.kb.keys()),
        "step_types": list(ai_service.VALID_STEP_TYPES.keys()),
    }


@router.get("/ai/health")
async def ai_health(user: User = Depends(get_current_developer)):
    """Check AI service health for the configured provider chain (M8).

    Requires a developer/admin login, like the other /ai/* endpoints (second
    review security item).

    The old endpoint always probed llama.cpp even when OpenAI was selected. It
    now reports each configured provider: llama.cpp is probed at /health, while
    OpenAI and Anthropic Claude are checked by local configuration only (no
    paid probe request).
    """
    import httpx

    chain = ai_provider_chain()
    providers = {}
    for name in chain:
        if name == "openai":
            configured = bool(app_settings.openai_api_key)
            providers[name] = {
                "status": "configured" if configured else "not_configured",
                "model": app_settings.openai_model,
            }
        elif name == "anthropic":
            configured = bool(app_settings.anthropic_api_key)
            providers[name] = {
                "status": "configured" if configured else "not_configured",
                "model": app_settings.anthropic_model,
            }
        else:
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.get(f"{ai_service.base_url}/health", timeout=5.0)
                if getattr(response, "status_code", 200) >= 400:
                    raise RuntimeError(f"health check returned HTTP {response.status_code}")
                providers[name] = {
                    "status": "healthy",
                    "url": ai_service.base_url,
                    "model": ai_service.model,
                }
            except Exception as e:
                providers[name] = {
                    "status": "unhealthy",
                    "url": ai_service.base_url,
                    "error": str(e),
                }

    healthy = any(p.get("status") in ("healthy", "configured") for p in providers.values())
    return {
        "status": "healthy" if healthy else "unhealthy",
        "provider": chain[0],
        "fallback_providers": chain[1:],
        "providers": providers,
        "llama_cpp_url": ai_service.base_url,
        "model": ai_service.model,
        "kb_domains_loaded": len(ai_service.kb),
    }


# ---------------------------------------------------------------------------
# New assist endpoints
# ---------------------------------------------------------------------------

@router.post("/ai/assist-node")
async def assist_node(
    request: AssistNodeRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate, explain, fix, or optimize a workflow node configuration"""
    valid_actions = {"generate", "explain", "fix", "optimize"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action in ("explain", "fix", "optimize") and not request.current_config:
        raise HTTPException(status_code=400, detail="current_config is required for this action")

    try:
        result = await ai_service.assist_node(
            action=request.action,
            step_type=request.step_type,
            description=request.description,
            current_config=request.current_config,
            upstream_data_shapes=request.upstream_data_shapes,
            error_message=request.error_message,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI assist failed: {str(e)}")


@router.post("/ai/assist-query")
async def assist_query(
    request: AssistQueryRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate, explain, or fix SQL queries for the data explorer"""
    valid_actions = {"generate", "explain", "fix"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action in ("explain", "fix") and not request.sql:
        raise HTTPException(status_code=400, detail="SQL is required for this action")

    try:
        result = await ai_service.assist_query(
            action=request.action,
            description=request.description,
            table=request.table,
            sql=request.sql,
            error_message=request.error_message,
            available_columns=request.available_columns,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI query assist failed: {str(e)}")


@router.post("/ai/assist-form")
async def assist_form(
    request: AssistFormRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Suggest or improve form fields"""
    valid_actions = {"suggest_fields", "improve_schema"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "suggest_fields" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for suggest_fields action")

    if request.action == "improve_schema" and not request.current_schema:
        raise HTTPException(status_code=400, detail="current_schema is required for improve_schema action")

    try:
        result = await ai_service.assist_form(
            action=request.action,
            description=request.description,
            current_schema=request.current_schema,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI form assist failed: {str(e)}")


@router.post("/ai/assist-report")
async def assist_report(
    request: AssistReportRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with report definition creation and improvement"""
    valid_actions = {"generate", "improve"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "improve" and not request.current_report:
        raise HTTPException(status_code=400, detail="current_report is required for improve action")

    try:
        result = await ai_service.assist_report(
            action=request.action,
            description=request.description,
            current_report=request.current_report,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI report assist failed: {str(e)}")


@router.post("/ai/assist-cron")
async def assist_cron(
    request: AssistCronRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Generate cron expression from natural language description"""
    try:
        result = await ai_service.assist_cron(
            description=request.description,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI cron assist failed: {str(e)}")


@router.post("/ai/assist-webhook")
async def assist_webhook(
    request: AssistWebhookRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with webhook configuration"""
    valid_actions = {"generate", "validate"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "validate" and not request.current_config:
        raise HTTPException(status_code=400, detail="current_config is required for validate action")

    try:
        result = await ai_service.assist_webhook(
            action=request.action,
            description=request.description,
            current_config=request.current_config,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI webhook assist failed: {str(e)}")


@router.post("/ai/explain-error")
async def explain_error(
    request: ExplainErrorRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Diagnose a workflow run failure"""
    try:
        result = await ai_service.explain_error(
            step_type=request.step_type,
            step_config=request.step_config,
            error_message=request.error_message,
            input_data_sample=request.input_data_sample,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI error diagnosis failed: {str(e)}")


@router.post("/ai/assist-ci-type")
async def assist_ci_type(
    request: AssistCITypeRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with CI type schema generation and validation"""
    valid_actions = {"generate", "validate"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "validate" and not request.current_schema:
        raise HTTPException(status_code=400, detail="current_schema is required for validate action")

    try:
        result = await ai_service.assist_ci_type_schema(
            action=request.action,
            description=request.description,
            current_schema=request.current_schema,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI CI type assist failed: {str(e)}")


@router.post("/ai/assist-task")
async def assist_task(
    request: AssistTaskRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with task assignment and priority configuration"""
    valid_actions = {"suggest", "improve"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "suggest" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for suggest action")

    if request.action == "improve" and not request.current_config:
        raise HTTPException(status_code=400, detail="current_config is required for improve action")

    try:
        result = await ai_service.assist_task_assignment(
            action=request.action,
            description=request.description,
            current_config=request.current_config,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI task assist failed: {str(e)}")


@router.post("/ai/assist-ldap")
async def assist_ldap(
    request: AssistLdapRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with LDAP filter generation and validation"""
    valid_actions = {"generate", "validate"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "validate" and not request.current_filter:
        raise HTTPException(status_code=400, detail="current_filter is required for validate action")

    try:
        result = await ai_service.assist_ldap_filter(
            action=request.action,
            description=request.description,
            current_filter=request.current_filter,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI LDAP assist failed: {str(e)}")


@router.post("/ai/assist-marketplace")
async def assist_marketplace(
    request: AssistMarketplaceRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with marketplace item descriptions and categorization"""
    valid_actions = {"generate", "improve"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "improve" and not request.current_item:
        raise HTTPException(status_code=400, detail="current_item is required for improve action")

    try:
        result = await ai_service.assist_marketplace(
            action=request.action,
            description=request.description,
            current_item=request.current_item,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI marketplace assist failed: {str(e)}")


@router.post("/ai/assist-email-template")
async def assist_email_template(
    request: AssistEmailTemplateRequest,
    user: Any = Depends(get_current_developer),
    require_ai_quota: None = Depends(require_ai_quota),
):
    """Assist with email template generation and improvement"""
    valid_actions = {"generate", "improve"}
    if request.action not in valid_actions:
        raise HTTPException(status_code=400, detail=f"Action must be one of: {valid_actions}")

    if request.action == "generate" and not request.description:
        raise HTTPException(status_code=400, detail="Description is required for generate action")

    if request.action == "improve" and not request.current_template:
        raise HTTPException(status_code=400, detail="current_template is required for improve action")

    try:
        result = await ai_service.assist_email_template(
            action=request.action,
            description=request.description,
            current_template=request.current_template,
        )
        return {
            "success": True,
            "result": result,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI email template assist failed: {str(e)}")




@router.post("/ai/validate-standards")
async def validate_standards(
    request: ValidateStandardsRequest,
    user: Any = Depends(get_current_developer),
):
    """Validate content against AI standards (naming, security, etc.)"""
    from app.services.ai_standards_enforcer import ai_standards_enforcer

    if request.content_type == "name":
        result = ai_standards_enforcer.validate_name(request.content)
    elif request.content_type == "field_key":
        result = ai_standards_enforcer.validate_field_key(request.content)
    elif request.content_type == "step_config":
        import json
        try:
            config = json.loads(request.content) if isinstance(request.content, str) else request.content
            result = ai_standards_enforcer.validate_step_config(config)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid JSON for step_config")
    else:
        raise HTTPException(status_code=400, detail=f"Unknown content_type: {request.content_type}")

    return result
