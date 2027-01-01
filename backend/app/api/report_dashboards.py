"""
T2.2: Saved report dashboards with KPI cards.

A dashboard is a named collection of cards. Each card references a report
definition and a metric that reduces the report rows to a single value:

* ``count``  — number of rows
* ``sum`` / ``avg`` / ``min`` / ``max`` — numeric aggregate over ``field``
* ``first`` / ``last`` — first or last value of ``field``
* ``value``  — value of ``field`` in the first row (same as ``first``)

Endpoints (mounted before the generic ``/reports/{report_id}`` routes):

* ``GET    /reports/dashboards``               — list dashboards
* ``POST   /reports/dashboards``               — create (admin/developer)
* ``GET    /reports/dashboards/{id}``          — get one
* ``PUT    /reports/dashboards/{id}``          — update (admin/developer)
* ``DELETE /reports/dashboards/{id}``          — delete (admin/developer)
* ``POST   /reports/dashboards/{id}/execute``  — execute every card
"""
import logging
import re
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_developer, get_current_user
from app.core.database import get_db
from app.core.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, paginate_sequence
from app.models.auth import User
from app.models.reports import ReportDashboard, ReportDefinition
from app.services.scheduled_report_service import execute_report_rows
from app.services.tenant_scoping import current_tenant_id, scope_current_tenant

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/reports/dashboards", tags=["report-dashboards"])

_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CARD_METRICS = {"count", "sum", "avg", "min", "max", "first", "last", "value"}
_FIELD_METRICS = {"sum", "avg", "min", "max", "first", "last", "value"}
_CARD_FORMATS = {"number", "decimal", "percent", "text"}
_MAX_CARDS = 50


def _serialize(d: ReportDashboard) -> dict:
    return {
        "id": d.id,
        "name": d.name,
        "description": d.description or "",
        "cards": d.cards or [],
        "owner_user_id": d.owner_user_id,
        "is_active": d.is_active,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


async def _validate_cards(
    db: AsyncSession, user: User, raw_cards: Any
) -> List[Dict[str, Any]]:
    """Validate and normalize card configs, checking each report exists in tenant."""
    if raw_cards is None:
        return []
    if not isinstance(raw_cards, list):
        raise HTTPException(status_code=400, detail="cards must be a list")
    if len(raw_cards) > _MAX_CARDS:
        raise HTTPException(status_code=400, detail=f"Too many cards (max {_MAX_CARDS})")

    cards: List[Dict[str, Any]] = []
    for index, card in enumerate(raw_cards):
        if not isinstance(card, dict):
            raise HTTPException(status_code=400, detail=f"Card {index + 1} must be an object")
        report_id = card.get("report_id")
        if not isinstance(report_id, int) or isinstance(report_id, bool):
            raise HTTPException(status_code=400, detail=f"Card {index + 1}: report_id is required")

        report = (await db.execute(
            scope_current_tenant(
                db, select(ReportDefinition).where(ReportDefinition.id == report_id), user
            )
        )).scalar_one_or_none()
        if not report:
            raise HTTPException(
                status_code=400, detail=f"Card {index + 1}: report {report_id} not found"
            )

        metric = str(card.get("metric") or "count").strip().lower()
        if metric not in _CARD_METRICS:
            raise HTTPException(
                status_code=400,
                detail=f"Card {index + 1}: invalid metric {card.get('metric')!r}",
            )

        field = card.get("field")
        if metric in _FIELD_METRICS:
            if not isinstance(field, str) or not field.strip():
                raise HTTPException(
                    status_code=400,
                    detail=f"Card {index + 1}: field is required for metric {metric}",
                )
            field = field.strip()
            if not _SQL_IDENTIFIER_RE.match(field):
                raise HTTPException(
                    status_code=400, detail=f"Card {index + 1}: invalid field {field!r}"
                )
        else:
            field = None

        fmt = str(card.get("format") or "number").lower()
        if fmt not in _CARD_FORMATS:
            raise HTTPException(
                status_code=400,
                detail=f"Card {index + 1}: invalid format {card.get('format')!r}",
            )

        title = str(card.get("title") or "").strip() or report.name
        card_id = str(card.get("id") or uuid.uuid4().hex[:8])
        cards.append(
            {
                "id": card_id,
                "report_id": report_id,
                "title": title[:255],
                "metric": metric,
                "field": field,
                "format": fmt,
            }
        )
    return cards


@router.get("")
async def list_dashboards(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List saved dashboards in the current tenant."""
    stmt = scope_current_tenant(db, select(ReportDashboard), current_user).order_by(
        ReportDashboard.name
    )
    rows = (await db.execute(stmt)).scalars().all()
    return paginate_sequence([_serialize(d) for d in rows], page, page_size)


@router.post("", status_code=201)
async def create_dashboard(
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Create a saved dashboard (admin or developer)."""
    name = str(data.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    cards = await _validate_cards(db, current_user, data.get("cards", []))
    dashboard = ReportDashboard(
        tenant_id=current_tenant_id(current_user),
        name=name[:255],
        description=data.get("description", "") or "",
        cards=cards,
        owner_user_id=current_user.id,
        is_active=bool(data.get("is_active", True)),
    )
    db.add(dashboard)
    await db.commit()
    await db.refresh(dashboard)
    return _serialize(dashboard)


@router.get("/{dashboard_id}")
async def get_dashboard(
    dashboard_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    dashboard = (await db.execute(
        scope_current_tenant(
            db, select(ReportDashboard).where(ReportDashboard.id == dashboard_id), current_user
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    return _serialize(dashboard)


@router.put("/{dashboard_id}")
async def update_dashboard(
    dashboard_id: int,
    data: dict,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    dashboard = (await db.execute(
        scope_current_tenant(
            db, select(ReportDashboard).where(ReportDashboard.id == dashboard_id), current_user
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    if "name" in data:
        name = str(data.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        dashboard.name = name[:255]
    if "description" in data:
        dashboard.description = data.get("description", "") or ""
    if "cards" in data:
        dashboard.cards = await _validate_cards(db, current_user, data.get("cards", []))
    if "is_active" in data:
        dashboard.is_active = bool(data["is_active"])

    await db.commit()
    await db.refresh(dashboard)
    return _serialize(dashboard)


@router.delete("/{dashboard_id}")
async def delete_dashboard(
    dashboard_id: int,
    current_user: User = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    dashboard = (await db.execute(
        scope_current_tenant(
            db, select(ReportDashboard).where(ReportDashboard.id == dashboard_id), current_user
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    await db.delete(dashboard)
    await db.commit()
    return {"message": "Dashboard deleted"}


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _aggregate(rows: List[Dict[str, Any]], metric: str, field: Optional[str]) -> Any:
    """Reduce report rows to one value for a card metric."""
    if metric == "count":
        return len(rows)
    if not rows or not field:
        return None

    if metric in ("first", "value"):
        return rows[0].get(field)
    if metric == "last":
        return rows[-1].get(field)

    numbers = [n for n in (_to_number(row.get(field)) for row in rows) if n is not None]
    if not numbers:
        return None
    if metric == "sum":
        return sum(numbers)
    if metric == "avg":
        return sum(numbers) / len(numbers)
    if metric == "min":
        return min(numbers)
    if metric == "max":
        return max(numbers)
    return None


@router.post("/{dashboard_id}/execute")
async def execute_dashboard(
    dashboard_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Execute every card in a dashboard and return one value per card."""
    dashboard = (await db.execute(
        scope_current_tenant(
            db, select(ReportDashboard).where(ReportDashboard.id == dashboard_id), current_user
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    cards = dashboard.cards or []
    report_ids = {
        c.get("report_id") for c in cards if isinstance(c, dict) and c.get("report_id")
    }
    reports: Dict[int, ReportDefinition] = {}
    if report_ids:
        stmt = scope_current_tenant(
            db,
            select(ReportDefinition).where(ReportDefinition.id.in_(report_ids)),
            current_user,
        )
        for r in (await db.execute(stmt)).scalars().all():
            reports[r.id] = r

    results: List[Dict[str, Any]] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        report_id = card.get("report_id")
        metric = card.get("metric") or "count"
        field = card.get("field")
        out: Dict[str, Any] = {
            "card_id": card.get("id"),
            "title": card.get("title") or "",
            "report_id": report_id,
            "report_name": None,
            "metric": metric,
            "field": field,
            "format": card.get("format") or "number",
            "value": None,
            "row_count": 0,
            "error": None,
        }
        report = reports.get(report_id)
        if not report:
            out["error"] = "Report not found"
            results.append(out)
            continue

        out["report_name"] = report.name
        if not out["title"]:
            out["title"] = report.name
        try:
            # Isolate each card so a broken report does not abort the others.
            async with db.begin_nested():
                rows = await execute_report_rows(db, report)
            out["row_count"] = len(rows)
            out["value"] = _aggregate(rows, metric, field)
        except Exception as exc:  # noqa: BLE001 - surfaced per card
            logger.warning(
                "Dashboard %s card %s failed: %s", dashboard.id, card.get("id"), exc
            )
            out["error"] = str(exc)
        results.append(out)

    return {
        "dashboard_id": dashboard.id,
        "name": dashboard.name,
        "cards": results,
    }
