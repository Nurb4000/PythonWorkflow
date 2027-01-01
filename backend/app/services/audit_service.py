"""
Audit trail service — detailed change history for all objects.

Backs the real ``audit_logs`` table (``app.models.auth.AuditLog``), which is what
every API actually writes to (``api/workflows.py::_log_audit``,
``services/data_query_service.py::log_custom_field_audit``). The historical
``entity_type``/``entity_id``/``changes`` naming in this module is kept as an
alias over the model's ``resource_type``/``resource_id``/``details`` columns so
the existing ``api/audit.py`` endpoints keep working unchanged.

Provides filtered, ordered reads (entity / user / date-range / full-text search)
plus a count helper used by the CSV export endpoint to report a correct total.
"""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO date/datetime string into a timezone-aware UTC datetime.

    Accepts ``YYYY-MM-DD`` (midnight UTC) as well as full datetimes; naive
    results are assumed to be UTC. Returns ``None`` for empty/invalid input so a
    bad query param degrades to "no bound" instead of 500ing an admin export.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class AuditEntry:
    """Represents a single audit log entry (mapped onto the real model)."""

    def __init__(self, id: int, entity_type: str, entity_id: int,
                 action: str, user_id: Optional[int], user_name: str,
                 details: str, ip_address: str, user_agent: str,
                 timestamp: datetime):
        self.id = id
        self.entity_type = entity_type   # model.resource_type
        self.entity_id = entity_id       # model.resource_id
        self.action = action
        self.user_id = user_id
        self.user_name = user_name
        self.details = details           # model.details
        self.ip_address = ip_address
        self.user_agent = user_agent
        self.timestamp = timestamp

    def to_dict(self):
        return {
            "id": self.id,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "action": self.action,
            "user_id": self.user_id,
            "user_name": self.user_name,
            "details": self.details,
            "ip_address": self.ip_address,
            "user_agent": self.user_agent,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


class AuditService:
    """Service for recording and retrieving audit trail entries."""

    async def log_change(
        self,
        db: AsyncSession,
        entity_type: str,
        entity_id: int,
        action: str,
        user_id: Optional[int],
        user_name: str,
        changes: Dict[str, Any],
        old_values: Optional[Dict] = None,
        new_values: Optional[Dict] = None,
    ):
        """Record a change in the audit log.

        Kept for API-compatibility; writes to the real ``audit_logs`` table using
        the model's native columns (``resource_type``/``resource_id``/``details``).
        The ``changes`` mapping is serialized into ``details`` so nothing is lost.
        Note the model stores ``resource_type``/``resource_id`` (not
        ``entity_type``/``entity_id``) and has no ``user_name`` column, so those
        are mapped onto the model's native columns here.
        """
        from app.models.auth import AuditLog

        details = None
        if changes is not None:
            import json
            details = json.dumps(changes)

        audit_entry = AuditLog(
            resource_type=entity_type,
            resource_id=entity_id,
            action=action,
            user_id=user_id,
            details=details,
            timestamp=datetime.now(timezone.utc),
        )
        db.add(audit_entry)
        await db.commit()
        logger.info(f"Audit: {action} {entity_type}#{entity_id} by {user_name}")

    async def get_audit_trail(
        self,
        db: AsyncSession,
        entity_type: Optional[str] = None,
        entity_id: Optional[int] = None,
        user_id: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[AuditEntry]:
        """Return audit entries matching the given filters, newest first.

        Filters are AND-combined and all optional:
          * ``entity_type`` / ``entity_id`` — narrow to one resource (the
            per-entity endpoint's contract);
          * ``user_id`` — one user's actions (the per-user endpoint's contract);
          * ``start_date`` / ``end_date`` — inclusive ISO date/datetime window;
          * ``search`` — case-insensitive substring over action, resource_type
            and details (the global search feature).
        """
        from app.models.auth import AuditLog

        start = _parse_dt(start_date)
        end = _parse_dt(end_date)

        stmt = select(AuditLog)
        if entity_type:
            stmt = stmt.where(AuditLog.resource_type == entity_type)
        if entity_id is not None:
            stmt = stmt.where(AuditLog.resource_id == entity_id)
        if user_id is not None:
            stmt = stmt.where(AuditLog.user_id == user_id)
        if start is not None:
            stmt = stmt.where(AuditLog.timestamp >= start)
        if end is not None:
            stmt = stmt.where(AuditLog.timestamp <= end)
        if search and isinstance(search, str):
            term = f"%{search}%"
            stmt = stmt.where(or_(
                AuditLog.action.ilike(term),
                AuditLog.resource_type.ilike(term),
                AuditLog.details.ilike(term),
            ))

        stmt = stmt.order_by(AuditLog.timestamp.desc()).offset(offset).limit(limit)
        result = await db.execute(stmt)
        logs = result.scalars().all()

        return [
            AuditEntry(
                id=log.id,
                entity_type=log.resource_type or "",
                entity_id=log.resource_id,
                action=log.action,
                user_id=log.user_id,
                user_name="",
                details=log.details or "",
                ip_address=log.ip_address or "",
                user_agent=log.user_agent or "",
                timestamp=log.timestamp,
            )
            for log in logs
        ]

    async def count_entries(
        self,
        db: AsyncSession,
        entity_type: Optional[str] = None,
        entity_id: Optional[int] = None,
        user_id: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        search: Optional[str] = None,
    ) -> int:
        """Count entries matching the same filter set (no limit) for export totals."""
        from app.models.auth import AuditLog

        start = _parse_dt(start_date)
        end = _parse_dt(end_date)

        stmt = select(func.count()).select_from(AuditLog)
        if entity_type:
            stmt = stmt.where(AuditLog.resource_type == entity_type)
        if entity_id is not None:
            stmt = stmt.where(AuditLog.resource_id == entity_id)
        if user_id is not None:
            stmt = stmt.where(AuditLog.user_id == user_id)
        if start is not None:
            stmt = stmt.where(AuditLog.timestamp >= start)
        if end is not None:
            stmt = stmt.where(AuditLog.timestamp <= end)
        if search and isinstance(search, str):
            term = f"%{search}%"
            stmt = stmt.where(or_(
                AuditLog.action.ilike(term),
                AuditLog.resource_type.ilike(term),
                AuditLog.details.ilike(term),
            ))

        result = await db.execute(stmt)
        return result.scalar_one()


audit_service = AuditService()
