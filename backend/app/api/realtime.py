"""WebSocket run updates for the Run Monitor.

The Run Monitor page used to poll ``/runs/{id}/inspector`` every 3 seconds while
a run was active. This module adds ``/ws/runs/{run_id}``: the server watches the
run row and its step rows and pushes a small JSON message when the run or a
step changes state. It closes after a terminal status.

Why watching the database instead of in-process engine events? The engine runs
in worker processes while the WebSocket is served by an API process. The
database is already the shared source of truth, so this works across separate
processes and hosts without a message broker or Redis pub/sub. The frontend
keeps a slower polling fallback if the socket is unavailable.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select

from app.core.config import settings
from app.core.database import async_session_factory
from app.models.schemas import StepInstance, WorkflowRun

logger = logging.getLogger(__name__)

router = APIRouter()

TERMINAL_STATUSES = {"completed", "failed", "cancelled", "timeout"}


async def authenticate_ws_token(token: str | None):
    """Return the active, verified User for a WebSocket token, or None."""
    if not token:
        return None
    from app.services.auth_service import auth_service

    async with async_session_factory() as db:
        payload = await auth_service.verify_token(db, token)
        if payload is None or payload.get("type"):
            return None
        user_id = payload.get("sub")
        if user_id is None:
            return None
        try:
            user = await auth_service.get_user_by_id(db, int(user_id))
        except (TypeError, ValueError):
            return None
        if user is None or not user.is_active or not user.is_verified:
            return None
        # Load groups now; the session closes after authentication.
        try:
            await db.refresh(user, attribute_names=["groups"])
        except Exception:  # noqa: BLE001 - access check can still use empty groups
            pass
        return user


async def _run_fingerprint(db, run_id: int):
    """Return ``(run, fingerprint)`` for a run and its step states."""
    run = await db.get(WorkflowRun, run_id)
    if run is None:
        return None, None
    rows = (
        await db.execute(
            select(StepInstance.id, StepInstance.status, StepInstance.completed_at)
            .where(StepInstance.workflow_run_id == run_id)
            .order_by(StepInstance.id)
        )
    ).all()
    payload = [
        run.status,
        run.started_at.isoformat() if run.started_at else None,
        run.completed_at.isoformat() if run.completed_at else None,
        run.error_message or "",
        [
            [
                row[0],
                row[1],
                row[2].isoformat() if row[2] else None,
            ]
            for row in rows
        ],
    ]
    digest = hashlib.sha256(
        json.dumps(payload, default=str).encode("utf-8")
    ).hexdigest()[:16]
    return run, digest


async def stream_run_updates(
    websocket,
    run_id: int,
    *,
    poll_seconds: float | None = None,
    session_factory=None,
):
    """Push run/step changes to one WebSocket until the run is terminal.

    Sends an initial ``snapshot`` message, then a ``run_update`` message only
    when the fingerprint changes. The caller must have accepted the socket.
    """
    factory = session_factory or async_session_factory
    interval = float(
        poll_seconds
        if poll_seconds is not None
        else getattr(settings, "run_ws_poll_seconds", 1.0) or 1.0
    )
    interval = max(0.02, interval)
    last_fingerprint = None
    try:
        while True:
            try:
                async with factory() as db:
                    run, fingerprint = await _run_fingerprint(db, run_id)
                    run_status = run.status if run is not None else None
            except Exception:  # noqa: BLE001 - transient DB errors should not kill the socket
                logger.exception("Run update WebSocket DB read failed for run %s", run_id)
                await asyncio.sleep(interval)
                continue

            if run is None:
                await websocket.send_json({"type": "run_deleted", "run_id": run_id})
                await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                return

            if fingerprint != last_fingerprint:
                await websocket.send_json(
                    {
                        "type": "snapshot" if last_fingerprint is None else "run_update",
                        "run_id": run_id,
                        "status": run_status,
                        "fingerprint": fingerprint,
                    }
                )
                last_fingerprint = fingerprint

            if run_status in TERMINAL_STATUSES:
                await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                return

            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        return
    except RuntimeError:
        # Socket closed while sending (client went away).
        return
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("Run update WebSocket failed for run %s", run_id)
        try:
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        except Exception:  # noqa: BLE001
            pass


@router.websocket("/ws/runs/{run_id}")
async def run_updates_ws(websocket: WebSocket, run_id: int):
    """WebSocket stream of run/step changes for the Run Monitor.

    Authentication uses the ``token`` query parameter (browsers cannot set an
    Authorization header on a WebSocket) or an ``Authorization: Bearer`` header
    for non-browser clients. The same access rules as the inspector endpoint
    apply. The server closes with code 4401/4403/4404 on auth, access or
    not-found errors.
    """
    await websocket.accept()
    token = websocket.query_params.get("token")
    if not token:
        auth_header = websocket.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    if not token:
        token = (
            websocket.cookies.get("access_token")
            or websocket.cookies.get("token")
        )
    try:
        user = await authenticate_ws_token(token)
    except Exception:  # noqa: BLE001
        logger.exception("Run update WebSocket auth failed")
        user = None
    if user is None:
        await websocket.close(code=4401)
        return

    from app.api.auth import user_can_access_workflow

    try:
        async with async_session_factory() as db:
            run = await db.get(WorkflowRun, run_id)
            if run is None:
                await websocket.close(code=4404)
                return
            if run.workflow_id is not None:
                allowed = await user_can_access_workflow(db, user, run.workflow_id)
            else:
                allowed = user.role in ("admin", "developer")
            if not allowed:
                await websocket.close(code=4403)
                return
    except Exception:  # noqa: BLE001
        logger.exception("Run update WebSocket access check failed")
        await websocket.close(code=1011)
        return

    await stream_run_updates(websocket, run_id)
